"""Run inside a loopback-only disposable test home. Scripted inference, actual Codex CLI."""
import os
import sys
from contextlib import ExitStack

from codex_schedule_client import launch
from ledger.private_recall import samples
from ledger.private_startup import selected


def exercise(mode, baseline):
    with ExitStack() as stack:
        run, fixture = launch(stack, mode)
        old, new = "每天 09:00", "每天 14:00"
        (created,) = run("请记住训练每天 09:00", ("remember", {"title": "训练", "body": old}))

        def head(count, body):
            if mode == "private":
                with selected(fixture.root / "startup.json", "codex", "mcp-global", str(fixture.root)) as (
                    cfg, records, _
                ):
                    (row,) = samples(records, cfg["space"], None).values()
                    assert row["key"] == created["entries"][0]["key"]
                    with records.store.connect() as db:
                        assert db.execute("SELECT count(*) FROM private_revisions WHERE key=?",
                                          (row["key"],)).fetchone()[0] == count
                    version = row["revision"]
                    stable = row["key"]
            else:
                if mode == "device":
                    device = fixture.device
                    (item,) = device.alice(device.path)["items"]
                    row = device.alice(device.path + "/" + item["id"])
                else:
                    (item,) = fixture.api("search?space=default&collection=memories")["items"]
                    row = fixture.api("entries/" + item["id"] + "?space=default")
                stable = row["id"]
                version = row["version"]
                assert stable == created["id"] and version == count
            assert row["body"] == body
            print("store", stable, "versions", count, version, body)
            return row["id"], version

        key, version = head(1, old)
        prompt = "只改时间到 14:00"
        fields = dict(id=key, expected_version=version, action="correct", reason="调整时间", title="训练")
        if mode != "private":
            fields["expected_body_length"] = len(old)
        bad = ("revise", dict(fields, body="14:00"))
        if baseline or mode == "default":
            (changed,) = run(prompt, bad)
            assert changed["version"] == head(2, "14:00")[1]
            print("No read, frequency lost", mode)
            return

        wrong = ("revise", dict(bad[1], expected_version="b" * 64 if mode == "private" else 2))
        read = ("read", {"id": key})
        correct = ("revise", dict(fields, body=new))
        denied, first, stale, lost, changed = run(prompt, bad, read, wrong, bad, correct)
        for error in denied, stale:
            assert "Read the current record before changing its time" in error
        assert first["version"] == version and first["body"] == old
        assert "lost the prior recurrence" in lost
        current_id, updated = head(2, new)
        assert updated == changed["version"] != version
        (withdrawn,) = run("撤回这条训练记录", ("revise", dict(
            id=current_id, expected_version=updated, action="withdraw", reason="撤回训练")))
        assert withdrawn["state"] == ("archived" if mode == "private" else "withdrawn"), withdrawn
        print("Read required, wrong version rejected, loss rejected, retry advanced once, withdrawn")


if __name__ == "__main__":
    if os.getenv("MARS_TEST_LOOPBACK") != "1":
        raise SystemExit("Requires an isolated loopback test environment")
    exercise(sys.argv[1], "--baseline" in sys.argv)
