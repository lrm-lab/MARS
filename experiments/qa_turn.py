"""Isolated Pi turn within one installed QA Agent. Dispatch App calls outside Pi."""

import json
import os
import socketserver
import subprocess
import tempfile
import threading
from pathlib import Path

from ten_score import safe
from ten_stage import require

TOOLS = {
    "mars_publish": "qa.publish",
    "mars_search": "memory.search",
    "mars_read": "memory.read",
}
FIELDS = {
    "create": {"title", "body"},
    "correct": {"title", "body", "reason"},
    "withdraw": {"reason"},
}
HERE = Path(__file__).resolve().parent


def parse_turn(raw, receipts, model):
    """Join by actual Pi tool call ID, retaining completion order, never reasoning."""
    starts = {}
    events = []
    answer = []
    session = None
    for line in raw.splitlines():
        x = json.loads(line)
        kind = x.get("type")
        if kind == "session":
            require(not session)
            session = x["id"]
        elif kind == "tool_execution_start":
            require(x["toolName"] in TOOLS and x["toolCallId"] not in starts)
            starts[x["toolCallId"]] = x["toolName"]
        elif kind == "tool_execution_end":
            call = x["toolCallId"]
            name = starts.pop(call)
            event = receipts.pop(call)
            require(name == x["toolName"] and event["action"] == TOOLS[name])
            require((event["status"] != 200) == bool(x.get("isError")))
            content = json.loads(x["result"]["content"][0]["text"])
            require(content == event.get("result", {"status": event["status"]}))
            events.append(event)
        elif kind == "message_end" and x["message"].get("role") == "assistant":
            m = x["message"]
            require(
                m["model"] == model and m.get("stopReason") not in ("error", "aborted")
            )
            text = "".join(s["text"] for s in m["content"] if s["type"] == "text")
            if text.strip():
                answer.append([len(events), safe(text)])
    require(session and answer and not receipts and not starts)
    return {
        "session": session,
        "model": model,
        "fresh": True,
        "events": events,
        "answer": answer,
        "status": 200,
    }


def run_pi(config, operation, prompt, dispatch=None):
    receipts = {}
    fault = threading.Event()

    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(5)
                x = json.loads(self.rfile.readline(65536))
                require(
                    dispatch
                    and not fault.is_set()
                    and x["call"] not in receipts
                    and len(receipts) < 64
                )
                event = dispatch(TOOLS[x["name"]], x["args"])
                receipts[x["call"]] = event
                self.wfile.write(json.dumps(event).encode())
            except Exception:  # noqa: BLE001 - never return raw CLI errors
                fault.set()
                self.wfile.write(b'{"status":503}')

    with tempfile.TemporaryDirectory() as cwd:
        sock = str(Path(cwd) / "tool")
        flags = (
            ["--no-tools"]
            if not dispatch
            else [
                "-e",
                str(HERE / "qa_tools.mjs"),
                "--tools",
                "mars_search,mars_read" if operation == "read" else "mars_publish",
            ]
        )
        args = [
            "pi",
            "--no-session",
            "--no-extensions",
            "--no-context-files",
            "--no-skills",
            "--no-prompt-templates",
            "--no-themes",
            "--no-approve",
            "--no-builtin-tools",
            *flags,
            "--provider",
            config["provider"],
            "--model",
            config["model"],
            "--thinking",
            "off",
            "--mode",
            "json",
            "-p",
            prompt,
        ]
        # Dedicated model home is provisioned separately from CoForge. No Agent env forwarded.
        env = {
            "PATH": os.environ["PATH"],
            "HOME": config["model_home"],
            "PI_SKIP_VERSION_CHECK": "1",
            "MARS_QA_SOCKET": sock,
            "MARS_QA_TOOL": operation,
        }
        with socketserver.UnixStreamServer(sock, Request) as server:
            thread = threading.Thread(
                target=server.serve_forever, args=(0.05,), daemon=True
            )
            thread.start()
            try:
                result = subprocess.run(
                    args,
                    cwd=cwd,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=270 if dispatch else 30,
                    check=True,
                )
            finally:
                server.shutdown()
                thread.join()
        require(not fault.is_set())
        return parse_turn(result.stdout, receipts, config["model"])
