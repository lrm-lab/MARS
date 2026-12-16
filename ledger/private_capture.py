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


# An exact, single-subject replacement can supersede a unique earlier auto
# highlight. Never infer a target from a keyword, a prior session or a
# different revision. Keep every historical revision in the owner store.
LANGUAGE_RULE = re.compile(
    rf"(?:(?:更正|纠正)[：:]\s*)?(?:以后|今后|默认)?(?P<subject>{DOC})(?:默认)?"
    rf"(?:改为|改用|使用|用|写成)(?P<language>{LANG})")
WITHDRAW = re.compile(
    rf"(?:请)?撤回(?:上一条)?(?P<subject>{DOC})(?:语言偏好|(?:使用|用)(?P<language>{LANG})的要求)")


def language_change(text, items=None):
    """Only explicit, complete changes. Never use a keyword or a partial match."""
    raw = text.strip(" 。！!")
    if skip(raw):
        return None
    # A separate, unambiguous instruction may follow the withdrawal.
    first = re.split(r"[。！!；;\n]", raw, maxsplit=1)[0]
    withdrawal = WITHDRAW.fullmatch(first)
    if withdrawal:
        return withdrawal["subject"], withdrawal["language"]
    replacement = LANGUAGE_RULE.fullmatch(raw)
    if (replacement and re.search(r"更正|纠正|改为|改用", raw)
            and len(highlights(text) if items is None else items) == 1):
        return replacement["subject"], None
    return None


def active_rules(db, client, session, scope):
    # Keep edited heads in the ambiguity check. Their original revision can
    # identify the subject, but can never authorize archiving a manual edit.
    rows = db.execute("""SELECT o.*, h.revision AS head, r.document
        FROM private_origins o JOIN private_heads h ON o.key=h.key
        JOIN private_revisions r ON (o.key,o.revision)=(r.key,r.revision)
        JOIN private_revisions current ON (h.key,h.revision)=(current.key,current.revision)
        WHERE o.client=? AND o.session=? AND o.scope IS ?
          AND r.conversation IS ? AND current.conversation IS ? AND current.state='active'""",
        (client, session, scope, scope, scope))
    for row in rows:
        entry, _ = decode_document(row["document"])
        # A qualified rule also makes the subject ambiguous, but only a
        # complete match can itself be retired.
        rule = LANGUAGE_RULE.match(entry["content"])
        if rule:
            yield rule, row, entry


def positions(messages):
    # A repeated ID is not a unique source.
    indices = {}
    for index, message in enumerate(messages):
        key = message["id"]
        indices[key] = None if key in indices else index
    return indices


def verified_source(origin, entry, rule, relative, messages, indices):
    """Require the very same auto revision and user message on this branch."""
    if (rule.end() != len(entry["content"]) or origin["head"] != origin["revision"] or entry["revision"] != origin["revision"]
            or origin["relative_path"] != relative or entry.get("conversationId") != origin["scope"]
            or entry["source"] != "private-origin/" + origin["key"] or entry["key"] != origin["key"]):
        return None
    index = indices.get(origin["message"])
    if index is None:
        return None
    message = messages[index]
    if message["role"] != "user" or digest(message) != origin["digest"]:
        return None
    original = LANGUAGE_RULE.fullmatch(message["text"].strip(" 。！!"))
    if original and original.groupdict() == rule.groupdict():
        return index
    return None


def retire_previous(db, records, client, session, scope, relative, messages, current, items):
    change = language_change(current["text"], items)
    if not change:
        return False
    subject, old_language = change
    # Resolve uniqueness before checking a named old value. A value alone
    # must not select one of two competing instructions.
    candidates = [r for r in active_rules(db, client, session, scope) if r[0]["subject"] == subject]
    if len(candidates) != 1:
        return False
    rule, origin, prior_entry = candidates[0]
    if old_language and old_language != rule["language"]:
        return False
    indices = positions(messages)
    index = verified_source(origin, prior_entry, rule, relative, messages, indices)
    current_index = indices.get(current["id"])
    if index is None or current_index is None or index >= current_index:
        return False
    # Replaying an earlier correction must not retire a newer head or a
    # different branch, even if its replacement has since been archived.
    if db.execute("""SELECT 1 FROM private_origins WHERE client=? AND session=?
                     AND scope IS ? AND message=?""", (client, session, scope, current["id"])).fetchone():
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
               and retire_previous(db, records, client, session, scope, relative, messages, user, items))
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


def review_changes(profile, client, session, cwd, file):
    """Owner-only review of possible pre-upgrade leftovers. No writes or raw text."""
    with selected(profile, client, session, cwd) as (cfg, records, conversations):
        if (not cfg.get("runtime") or not permitted(cfg, "sourceSessions", client, session)
                or len(set(conversations)) > 1):
            raise PermissionError("Source access required")
        scope = next(iter(conversations), None)
        relative, messages = read_transcript(cfg, client, session, file)
        indices = positions(messages)
        latest = {}
        for i, message in enumerate(messages):
            if message["role"] == "user":
                text = message["text"]
                change = language_change(text)
                if change:
                    latest[change] = i
        suspects = []
        with records.store.connect() as db:
            db.execute("BEGIN")
            records.require_writes(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_origins'").fetchone():
                return []
            for rule, origin, entry in active_rules(db, client, session, scope):
                index = verified_source(origin, entry, rule, relative, messages, indices)
                if index is not None and any(latest.get((rule["subject"], value), -1) > index
                                             for value in (None, rule["language"])):
                    suspects.append(dict(key=entry["key"], revision=entry["revision"]))
        return suspects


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
    parser = argparse.ArgumentParser(description="Read a selected local backup or review a granted transcript")
    parser.add_argument("profile", type=Path)
    parser.add_argument("client", choices=("pi", "codex"))
    parser.add_argument("session")
    parser.add_argument("--review", type=Path, metavar="TRANSCRIPT",
                        help="Report possible stale automatic language rules without archiving")
    args = parser.parse_args()
    try:
        selection = args.profile, args.client, args.session, str(Path.cwd())
        if args.review:
            result = {"review": review_changes(*selection, args.review)}
        else:
            result = {"source": "backup", "messages": backup_snapshot(*selection)}
    except (KeyError, OSError, ValueError, RuntimeError):
        parser.error("No accessible transcript" if args.review else "No accessible local backup")
    print(json.dumps(result, ensure_ascii=False))
