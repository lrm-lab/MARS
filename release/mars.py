#!/usr/bin/env -S python3 -I -B
"""MARS local command. Client options apply only to the launched process."""
import json
import os
from pathlib import Path
import shlex
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
HELP = """mars serve [--port PORT] [--data DIR]   Start local Web
mars pi [args...]                       Run Pi with the MARS extension
mars codex [args...]                    Run Codex with MARS MCP
mars codex-hooks install|remove          Opt in or out of persistent Codex hooks
mars --version                           Print the installed release"""


def main():
    cmd, *args = sys.argv[1:] or ["--help"]
    if cmd == "--version":
        print((ROOT / "VERSION").read_text().strip())
    elif cmd == "serve":
        from ledger.server import main as serve
        sys.argv = ["mars serve", *args]
        serve(model_help="Keyword search is available. For optional model setup see "
                         "https://github.com/lrm-lab/MARS#readme")
    elif cmd == "pi":
        os.environ.setdefault("LEDGER_CAPTURE", "0")
        os.execvp("pi", ["pi", "--extension", str(ROOT / "connectors/pi.ts"), *args])
    elif cmd == "codex":
        from ledger.protocol import DATA, SPACE
        # Pass the selected store explicitly, including through Codex's filtered MCP env.
        quote = lambda value: json.dumps(str(value), ensure_ascii=False)
        config = ("mcp_servers.mars_local={command=" + quote(sys.executable)
                  + ",args=[\"-I\",\"-B\"," + quote(ROOT / "connectors/codex_mcp.py")
                  + "],env={LEDGER_DATA=" + quote(DATA.absolute()) + ",LEDGER_SPACE=" + quote(SPACE) + "}}")
        os.execvp("codex", ["codex", "-c", config, *args])
    elif cmd == "codex-hooks" and args in (["install"], ["remove"]):
        from ledger.__main__ import configure_codex
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        base = shlex.join([str(Path.home() / ".local/bin/mars"), "_hook"])
        print(configure_codex(home, base=base, remove=args == ["remove"]))
    elif cmd == "_hook":
        from connectors.codex_hook import main as hook
        sys.argv = ["mars _hook", *args]
        hook()
    elif cmd in ("-h", "--help"):
        print(HELP)
    else:
        sys.exit(HELP)


if __name__ == "__main__":
    main()
