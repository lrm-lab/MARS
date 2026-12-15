"""Pi's local startup bridge. Only invoked under explicit selection."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.private_startup import private_context

if __name__ == "__main__":
    if len(sys.argv) == 3:
        sys.stdout.write(private_context("pi", sys.argv[1], sys.argv[2]))
    else:
        from ledger.private_recall import capture, tool
        try:
            session, cwd, name = sys.argv[1:]
            args = json.load(sys.stdin)
            result = (capture("pi", session, cwd, args.get("file")) if name == "capture"
                      else tool("pi", session, cwd, name, args))
            print(json.dumps(result, ensure_ascii=False))
        except Exception:
            sys.exit(1)
