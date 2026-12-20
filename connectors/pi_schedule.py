"""One local Pi turn, private stdio only. Do not expose this as an MCP tool."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.schedule import ERRORS, check_snapshot, local_intent, snapshot


def serve(reader, writer):
    # Consume the host event once. Neither the prompt nor a previous record is cached.
    intent = local_intent(json.loads(reader.readline()))
    reads = {}

    def respond(message):
        op, key, title, body = message
        if op == "read":
            reads[key] = snapshot({"title": title, "body": body})
            return {}
        if op not in ("save", "correct"):
            raise ValueError("Invalid operation")
        prior = reads.get(key) if op == "correct" else None
        status = check_snapshot(intent, title=title, body=body, prior=prior)
        if (status == "ok" and op == "correct" and not prior and intent.get("can_keep")
                and intent.get("time_only")):
            return {"error": "Read the current record before changing its time to preserve recurrence."}
        return {"error": ERRORS[status]} if status in ERRORS else {"schedule": status}

    while True:
        line = reader.readline()
        if not line:
            return
        reply = respond(json.loads(line))
        del line
        print(json.dumps(reply), file=writer, flush=True)


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout)
