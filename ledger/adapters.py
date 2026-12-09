import json
import re
from pathlib import Path


def records(lines):
    for line_no, line in enumerate(lines, 1):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield line_no, item


def message_text(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(item["text"] for item in content if isinstance(item, dict)
                     and item.get("type") in ("text", "input_text", "output_text")
                     and isinstance(item.get("text"), str))


def header_fields(header):
    return {"native_id": header.get("id", ""), "project": header.get("cwd", "")}


def pi_snapshot(items):
    entries, header, title = {}, {}, ""
    for line, row in items:
        if row.get("type") == "session":
            header = row
        elif row.get("type") == "session_info" and row.get("name"):
            title = row["name"]
        if isinstance(row.get("id"), str) and row.get("type") != "session":
            entries[row["id"]] = (line, row)
    branch = []
    if entries:
        tip = next(reversed(entries))
        seen = set()
        while tip in entries and tip not in seen:
            seen.add(tip)
            line, entry = entries[tip]
            branch.append((line, entry))
            tip = entry.get("parentId")
        if len(branch) == 1 and not any("parentId" in entry for _, entry in entries.values()):
            branch = list(reversed(entries.values()))
    messages = []
    for line, entry in reversed(branch):
        message = entry.get("message")
        if (entry.get("type") == "message" and isinstance(message, dict)
                and message.get("role") in ("user", "assistant")):
            body = message_text(message.get("content")).strip()
            if body:
                messages.append({"id": entry.get("id", str(line)), "role": message["role"],
                                 "text": body, "time": entry.get("timestamp", "")})
    return {**header_fields(header), "title": title[:240], "messages": messages}


CODEX_METADATA = re.compile(r"^(# AGENTS\.md instructions\b|<environment_context>|<user_shell_command>|<turn_aborted>)")


def codex_snapshot(items, latest_reply=""):
    header = {}
    messages = []
    pending = []
    current_user = 0
    next_user = 0
    current_final = False
    for line, row in items:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = row.get("type")
        if kind == "session_meta":
            header = payload
        elif kind == "response_item" and payload.get("type") == "message":
            role = payload.get("role")
            body = message_text(payload.get("content")).strip()
            if not body or role not in ("user", "assistant") or (role == "user" and CODEX_METADATA.match(body)):
                continue
            if role == "user":
                current_user = next_user = next_user + 1
                current_final = False
            elif payload.get("phase") in (None, "final_answer"):
                current_final = True
            messages.append({"id": "rollout-" + str(line), "role": role, "text": body, "time": row.get("timestamp", "")})
        elif kind == "event_msg" and payload.get("type") in ("user_message", "agent_message"):
            role = "user" if payload["type"] == "user_message" else "assistant"
            body = payload.get("message", "")
            if isinstance(body, str) and body.strip():
                pending.append({"id": "event-" + str(line), "role": role, "text": body.strip(), "time": row.get("timestamp", "")})
    if not messages:
        messages = pending
        current_user = sum(m["role"] == "user" for m in messages)
        current_final = bool(messages and messages[-1]["role"] == "assistant")
    if current_user and not current_final and latest_reply and isinstance(latest_reply, str):
        if latest_reply.strip() and (not messages or latest_reply.strip() != messages[-1]["text"]):
            messages.append({"id": "turn-final-" + str(current_user), "role": "assistant", "text": latest_reply.strip(), "time": ""})
    return {**header_fields(header), "messages": messages}


def normalize(lines, source, space, revision, latest_reply=""):
    if source == "pi":
        data = pi_snapshot(records(lines))
    elif source == "codex":
        data = codex_snapshot(records(lines), latest_reply)
    else:
        raise ValueError("Choose the Pi or Codex transcript adapter")
    if not data["native_id"]:
        raise ValueError("Transcript has no native session ID")
    return {**data, "source": source, "space": space, "revision": revision}


def snapshot(path, source, space, latest_reply=""):
    path = Path(path)
    if not path.is_file():
        raise ValueError("Session file was not found")
    # Mark this snapshot using its starting mtime so a concurrent newer snapshot wins.
    revision = path.stat().st_mtime_ns // 1_000
    with path.open(encoding="utf-8", errors="replace") as file:
        return normalize(file, source, space, revision, latest_reply)


def session_files(source):
    if source == "pi":
        import os
        base = Path(os.environ.get("PI_CODING_AGENT_DIR", Path.home() / ".pi/agent"))
        yield from (base / "sessions").rglob("*.jsonl")
    elif source == "codex":
        import os
        base = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        for folder in ("sessions", "archived_sessions"):
            yield from (base / folder).rglob("*.jsonl")
