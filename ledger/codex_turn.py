"""A short-lived schedule summary for sibling Codex hook and stdio processes.

Not an identity provider. Never use this for choosing the store or authorizing a call.
"""

import hashlib
import json
import os
import stat
import tempfile
import time
from pathlib import Path
from uuid import UUID

from . import schedule

LIFETIME = 900


def _tag(*values):
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def _uuid(value):
    return isinstance(value, str) and len(value) == 36 and str(UUID(value)) == value


def _slot(session, *, create=False):
    # A different host process (including resume) must submit a fresh prompt.
    if not _uuid(session) or os.name != "posix" or os.getppid() <= 1:
        return None
    private = os.environ.get("MARS_PRIVATE_STARTUP")
    parent = os.getppid()
    root = Path(tempfile.gettempdir()) / f"mars-turns-{os.geteuid()}"
    if create:
        root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        return None
    return root / _tag(parent, session, private)


def _load(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_size > 512
            or not 0 <= time.time() - info.st_mtime < LIFETIME
        ):
            return {}
        data = json.load(handle)
        return data if isinstance(data, dict) else {}


def _single(intent):
    # Reject extended representations, including times that identify individual events.
    return (
        type(intent) is dict
        and set(intent) == {"explicit", "required", "can_keep", "time_only"}
        and type(intent["explicit"]) is list
        and len(intent["explicit"]) <= 4
        and all(item in ("daily", "weekly", "monthly", "once") for item in intent["explicit"])
        and all(type(intent[k]) is bool for k in ("required", "can_keep", "time_only"))
    )


def hook(event):
    name = event.get("hook_event_name")
    if name not in ("UserPromptSubmit", "Stop", "SessionEnd"):
        return
    try:
        turn = event.get("turn_id")
        submit = name == "UserPromptSubmit"
        slot = _slot(event.get("session_id"), create=submit)
        if slot is None:
            return
        if not submit:
            if name == "SessionEnd" or _load(slot).get("turn") == _tag(turn):
                slot.unlink(missing_ok=True)
            return
        slot.unlink(missing_ok=True)
        # A crash may have skipped the previous Stop.
        for item in slot.parent.iterdir():
            try:
                if len(item.name) == 64 and time.time() - item.lstat().st_mtime >= LIFETIME:
                    item.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
        if not _uuid(turn):
            return
        intent = schedule.schedule_intent(event.get("prompt"))
        if not _single(intent):
            return
        # No prompt, transcript path, raw session IDs or tool arguments on disk.
        with tempfile.NamedTemporaryFile(dir=slot.parent, mode="w", delete=False) as f:
            json.dump({"turn": _tag(turn), "intent": intent}, f)
        try:
            os.replace(f.name, slot)
        finally:
            Path(f.name).unlink(missing_ok=True)
    except (ValueError, OSError, TypeError):
        return


def current(params):
    try:
        meta = params.get("_meta")
        if not isinstance(meta, dict):
            return None, None
        data = meta.get("x-codex-turn-metadata")
        if not isinstance(data, dict):
            return None, None
        session, turn = data.get("session_id"), data.get("turn_id")
        if (
            not _uuid(turn)
            or not _uuid(session)
            or data.get("thread_id") != session
            or meta.get("threadId", session) != session
            or meta.get("sessionId", session) != session
            or os.environ.get("CODEX_THREAD_ID", session) != session
        ):
            return None, None
        slot = _slot(session)
        if slot is not None:
            value = _load(slot)
            if value.get("turn") == _tag(turn) and _single(value.get("intent")):
                return (slot, turn), value.get("intent")
    except (OSError, ValueError, TypeError):
        pass
    return None, None


class TurnGuard:
    """One instance per stdio connection. Cache only current, full read projections."""

    def __init__(self):
        self.turn = None
        self.intent = None
        self.reads = {}
        self.verdict = None

    def dispatch(self, params, call, name, args):
        self.turn_info(params)
        if not isinstance(args, dict):
            return call(name, args)
        key = args.get("id")
        alias = args.get("space")
        edit = name in ("ledger_revise", "mars_revise")
        write = name in ("ledger_remember", "remember", "mars_remember")
        if write or (edit and args.get("action") == "correct"):
            version = args.get("expected_version")
            prior = None
            if (
                edit
                and isinstance(key, str)
                and type(version) in (int, str)
                and isinstance(alias, (str, type(None)))
            ):
                prior = self.reads.get((alias, key, version))
            self.verdict = schedule.check_snapshot(
                self.intent, title=args.get("title"), body=args.get("body"), prior=prior
            )
            # Like Pi, distinguish an unverified time edit from a new one-off event.
            if (
                edit
                and self.verdict == "ok"
                and prior is None
                and self.intent["can_keep"]
                and self.intent["time_only"]
            ):
                self.verdict = "unsupported"
                raise ValueError("Read the current record before changing its time to preserve recurrence.")
            if self.verdict in schedule.ERRORS:
                raise ValueError(schedule.ERRORS[self.verdict])
        result = call(name, args)
        if (
            self.turn
            and name in ("ledger_read", "read_record", "mars_read")
            and isinstance(result, dict)
            and isinstance(key, str)
            and result.get("id") == key
            and isinstance(alias, (str, type(None)))
            and set(args) <= {"space", "id", "body_offset"}
            and not args.get("body_offset")
            and not result.get("body_offset")
            and not result.get("truncated")
            and not result.get("next_body_offset")
            and result.get("collection", "memories") == "memories"
            and type(result.get("version")) in (str, int)
            and isinstance(result.get("title"), str)
            and isinstance(result.get("body"), str)
            and ("body_length" not in result or result["body_length"] == len(result["body"]))
        ):
            if len(self.reads) >= 64:
                self.reads.pop(next(iter(self.reads)))
            self.reads[alias, key, result["version"]] = schedule.snapshot(result)
        if edit:
            self.reads = {k: v for k, v in self.reads.items() if k[:2] != (alias, key)}
        return result

    def turn_info(self, params):
        self.verdict = None
        turn, self.intent = current(params)
        if turn != self.turn or turn is None:
            self.reads.clear()
            self.turn = turn
