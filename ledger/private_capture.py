"""Local, extractive private capture. No model requests or transcript logging."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from .adapters import snapshot
from .private_startup import selected
from .private_records import decode_document, make_document, record_fields


ORIGINS = """CREATE TABLE IF NOT EXISTS private_origins(
    key TEXT PRIMARY KEY, revision TEXT NOT NULL, client TEXT NOT NULL,
    session TEXT NOT NULL, scope TEXT, message TEXT NOT NULL, sent TEXT NOT NULL,
    relative_path TEXT NOT NULL, digest TEXT NOT NULL, signal TEXT NOT NULL)"""

# A one-way cursor, no message text. A later "this matters" may refer only
# to an immediately preceding turn actually seen under this same binding.
CURSORS = """CREATE TABLE IF NOT EXISTS private_capture_cursors(
    client TEXT, session TEXT, scope TEXT, last_user TEXT NOT NULL,
    PRIMARY KEY(client,session))"""

BACKUPS = """CREATE TABLE IF NOT EXISTS private_backups(
    client TEXT, session TEXT, scope TEXT, document TEXT NOT NULL,
    PRIMARY KEY(client,session))"""

# Only select short, self-contained user statements. Never use an assistant's
# speculation or an entire turn as a fallback when extraction is uncertain.
SIGNALS = (
    ("correction", "experience", r"纠正|更正|说过了|说错|弄错|不对[，,：:]|改成|改为|改在|不要把|我说过好几次|别再|不要再|别放|不得|禁止|不允许|\b(?:correction|instead of|stop doing)\b"),
    ("decision", "decision", r"决定|敲定|拍板|最终确定|确认采用|定了[，,：:]|定于|定在|已确认|正式发布|上线成功|里程碑|\b(?:decision|decided|agreed|milestone)\b"),
    ("preference", "preference", r"以后|今后|默认|偏好|每次都|始终|\b(?:always|prefer|from now on|by default)\b"),
    ("important", "fact", r"重要|关键|牢记|记住|务必|\b(?:important|critical|remember)\b"),
)
RULES = [(signal, kind, re.compile(pattern, re.I)) for signal, kind, pattern in SIGNALS]
EMPHASIS = re.compile(r"^(?:(?:这(?:件事情|件事|事|个事情|个|一点|条)?)?(?:非常|很|特别)?重要|请记住|important)$", re.I)
FRICTION = re.compile(r"^(?:不对|错了|又错了|不是这个意思|没听懂|wrong|that's wrong)$", re.I)
IGNORE = re.compile(r"不(?:要|用|必)记|别记|不重要|临时|一次性|仅本次|只限这次|这次先|仅今天|只限今天|\b(?:ignore|temporary|one[- ]off|do not (?:save|remember))\b", re.I)


UNCERTAIN = re.compile(
    r"(?:还没|尚未|并未|没有|没|无法|未能|再|待|尚待|暂不)决定|没定|待定|暂定|尚未确认|不确定|"
    r"(?:以后|今后)(?:就|都)?(?:按|照|像)(?:这个|这样|之前|那个)(?:来|做|办|吧)?$|"
    r"\b(?:not yet decided|undecided|no decision|haven't decided|tentative)\b", re.I)


def eligible(part):
    return (0 < len(part) <= 240 and not part.endswith(("?", "？")) and "\0" not in part
            and not IGNORE.search(part) and not UNCERTAIN.search(part)
            and not re.search(r"比如说|假设|举个例子|for example", part, re.I))


def statements(text):
    pieces = re.split(r"[。！!；;\n]+|(?<=[.?？])\s+|(?<=[？?])|"
                      r"[，,]\s*(?=临时|一次性|仅本次|只限这次|temporary\b|one-off\b)", text, flags=re.I)
    return [s.strip(" ，,") for s in pieces if s.strip(" ，,")]


def skip(text):
    return (text.startswith(("[CoForge ", "<memory-index>", "<standing-prompt-update>"))
            or re.search(r"(?:不要|别|不用)(?:把.{0,20})?(?:记住|保存|记录|记下来|存进)|do not (save|remember|record)", text, re.I))


def highlights(text):
    """Conservative offline baseline. Keep qualifiers within a selected sentence."""
    if skip(text):
        return []
    parts = statements(text)
    selected = {}
    for i, part in enumerate(parts):
        if not eligible(part):
            continue
        if FRICTION.fullmatch(part):
            selected[i] = ("unresolved", "experience", "反馈待澄清，未确认具体原因")
            continue
        if EMPHASIS.fullmatch(part):
            target = i-1 if i else i+1
            if (0 <= target < len(parts) and 3 <= len(parts[target]) <= 240
                    and eligible(parts[target]) and not FRICTION.fullmatch(parts[target])):
                selected.setdefault(target, ("important", "fact", parts[target]))
            continue
        for signal, kind, rule in RULES:
            if rule.search(part):
                content = re.sub(r"^(?:请记住|重要|决定|纠正|important|decision|correction)[：:]\s*", "", part, flags=re.I)
                if len(content) >= 3:
                    selected[i] = (signal, kind, content)
                break
    # Keep explicit corrections and emphasis even when the turn has many
    # ordinary items. A single response must not flood the startup briefing.
    priority = {"correction": 0, "important": 1, "decision": 2, "preference": 3, "unresolved": 4}
    return sorted(dict.fromkeys(selected.values()), key=lambda row: priority[row[0]])[:6]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def permitted(cfg, option, client, session):
    return session in cfg["runtime"].get(option, {}).get(client, [])


def read_transcript(cfg, client, session, file, reply=""):
    root = Path(cfg["runtime"]["sessionsRoot"][client])
    file = Path(file)
    if (not root.is_absolute() or root.resolve(strict=True) != root or not file.is_relative_to(root)
            or file.resolve(strict=True) != file or file.suffix != ".jsonl"):
        raise PermissionError("Unexpected transcript")
    data = snapshot(file, client, "default", reply)
    if data["native_id"] != session or data["project"] != cfg["project"]:
        raise PermissionError("Session changed")
    return file.relative_to(root).as_posix(), data["messages"]


def capture_turn(db, cfg, records, client, session, scope, relative, messages):
    if not messages or messages[-1]["role"] != "assistant":
        return False
    users = (m for m in reversed(messages) if m["role"] == "user")
    user = next(users, None)
    if user is None:
        return False
    db.execute(CURSORS)
    cursor = db.execute("SELECT * FROM private_capture_cursors WHERE client=? AND session=?",
                        (client, session)).fetchone()
    if cursor and cursor["scope"] != scope:
        raise PermissionError("Capture scope changed")
    db.execute("INSERT OR REPLACE INTO private_capture_cursors VALUES(?,?,?,?)",
               (client, session, scope, digest(user)))
    items = highlights(user["text"])
    previous = next(users, None)
    if (cursor and previous and cursor["last_user"] == digest(previous)
            and EMPHASIS.fullmatch(user["text"].strip(" 。！!"))
            and not skip(previous["text"])):
        # Do not guess which part of a multi-topic message the user meant.
        prior = statements(previous["text"])
        if (len(prior) == 1 and len(prior[0]) >= 3 and eligible(prior[0])
                and not EMPHASIS.fullmatch(prior[0]) and not FRICTION.fullmatch(prior[0])):
            user = previous
            items = highlights(user["text"]) or [("important", "fact", prior[0])]
    backup = permitted(cfg, "backupSessions", client, session)
    if not items and not backup:
        return False
    db.execute(ORIGINS)
    if backup:
        # One snapshot of the selected branch. Never expose it via normal search.
        db.execute(BACKUPS)
        db.execute("INSERT OR REPLACE INTO private_backups VALUES(?,?,?,?)",
                   (client, session, scope, json.dumps(messages, ensure_ascii=False)))
    for signal, kind, body in items:
        key = "auto-" + digest([scope, client, session, user["id"], signal, body])
        # Repeated Stop/shutdown events must not revive an edited/archived item.
        if records.record(db, key):
            continue
        fields = record_fields(dict(key=key, title=body[:80], content=body, kind=kind,
                                    source="private-origin/" + key, applicability=signal))
        document = make_document(fields, scope, "active")
        entry, stamp = decode_document(document)
        records.insert(db, document, entry, stamp)
        records.set_head(db, entry)
        db.execute("INSERT INTO private_origins VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (key, entry["revision"], client, session, scope, user["id"], user["time"],
                    relative, digest(user), signal))
    return True


def origins(db, scope):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_origins'").fetchone():
        return {}
    return {(row["key"], row["revision"]): row for row in db.execute(
        "SELECT * FROM private_origins WHERE scope IS NULL OR scope=?", (scope,))}


def original(cfg, origin, scope):
    """Reopen only a bound, currently granted source. Never substitute a backup."""
    client, session = origin["client"], origin["session"]
    if (not permitted(cfg, "sourceSessions", client, session)
            or origin["scope"] not in (None, scope)
            or cfg["sessions"].get(client, {}).get(session, []) != ([origin["scope"]] if origin["scope"] else [])):
        return {"status": "denied"}
    try:
        path = Path(cfg["runtime"]["sessionsRoot"][client]) / origin["relative_path"]
        before = path.stat()
        _, messages = read_transcript(cfg, client, session, path)
        matches = [m for m in messages if m["id"] == origin["message"]]
        after = path.stat()
        if (len(matches) != 1 or digest(matches[0]) != origin["digest"]
                or (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns)):
            return {"status": "changed"}
        return {"status": "available", "message": matches[0]}
    except FileNotFoundError:
        return {"status": "missing"}
    except (PermissionError, KeyError):
        return {"status": "denied"}
    except (OSError, ValueError):
        return {"status": "unavailable"}


def backup_snapshot(profile, client, session, cwd):
    """Only a local owner can request the distinct, explicitly selected backup."""
    with selected(profile, client, session, cwd) as (cfg, records, conversations):
        if (not cfg.get("runtime") or not permitted(cfg, "backupSessions", client, session)
                or len(set(conversations)) > 1):
            raise PermissionError("Backup not selected")
        with records.store.connect() as db:
            records.require_writes(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_backups'").fetchone():
                raise KeyError("No backup")
            row = db.execute("SELECT document FROM private_backups WHERE client=? AND session=? AND scope IS ?",
                             (client, session, next(iter(conversations), None))).fetchone()
            if not row:
                raise KeyError("No backup")
            return json.loads(row["document"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read a selected local backup, never a live source")
    parser.add_argument("profile", type=Path)
    parser.add_argument("client", choices=("pi", "codex"))
    parser.add_argument("session")
    args = parser.parse_args()
    try:
        saved = backup_snapshot(args.profile, args.client, args.session, str(Path.cwd()))
    except (KeyError, OSError, ValueError, RuntimeError):
        parser.error("No accessible local backup")
    print(json.dumps({"source": "backup", "messages": saved}, ensure_ascii=False))
