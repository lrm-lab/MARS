"""Local, extractive private capture. No model requests or transcript logging."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from .adapters import snapshot
from .private_startup import selected
from .private_highlights import DOC, EMPHASIS, LANG, highlights, skip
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


# An exact, single-subject replacement can supersede the previous auto
# highlight. Never infer a target from a keyword, a prior session or a
# different revision. Keep every historical revision in the owner store.
LANGUAGE_RULE = re.compile(
    rf"(?:(?:更正|纠正)[：:]\s*)?(?:以后|今后|默认)?(?P<subject>{DOC})(?:默认)?"
    rf"(?:改为|改用|使用|用|写成)(?P<language>{LANG})")
WITHDRAW = re.compile(
    rf"(?:请)?撤回(?:上一条)?(?P<subject>{DOC})(?:语言偏好|(?:使用|用)(?P<language>{LANG})的要求)")


def retire_previous(db, records, client, session, scope, previous, current, items):
    """Archive only an unmodified auto record from the verified preceding turn."""
    raw = current["text"].strip(" 。！!")
    if skip(raw):
        return False
    # A separate, unambiguous instruction may follow the withdrawal.
    first = re.split(r"[。！!；;\n]", raw, maxsplit=1)[0]
    withdrawal = WITHDRAW.fullmatch(first)
    replacement = LANGUAGE_RULE.fullmatch(raw)
    if not withdrawal and not (replacement and len(items) == 1
                               and re.search(r"更正|纠正|改为|改用", raw)):
        return False
    prior = LANGUAGE_RULE.fullmatch(previous["text"].strip(" 。！!"))
    if not prior or prior["subject"] != (withdrawal or replacement)["subject"]:
        return False
    if withdrawal and withdrawal["language"] and withdrawal["language"] != prior["language"]:
        return False
    rows = db.execute("""SELECT r.document FROM private_origins o
        JOIN private_heads h ON (o.key,o.revision)=(h.key,h.revision)
        JOIN private_revisions r ON (h.key,h.revision)=(r.key,r.revision)
        WHERE o.client=? AND o.session=? AND o.scope IS ? AND o.message=?
          AND o.digest=? AND r.conversation IS ? AND r.state='active'""",
        (client, session, scope, previous["id"], digest(previous), scope)).fetchall()
    if len(rows) != 1:
        return False
    prior_entry, _ = decode_document(rows[0]["document"])
    body = LANGUAGE_RULE.fullmatch(prior_entry["content"])
    if not body or body.groupdict() != prior.groupdict():
        return False
    document = make_document(record_fields(prior_entry), scope, "archived")
    entry, stamp = decode_document(document)
    records.insert(db, document, entry, stamp)
    records.set_head(db, entry)
    return True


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
        user = previous
        items = highlights(user["text"], followup=True)
    backup = permitted(cfg, "backupSessions", client, session)
    db.execute(ORIGINS)
    retired = (cursor and previous and user is not previous and cursor["last_user"] == digest(previous)
               and retire_previous(db, records, client, session, scope, previous, user, items))
    if not items and not backup and not retired:
        return False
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
