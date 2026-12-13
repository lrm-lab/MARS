"""Exercise an allowlisted CoForge source, MARS mirror, expiry and cross-team recall."""
from contextlib import redirect_stdout
from http.client import IncompleteRead
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.request import OpenerDirector
from uuid import uuid4

from scoped_smoke import exchange, scoped_server, url

from ledger.coforge_sync import main as sync_main, replicate, source_entry
from ledger.scoped import SpaceCatalog

ISSUER_ORIGIN = "https://coforge.test"


def check_watch_reload(config, source, endpoint, search_route, viewer):
    approved = config.read_text()
    config.write_text('{"records": [')
    edits = iter(["[]", approved, None])
    stdout = StringIO()

    def edit_configuration(_):
        edit = next(edits)
        if edit is None:
            raise KeyboardInterrupt
        assert exchange(endpoint, search_route, viewer)[1]["items"] == []
        config.write_text(edit)

    completed = CompletedProcess(args=[], returncode=0, stderr="",
                                 stdout=json.dumps({"status": "ok", "entries": [source]}))
    with (patch("sys.argv", ["coforge_sync", "--config", str(config), "--watch"]),
          patch("ledger.coforge_sync.sleep", side_effect=edit_configuration),
          patch("ledger.coforge_sync.subprocess.run", return_value=completed) as cli,
          patch("ledger.team_mirror.time", return_value=135), patch("ledger.scoped.time", return_value=135),
          redirect_stdout(stdout)):
        assert sync_main() == 0
        assert cli.call_count == 1
        assert exchange(endpoint, search_route, viewer)[1]["items"]
    invalid_json, invalid_shape, good = map(json.loads, stdout.getvalue().splitlines())
    assert invalid_json == {"failed": "JSONDecodeError"}
    assert invalid_shape == {"failed": "ValueError"}
    assert good["active"] == 1


def check_interrupted_withdrawal(config, source):
    settings = json.loads(config.read_text())
    other = str(uuid4())
    settings["records"].append({**settings["records"][0], "id": other})
    config.write_text(json.dumps(settings))
    assert replicate(config, read_source=lambda key: {**source, "id": key})[0]["active"] == 2
    config.write_text(json.dumps({**settings, "records": []}))
    real_open = OpenerDirector.open
    interrupted = False
    sleeps = []

    def interrupt_once(opener, request, **kwargs):
        nonlocal interrupted
        if not interrupted and request.get_method() == "GET":
            interrupted = True
            response = MagicMock()
            response.__enter__.return_value.read.side_effect = IncompleteRead(b"partial")
            return response
        return real_open(opener, request, **kwargs)

    def tick(delay):
        sleeps.append(delay)
        if len(sleeps) == 2:
            raise KeyboardInterrupt

    stdout = StringIO()
    with (patch("sys.argv", ["coforge_sync", "--config", str(config), "--watch"]),
          patch.object(OpenerDirector, "open", interrupt_once),
          patch("ledger.coforge_sync.sleep", side_effect=tick), redirect_stdout(stdout)):
        assert sync_main() == 0
    first, retry = map(json.loads, stdout.getvalue().splitlines())
    assert interrupted and sleeps == [5, 10]
    assert first["failed"] == first["deleted"] == 1
    assert retry["failed"] == 0 and retry["deleted"] == 1
    assert replicate(config)[0]["deleted"] == 0


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        catalog = SpaceCatalog(root)
        space = catalog.create_space("work", "team", "operations")["space"]
        sync = catalog.issue(space, "sync", "sync")["token"]
        viewer = catalog.issue(space, "reader", "read")["token"]
        identifier, channel, project = map(str, (uuid4(), uuid4(), uuid4()))
        approved_url = ISSUER_ORIGIN + "/w/test/memory"
        source = {"id": identifier, "channelId": channel, "projectId": project,
                  "revision": 1, "status": "active", "title": "Mercury time window",
                  "content": "Scheduled window is twenty minutes.", "kind": "decision"}
        token_path = root / "sync.token"
        token_path.touch(mode=0o600)
        token_path.write_text(sync)
        with scoped_server(catalog) as endpoint:
            config = root / "sync.json"
            config.write_text(json.dumps({
                "coforge_origin": ISSUER_ORIGIN, "mars_origin": endpoint, "space": space,
                "token_file": token_path.name, "lease_seconds": 30,
                "records": [{"id": identifier, "channel_id": channel, "project_id": project,
                             "source_url": approved_url}],
            }))
            source_status = f"/v1/spaces/{space}/mirrors/{identifier}"
            search_route = url(space, "?q=Mercury")
            with patch("ledger.team_mirror.time", return_value=100), patch("ledger.scoped.time", return_value=105):
                assert replicate(config, read_source=lambda _: source)[0]["active"] == 1
                first = exchange(endpoint, search_route, viewer)[1]["items"][0]
                assert first["provenance"]["source_version"] == 1
                assert first["provenance"]["source_url"] == approved_url
                assert exchange(endpoint, source_status, viewer)[0] == 403
                assert exchange(endpoint, source_status, sync)[1]["version"] == 1

            # Invalid files must never imply an empty allowlist. A complete
            # empty list is an explicit withdrawal even after a worker restart.
            original = config.read_text()
            config.write_text(json.dumps({**json.loads(original), "records": []}))
            with patch("ledger.scoped.time", return_value=110):
                with patch("ledger.coforge_sync.MirrorClient.send", side_effect=OSError("offline")):
                    assert replicate(config)[0]["failed"] == 1
                assert exchange(endpoint, search_route, viewer)[1]["items"]
                assert replicate(config)[0]["deleted"] == 1
                assert exchange(endpoint, search_route, viewer)[1]["items"] == []
                assert exchange(endpoint, url(space, "/" + first["id"]), viewer)[0] == 404
                assert replicate(config)[0]["deleted"] == 0
            config.write_text(original)
            with patch("ledger.team_mirror.time", return_value=100), patch("ledger.scoped.time", return_value=105):
                assert replicate(config, read_source=lambda _: source)[0]["active"] == 1
                first = exchange(endpoint, search_route, viewer)[1]["items"][0]

            def unavailable(_):
                raise OSError("Source timed out")

            assert replicate(config, read_source=unavailable)[0]["failed"] == 1
            malformed = CompletedProcess(args=[], returncode=0, stderr="",
                                         stdout=json.dumps({"status": "ok", "entries": ["malformed"]}))
            with patch("ledger.coforge_sync.subprocess.run", return_value=malformed):
                assert replicate(config)[0]["failed"] == 1
            with patch("ledger.scoped.time", return_value=131):
                assert exchange(endpoint, search_route, viewer)[1]["items"] == []
                assert exchange(endpoint, url(space, "/" + first["id"]), viewer)[0] == 404
            check_watch_reload(config, source, endpoint, search_route, viewer)
            with patch("ledger.team_mirror.time", return_value=150), patch("ledger.scoped.time", return_value=155):
                assert replicate(config, read_source=lambda _: source)[0]["active"] == 1
                refreshed = exchange(endpoint, search_route, viewer)[1]["items"][0]
                assert refreshed["id"] == first["id"]
                assert refreshed["provenance"]["source_version"] == 1
                assert catalog.store(space).versions(first["id"]) == []
                overwritten = {**source, "content": "Stale ambiguous claim"}
                assert replicate(config, read_source=lambda _: overwritten)[0]["failed"] == 1
                v2 = {**source, "revision": 2, "content": "Approved window is now thirty minutes."}
                assert replicate(config, read_source=lambda _: v2)[0]["active"] == 1
                correct = exchange(endpoint, url(space, "/" + first["id"]), viewer)[1]
                assert "thirty minutes" in correct["body"]
                assert correct["provenance"]["source_version"] == 2
                for refusal in ('Error: Team memory is forbidden\nCode: MEMORY_FORBIDDEN\n',
                                '{"error":{"code":"MEMORY_FORBIDDEN","retryable":false}}'):
                    with patch("ledger.coforge_sync.subprocess.run", return_value=CompletedProcess(
                        args=[], returncode=1, stdout="", stderr=refusal,
                    )):
                        assert replicate(config, read_source=source_entry)[0]["deleted"] == 1
                        assert exchange(endpoint, search_route, viewer)[1]["items"] == []
                    assert replicate(config, read_source=lambda _: v2)[0]["active"] == 1
                assert replicate(config, read_source=lambda _: source)[0]["failed"] == 1
                moved = {**v2, "projectId": str(uuid4())}
                assert replicate(config, read_source=lambda _: moved)[0]["deleted"] == 1
                assert exchange(endpoint, search_route, viewer)[1]["items"] == []
                assert replicate(config, read_source=lambda _: v2)[0]["active"] == 1
                archived = {**v2, "revision": 3, "status": "archived"}
                before_archive = exchange(endpoint, search_route, viewer)[1]["items"][0]
                assert replicate(config, read_source=lambda _: archived)[0]["archived"] == 1
                assert exchange(endpoint, url(space, "/" + before_archive["id"]), viewer)[0] == 404
                assert exchange(endpoint, search_route, viewer)[1]["items"] == []
            check_interrupted_withdrawal(config, {**source, "revision": 4})
            assert exchange(endpoint, search_route, viewer)[1]["items"] == []
    print("CoForge allowlisted sync passed config recovery, revision fidelity, scope change, lease expiry and archive")


if __name__ == "__main__":
    main()
