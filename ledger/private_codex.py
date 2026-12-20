"""Launch fragments for a host-provisioned Agent. Never merge personal settings."""
from pathlib import Path
import shlex
import sys

from .private_owner import owned
from .private_startup import selection


def private_codex(profile, client_home):
    """Return data only. The host owns the directory, identity and process lifetime."""
    profile, client_home = Path(profile), Path(client_home)
    cfg = selection(profile)
    runtime = cfg.get("runtime", {})
    if (not client_home.is_absolute() or client_home.resolve(strict=True) != client_home
            or client_home == (Path.home() / ".codex").resolve()):
        raise ValueError("Supply a dedicated Agent CODEX_HOME")
    owned(client_home)
    # The host renders these fragments in a clean directory, never over user files.
    for name in ("config.toml", "hooks.json"):
        if (client_home / name).exists() or (client_home / name).is_symlink():
            raise ValueError("Refusing to merge existing Codex settings")
    data = Path(cfg["data"])
    if (not data.is_absolute() or data.resolve(strict=True) != data
            or data == (Path.home() / ".local/share/memory-ledger").resolve()):
        raise ValueError("Expected a separate private data directory")
    sessions = runtime.get("sessionsRoot", {}).get("codex")
    capture = runtime.get("capture") is True
    if (capture or sessions is not None) and sessions != str(client_home / "sessions"):
        raise ValueError("Expected this Agent's Codex sessions directory")

    # Never inherit the personal endpoint, standard hooks or the user's MCP table.
    connectors = Path(__file__).resolve().parents[1] / "connectors"
    env = {"MARS_PRIVATE_STARTUP": str(profile)}
    servers = {}
    if runtime.get("tools") is True:
        servers["mars_private"] = {
            "command": sys.executable,
            "args": ["-I", "-B", str(connectors / "codex_mcp.py"), "--private"],
            "env": env.copy(),
        }
    hooks = {}
    events = [("SessionStart", 4)]
    if servers:
        events.append(("UserPromptSubmit", 3))
    if capture or servers:
        events.append(("Stop", 10))
    for event, timeout in events:
        command = shlex.join([sys.executable, "-I", "-B", str(connectors / "codex_hook.py"),
                              "--private", event])
        if event == "Stop" and not capture:
            command += " --schedule-only"
        hooks[event] = [{"hooks": [{"type": "command", "command": command, "timeout": timeout}]}]
    return {"env": {**env, "CODEX_HOME": str(client_home)}, "mcp_servers": servers, "hooks": hooks}
