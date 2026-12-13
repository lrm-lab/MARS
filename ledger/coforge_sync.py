"""Mirror an explicit allowlist of readable CoForge team-memory heads to MARS."""
import argparse
from http.client import HTTPException
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .coforge_login import NoRedirect
from .protocol import space_credential
from .scoped import uuid_argument


SOURCE_WITHDRAWN = {"MEMORY_NOT_FOUND", "MEMORY_DISABLED", "MEMORY_FORBIDDEN", "FORBIDDEN"}
SOURCE_ERROR = re.compile(r"^Code: ([A-Z_]+)$", re.MULTILINE)
SOURCE_STATUS = re.compile(r"^Proxy upstream status: ([0-9]{3})$", re.MULTILINE)
KINDS = {"decision": "decision", "preference": "preference", "fact": "fact", "experience": "insight"}
MAX_RESPONSE = 1024 * 1024


def source_refusal(process):
    for output in (process.stderr, process.stdout):
        if len(output.encode()) > MAX_RESPONSE:
            continue
        if match := SOURCE_ERROR.search(output):
            status = SOURCE_STATUS.search(output)
            return match[1], int(status[1]) if status else None
        try:
            document = json.loads(output)
        except ValueError:
            continue
        failure = document.get("error") if isinstance(document, dict) else None
        code = failure.get("code") if isinstance(failure, dict) else None
        if isinstance(code, str):
            proxy = failure.get("proxy")
            return code, proxy.get("upstream_status") if isinstance(proxy, dict) else None
    return None, None


def source_entry(source_id):
    """Ask the current CoForge Agent for a current head; its native permissions apply."""
    try:
        process = subprocess.run(
            ["coforge", "memory", "get", "--scope", "team", "--id", source_id, "--json"],
            text=True, capture_output=True, timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        raise OSError("CoForge team source timed out") from None
    if process.returncode:
        code, _ = source_refusal(process)
        if code in SOURCE_WITHDRAWN:
            return None
        raise OSError("CoForge team source temporarily unavailable")
    if len(process.stdout.encode()) > MAX_RESPONSE:
        raise OSError("CoForge team source response was too large")
    data = json.loads(process.stdout)
    entries = data.get("entries") if isinstance(data, dict) and data.get("status") == "ok" else None
    if (not isinstance(entries, list) or len(entries) != 1
            or not isinstance(entries[0], dict) or entries[0].get("id") != source_id):
        raise ValueError("CoForge returned an invalid current memory")
    return entries[0]


def http_origin(value, *, loopback=False):
    if not isinstance(value, str):
        raise ValueError("Invalid service origin")
    url = urlsplit(value)
    allow_http = loopback and url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}
    if ((url.scheme != "https" and not allow_http) or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.fragment or url.query or any(c.isspace() for c in value)):
        raise ValueError("Invalid service origin")
    return value.rstrip("/")


class MirrorClient:
    def __init__(self, origin, space, token_path):
        self.endpoint = http_origin(origin, loopback=True) + "/v1/spaces/" + uuid_argument(space, "space") + "/mirrors/"
        self.token_path = token_path
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def send(self, source_id, event=None):
        token = space_credential(self.token_path)
        request = Request(self.endpoint + uuid_argument(source_id, "source_id"),
                          method="GET" if event is None else "PUT",
                          data=None if event is None else json.dumps(event, ensure_ascii=False).encode(),
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=8) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as error:
            error.close()
            if event is None and error.code == 404:
                return None
            raise OSError(f"MARS mirror operation failed (HTTP {error.code})") from None
        except HTTPException:
            raise OSError("MARS mirror response interrupted") from None
        if len(raw) > MAX_RESPONSE:
            raise OSError("MARS mirror response was too large")
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get("source_id") != source_id:
            raise ValueError("MARS returned an invalid mirror state")
        return result


def approved_records(config):
    origin = http_origin(config["coforge_origin"])
    records = config["records"]
    if not isinstance(records, list):
        raise ValueError("An explicit source allowlist is required")
    entries = {}
    for item in records:
        source_id = uuid_argument(item["id"], "id")
        if source_id in entries:
            raise ValueError("Duplicate CoForge record ID")
        channel, project = item["channel_id"], item["project_id"]
        for field, value in (("channel_id", channel), ("project_id", project)):
            if value is not None:
                uuid_argument(value, field)
        source_url = item["source_url"]
        if not isinstance(source_url, str):
            raise ValueError("Use an authorized CoForge reference URL")
        url = urlsplit(source_url)
        if not source_url.startswith(origin + "/") or not url.path.lstrip("/") or url.username is not None:
            raise ValueError("Use an authorized CoForge reference URL")
        enabled = item.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("Invalid record enable setting")
        entries[source_id] = (channel, project, source_url, enabled)
    return entries


def sync_record(client, source_id, approved, lease, read_source):
    channel, project, source_url, enabled = approved
    mirror = client.send(source_id)
    source = read_source(source_id) if enabled else None
    if source is not None and (source.get("channelId"), source.get("projectId")) != (channel, project):
        source = None
    if source is None and mirror is None and enabled:
        return "unavailable"
    sequence = mirror["version"] if mirror else 0
    revision = source.get("revision") if source is not None else (mirror["source_revision"] if mirror else 1)
    if type(revision) is not int or revision < 1:
        raise ValueError("CoForge returned an invalid revision")
    state = source.get("status") if source is not None else "deleted"
    if state not in ("active", "archived", "deleted"):
        raise ValueError("CoForge returned an invalid record state")
    if state != "active" and mirror is not None and mirror["state"] == state and mirror["source_revision"] == revision:
        return state
    event = {"state": state, "source_revision": revision, "if_version": sequence, "version": sequence + 1}
    if channel is not None:
        event["source_channel_id"] = channel
    if state == "active":
        event.update(title=source["title"], body=source["content"], kind=KINDS[source["kind"]],
                     pinned=source.get("pinned", False), lease_seconds=lease, source_url=source_url)
    outcome = client.send(source_id, event)
    if outcome["version"] != sequence + 1 or outcome["state"] != state:
        raise OSError("MARS projection advanced concurrently")
    return state


def replicate(config_path, *, read_source=source_entry):
    # Reserve every ID durably before the first network write. A crash or a
    # lost response must not make a removed record disappear from our worklist.
    snapshot = config_path.read_bytes()
    settings = json.loads(snapshot)
    if not isinstance(settings, dict):
        raise ValueError("Expected a synchronization configuration object")
    lease = settings.get("lease_seconds", 300)
    if type(lease) is not int or not 30 <= lease <= 3600:
        raise ValueError("Lease must be between 30 and 3600 seconds")
    records = approved_records(settings)
    client = MirrorClient(settings["mars_origin"], settings["space"], config_path.parent / settings["token_file"])
    counts = {"active": 0, "archived": 0, "deleted": 0, "unavailable": 0, "failed": 0}
    journal = config_path.with_name(config_path.name + ".state.sqlite3")
    journal.touch(mode=0o600, exist_ok=True)
    binding = json.dumps([http_origin(settings["coforge_origin"]), client.endpoint])
    with closing(sqlite3.connect(journal)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if config_path.read_bytes() != snapshot:
                raise ValueError("Synchronization configuration changed")
            db.execute("CREATE TABLE IF NOT EXISTS tracked (id TEXT PRIMARY KEY, channel TEXT, binding TEXT)")
            for identifier, channel, saved in db.execute("SELECT id, channel, binding FROM tracked"):
                if binding != saved or (identifier in records and records[identifier][0] != channel):
                    raise ValueError("Withdraw the previous scope before changing the Space or channel")
            db.executemany("INSERT OR IGNORE INTO tracked VALUES (?, ?, ?)",
                           ((key, item[0], binding) for key, item in records.items()))
        with db:
            db.execute("BEGIN IMMEDIATE")
            saved = {}
            for identifier, channel, prior in db.execute("SELECT id, channel, binding FROM tracked"):
                if prior != binding or (identifier in records and records[identifier][0] != channel):
                    raise ValueError("Concurrent synchronization changed the scope")
                saved[identifier] = channel
            removed = {key: (channel, None, None, False) for key, channel in saved.items() if key not in records}
            disabled = {key: item for key, item in records.items() if not item[3]}
            for source_id, approval in {**removed, **disabled, **records}.items():
                if config_path.read_bytes() != snapshot:
                    raise ValueError("Synchronization configuration changed")
                if source_id not in saved:
                    raise ValueError("Concurrent synchronization changed the worklist")
                try:
                    state = sync_record(client, source_id, approval, lease, read_source)
                    counts[state] += 1
                    if source_id in removed and state in ("deleted", "unavailable"):
                        db.execute("DELETE FROM tracked WHERE id=?", (source_id,))
                except (OSError, KeyError, TypeError, ValueError):
                    counts["failed"] += 1
    return counts, lease


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--watch", action="store_true", help="Refresh the allowlist before leases expire")
    args = parser.parse_args()
    try:
        while True:
            try:
                counts, lease = replicate(args.config)
            except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
                if not args.watch:
                    parser.exit(1, f"CoForge MARS synchronization could not start ({type(error).__name__})\n")
                counts, lease = {"failed": type(error).__name__}, 30
            print(json.dumps(counts), flush=True)
            if not args.watch:
                return min(counts["failed"], 1)
            sleep(min(5, lease / 3) if counts.get("failed") else lease / 3)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
