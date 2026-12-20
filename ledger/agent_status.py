"""Local managed-mode adapter boundary. No platform HTTP contract or user-selected URLs."""
import json
from pathlib import Path
import socket
import stat

from .delegated_dm import unique_fields

SOCKET = Path("/run/mars-agent/status.sock")
MARKER = Path("/data/.mars-managed-agents")
MAX_REPLY = 65536


def query(**subject):
    # A fresh Unix packet socket per decision. Bounded sends/reads, no retries or cached grants.
    directory = SOCKET.parent.lstat()
    node = SOCKET.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o022
            or not stat.S_ISSOCK(node.st_mode) or node.st_mode & 0o002):
        raise OSError("Unsafe Agent status mount")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(1)
        client.connect(str(SOCKET))
        request = json.dumps(subject).encode()
        if client.send(request) != len(request):
            raise OSError("Incomplete Agent status request")
        reply = client.recv(MAX_REPLY + 1)
    if not reply or len(reply) > MAX_REPLY:
        raise ValueError("Invalid Agent status reply")
    return json.loads(reply.decode(), object_pairs_hook=unique_fields)


def selected(env, *, check=False):
    mode = env.get("MARS_AGENT_ACCESS", "legacy")
    if mode == "legacy":
        # A lost environment entry on restart must not expose pre-existing grants.
        try:
            MARKER.lstat()
        except FileNotFoundError:
            try:
                SOCKET.parent.lstat()
            except FileNotFoundError:
                return False
        raise SystemExit("Managed Agent configuration required")
    if mode != "managed" or env.get("MARS_MODE") != "hosted" or "MARS_PRIVATE_TRIAL" in env:
        raise SystemExit("Invalid managed Agent configuration")
    try:
        # Persist the choice even if the first status probe fails. Health checks never write.
        if not check:
            MARKER.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(MARKER.lstat().st_mode):
            raise OSError
        ready = query(check=True)
        if not isinstance(ready, dict) or ready.keys() != {"ready"} or ready["ready"] is not True:
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise SystemExit("Managed Agent status unavailable") from None
    return True
