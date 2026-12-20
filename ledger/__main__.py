import argparse
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from .adapters import session_files, snapshot
from .protocol import ROOT, SPACE, call


def configure_codex(home, *, base=None, remove=False):
    hooks_file = home / "hooks.json"
    if remove and not hooks_file.exists():
        return hooks_file
    home.mkdir(parents=True, exist_ok=True)
    hooks = json.loads(hooks_file.read_text()) if hooks_file.exists() else {}
    if not isinstance(hooks, dict) or not isinstance(hooks.setdefault("hooks", {}), dict):
        raise ValueError("Unsupported hooks.json format")
    base = base or shlex.join([sys.executable, str(ROOT / "connectors/codex_hook.py")])
    for name, timeout in (("SessionStart", 4), ("UserPromptSubmit", 3), ("Stop", 10), ("SessionEnd", 3)):
        command = f"{base} {name}"
        entry = {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}
        if remove:
            group = hooks["hooks"].get(name, [])
            if entry in group:
                group.remove(entry)
                if not group:
                    del hooks["hooks"][name]
            continue
        group = hooks["hooks"].setdefault(name, [])
        if not any(handler.get("command") == command for item in group for handler in item["hooks"]):
            group.append(entry)
    new = json.dumps(hooks, indent=2, ensure_ascii=False) + "\n"
    if hooks_file.exists():
        old = hooks_file.read_text()
        if old == new:
            return hooks_file
    with tempfile.NamedTemporaryFile(mode="w", dir=home, prefix="ledger-hooks-", delete=False) as tmp:
        tmp.write(new)
    os.replace(tmp.name, hooks_file)
    return hooks_file


def import_history(args):
    paths = sorted(set(args.path or session_files(args.source)), key=lambda p: p.stat().st_mtime, reverse=True)
    paths = paths[:args.limit] if args.limit else paths
    results = {"source": args.source, "space": args.space, "files": len(paths), "eligible": 0,
               "saved": 0, "skipped": 0, "errors": 0, "preview": not args.apply}
    for path in paths:
        try:
            data = snapshot(path, args.source, args.space)
            if {item["role"] for item in data["messages"]} != {"user", "assistant"}:
                results["skipped"] += 1
                continue
            results["eligible"] += 1
            if args.apply:
                result = call("capture", data, timeout=20)
                results["saved" if result["saved"] else "skipped"] += 1
        except (ValueError, OSError) as error:
            results["errors"] += 1
            print(f"{path.name}: {error}", file=sys.stderr)
    print(json.dumps(results, ensure_ascii=False))
    return 1 if results["errors"] else 0


def main():
    parser = argparse.ArgumentParser(prog="python3 -m ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    finder = commands.add_parser("search")
    finder.add_argument("query")
    finder.add_argument("--space", default=SPACE)
    finder.add_argument("--limit", type=int, default=12)
    reader = commands.add_parser("show")
    reader.add_argument("id")
    importer = commands.add_parser("import-history")
    importer.add_argument("source", choices=("pi", "codex"))
    importer.add_argument("path", type=Path, nargs="*")
    importer.add_argument("--space", default=SPACE)
    importer.add_argument("--limit", type=int, default=20, help="0 imports all matching files")
    importer.add_argument("--apply", action="store_true")
    setup = commands.add_parser("codex-hooks")
    setup.add_argument("--home", type=Path, default=Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")))
    models = commands.add_parser("setup-models", help="Check models and optionally download to local Ollama")
    models.add_argument("--terminal", action="store_true", help="Use a terminal on a headless server")
    args = parser.parse_args()
    try:
        if args.command == "setup-models":
            from .setup_wizard import launch
            return launch(args.terminal)
        if args.command == "search":
            print(json.dumps(call("search?" + urlencode({"q": args.query, "space": args.space, "limit": args.limit})),
                             indent=2, ensure_ascii=False))
        elif args.command == "show":
            from urllib.parse import quote
            print(json.dumps(call("entries/" + quote(args.id, safe="")), indent=2, ensure_ascii=False))
        elif args.command == "import-history":
            return import_history(args)
        elif args.command == "codex-hooks":
            if "MARS_PRIVATE_STARTUP" in os.environ:
                raise ValueError("Use dedicated private Codex hooks for this Agent")
            print(configure_codex(args.home))
            print(shlex.join(["codex", "mcp", "add", "memory-ledger", "--", sys.executable,
                              str(ROOT / "connectors/codex_mcp.py")]))
    except (OSError, ValueError, KeyError) as error:
        print(f"Memory Ledger: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
