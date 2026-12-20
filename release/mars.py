#!/usr/bin/env -S python3 -I -B
"""MARS local command. Client options apply only to the launched process."""
import json
import os
from pathlib import Path
import re
import shlex
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
HELP = """mars serve [--port PORT] [--data DIR]   Start local Web
mars connect Pi|Codex [ORIGIN_OR_GROUP_LINK] [--manual]  连接 MARS 云端 (or set MARS_CLOUD_ORIGIN)
mars connections                       List saved personal connections offline
mars pi|codex --connection ID          Use one named connection for this run
mars pi|codex --cloud-profile FILE     Start with one confirmed read-only profile
mars pair-published ORIGIN GROUP [--browser Pi|Codex]  Pair and verify a group device
mars pi --published-profile FILE        Start Pi with one paired group
mars codex --published-profile FILE     Start Codex with one paired group
mars pi [args...]                       Run Pi with the MARS extension
mars codex [args...]                    Run Codex with MARS MCP
mars codex-hooks install|remove          Opt in or out of persistent Codex hooks
mars pair-write ORIGIN SPACE NEW_DIR     Prepare a personal device for browser approval
mars pi|codex --personal-write-profile FILE  Use one approved personal Space for this run
mars --version                           Print the installed release"""


def personal_connection(device):
    if not re.fullmatch("[0-9a-f]{10}", device):
        raise ValueError()
    root = Path.home()/".config/mars"/("cloud-" + device)
    path = root/"profile.json"
    if root.is_symlink() or path.is_symlink() or (root/"device.token").is_symlink():
        raise ValueError()
    profile = json.loads(path.read_text())
    meta = profile["connection"]
    client = meta["client"]
    binding = profile["spaces"]["personal"]
    write = binding["write"]
    if (meta["device"] != device or client not in ("Pi", "Codex") or
            set(profile["spaces"]) != {"personal"} or binding["token_file"] != "device.token"
            or type(write) is not bool or binding["view"] != ("personal-write" if write else "personal")):
        raise ValueError()
    from scoped_mcp import Profiles
    selected = Profiles(path)
    return path, client.lower(), write, selected


def choose_connection(cmd, args):
    sys.path.insert(0, str(ROOT / "connectors"))
    errors = (KeyError, OSError, TypeError, ValueError, AttributeError)
    if cmd == "connections":
        if args:
            sys.exit("Usage: mars connections")
        print("Saved devices · local list only · use mars pi|codex --connection ID")
        for directory in sorted((Path.home()/".config/mars").glob("cloud-*")):
            device = directory.name[6:]
            try:
                _, client, write, selected = personal_connection(device)
            except errors:
                continue
            print(device, client, "read-write" if write else "read-only",
                  json.dumps(selected.endpoint), selected.spaces["personal"][0])
        return
    flags = ("--connection", "--personal-write-profile", "--cloud-profile", "--published-profile")
    if (args[:1] != ["--connection"] or len(args) < 2
            or any(arg.split("=", 1)[0] in flags for arg in args[1:])):
        sys.exit("Choose exactly one --connection ID outside managed sessions")
    try:
        path, client, write, selected = personal_connection(args[1])
        if client != cmd:
            raise ValueError()
        # Reconfirm live access before starting. Never switch to another profile.
        items = selected.call("mars_search", {"space": "personal", "q": ""})["items"]
        if not isinstance(items, list) or any(item["space"] != selected.spaces["personal"][0] for item in items):
            raise ValueError()
    except errors:
        sys.exit("Connection unavailable. Check mars connections and device access. No client started.")
    os.environ.update(MARS_CLOUD_PERSONAL="1", LEDGER_CAPTURE="0")
    args[:2] = ["--personal-write-profile" if write else "--cloud-profile", str(path)]


def main():
    cmd, *args = sys.argv[1:] or ["--help"]
    if "MARS_PRIVATE_STARTUP" in os.environ and cmd in ("pi", "codex", "codex-hooks"):
        sys.exit("Personal client settings are unavailable in private mode. Use the dedicated Agent launcher.")
    if cmd == "codex":
        print("One run only. Existing user MCP servers and trusted hooks may also run. "
              "Check for duplicate memory_ledger and automatic capture.", file=sys.stderr)
    if cmd == "connections":
        return choose_connection(cmd, args)
    if cmd in ("pi", "codex") and any(arg.split("=", 1)[0] == "--connection" for arg in args):
        choose_connection(cmd, args)
    if cmd in ("pi", "codex") and any(arg.split("=", 1)[0] == "--personal-write-profile" for arg in args):
        if (args[0] != "--personal-write-profile" or len(args) < 2 or
                any(arg.split("=", 1)[0] in ("--personal-write-profile", "--cloud-profile", "--published-profile")
                    for arg in args[1:])):
            sys.exit("Choose exactly one --personal-write-profile FILE immediately after pi or codex")
    if cmd == "--version":
        print((ROOT / "VERSION").read_text().strip())
    elif cmd == "pair-write":
        os.execv(sys.executable, [sys.executable, "-B", str(ROOT / "connectors/scoped_mcp.py"),
                                  "--pair-write", *args])
    elif cmd in ("pi", "codex") and args[:1] == ["--personal-write-profile"]:
        path = Path(args[1]).expanduser().absolute()
        try:
            from ledger.protocol import space_credential
            profiles = json.loads(path.read_text())["spaces"]
            entry = profiles["personal"]
            if (set(profiles) != {"personal"} or entry["view"] != "personal-write"
                    or entry["write"] is not True or entry["token_file"] != "device.token"):
                raise ValueError()
            space_credential(path.parent / "device.token")
        except (KeyError, OSError, TypeError, ValueError):
            sys.exit("Use the separate profile.json from pair-write. No other Space was selected.")
        # Only the selected child process. Never edit the installed hooks or user config.
        os.environ.update(MARS_CLOUD_PERSONAL="1", LEDGER_CAPTURE="0")
        if cmd == "pi":
            os.environ.update(MARS_PROFILE=str(path), MARS_PYTHON=sys.executable)
            os.execvp("pi", ["pi", "--extension", str(ROOT / "connectors/pi-scoped.ts"), *args[2:]])
        argv = ["-B", str(ROOT / "connectors/scoped_mcp.py"), "--profile", str(path)]
        config = ("mcp_servers.mars_personal={command=" + json.dumps(sys.executable, ensure_ascii=False)
                  + ",args=" + json.dumps(argv, ensure_ascii=False) + "}")
        os.execvp("codex", ["codex", "-c", config, *args[2:]])
    elif cmd == "serve":
        from ledger.server import main as serve
        sys.argv = ["mars serve", *args]
        serve(model_help="Keyword search is available. For optional model setup see "
                         "https://github.com/lrm-lab/MARS#readme")
    elif cmd in ("connect", "pair-published"):
        if cmd == "connect" and args and (len(args) == 1 or args[1].startswith("--")):
            origin = os.environ.get("MARS_CLOUD_ORIGIN")
            if not origin or "#" in origin:
                sys.exit("Provide the MARS service origin once or set MARS_CLOUD_ORIGIN")
            args.insert(1, origin)
        os.execv(sys.executable, [sys.executable, "-B", str(ROOT / "connectors/scoped_mcp.py"),
                                  "--"+cmd, *args])
    elif cmd in ("pi", "codex") and args[:1] in (["--published-profile"], ["--cloud-profile"]):
        if len(args) < 2:
            sys.exit("Expected the saved profile.json")
        path = Path(args[1]).expanduser().absolute()
        try:
            profile = json.loads(path.read_text())
            personal = args[0] == "--cloud-profile" and "personal" in profile["spaces"]
            alias, view = ("personal","personal") if personal else ("project","published")
            binding = profile["spaces"][alias]
            if (set(profile["spaces"]) != {alias} or binding["view"] != view
                    or binding["write"] is not False or binding["token_file"] != "device.token"):
                raise ValueError()
        except (KeyError, OSError, TypeError, ValueError):
            sys.exit("Expected a paired read-only profile")
        if cmd == "pi":
            os.environ.update(MARS_PROFILE=str(path), MARS_PYTHON=sys.executable)
            os.execvp("pi", ["pi", "--extension", str(ROOT / "connectors/pi-scoped.ts"), *args[2:]])
        argv = ["-B", str(ROOT / "connectors/scoped_mcp.py"), "--profile", str(path)]
        config = ("mcp_servers."+("mars_personal" if personal else "mars_group")+"={command=" + json.dumps(sys.executable, ensure_ascii=False)
                  + ",args=" + json.dumps(argv, ensure_ascii=False) + "}")
        os.execvp("codex", ["codex", "-c", config, *args[2:]])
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
        if args == ["install"]:
            print("Persistent in this CODEX_HOME. Trusted hooks can inject and capture even without MCP. "
                  "Do not share this directory with Agents.", file=sys.stderr)
        else:
            print("Only unchanged installer hooks are removed. Existing MCP servers and other hooks remain.",
                  file=sys.stderr)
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
