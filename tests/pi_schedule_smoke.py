"""Real Pi calling isolated privateAction and personal device paths with a scripted model."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from connectors_smoke import ROOT, cli
from personal_devices_smoke import PersonalDevices
from private_clients import clients, run_fixture, save
from ledger.private_startup import selected
from ledger.private_recall import samples


def exercise(owner, provider, private):
    cfg, profile, env, pi, _ = clients(owner, provider)
    env["LEDGER_CAPTURE"] = "0"
    provider.scripted_pi = True
    if private:
        cfg["runtime"] = dict(tools=True, revisions=True)
        save(profile, cfg)
        prefix, space = "ledger_", {}

        def rows():
            with selected(profile, "pi", "fixture", str(owner.root)) as (_, records, conversations):
                assert not conversations
                return list(samples(records, cfg["space"], None).values())

        def revoke():
            cfg["runtime"]["tools"] = False
            save(profile, cfg)
    else:
        device = PersonalDevices()
        owner.addCleanup(device.doCleanups)
        device.setUp()
        device.catalog.personal_writes = True
        grant, _, path = device.device("training", write=True)
        issued = device.alice(device.clients, grant)
        env.pop("MARS_PRIVATE_STARTUP")
        env["MARS_PROFILE"] = str(path)
        pi[pi.index(str(ROOT / "connectors/pi.ts"))] = str(ROOT / "connectors/pi-scoped.ts")
        prefix, space = "mars_", {"space": "personal"}

        def rows():
            return [device.alice(device.path + "/" + r["id"]) for r in device.alice(device.path + "?q=")["items"]]

        def revoke():
            device.owner.revoke(device.space, issued["credential"])

    def turn(prompt, *steps):
        provider.requests.clear()
        provider.revision_steps = [(prefix+name, {**fields, **space}) for name, fields in steps]
        cli([*pi, prompt], env, owner.root)
        results = [m["content"] for m in provider.requests[-1]["messages"] if m["role"] == "tool"]
        assert len(results) == len(steps)
        return [json.dumps(r, ensure_ascii=False) for r in results]

    def create(body):
        return "remember", dict(title="Training", body=body)

    prompt = "请记住每天 09:00 至 10:00 训练"
    original = "每天 09:00 至 10:00 训练"
    assert "Missing recurrence" in turn(prompt, create("09:00 至 10:00 训练"))[0]
    assert rows() == []
    turn(prompt, create(original))
    first, = rows()
    assert first["body"] == original
    version = first["revision" if private else "version"]
    read = ("read", dict(id=first["id"]))

    def edit(body):
        fields = dict(id=first["id"], expected_version=version, action="correct", reason="Requested",
                      title="Training", body=body)
        if not private:
            fields["expected_body_length"] = len(original)
        return "revise", fields

    prompt = "替换原记录，不另建，训练改为每天 14:00 至 15:00"
    missing, corrected = "14:00 至 15:00 训练", "每天 14:00 至 15:00 训练"
    assert "Missing recurrence" in turn(prompt, read, edit(missing))[-1]
    assert rows() == [first]
    assert "recurrence" in turn("训练只改到 14:00 至 15:00", read, edit(missing))[-1]
    assert rows() == [first]
    reply = turn("训练只改到 14:00 至 15:00", read, edit("每周五 14:00 至 15:00 训练"), edit(corrected))
    assert "Unsupported recurrence" in reply[1]
    second, = rows()
    assert second["body"] == corrected
    if private:
        assert first["key"] == second["key"] and second["revision"] != version
    else:
        assert first["id"] == second["id"] and second["version"] == 2
    for index, (prompt, wrong, right) in enumerate((
        ("训练取消每天重复，仅这一次 14:00", "每天 14:00", "仅这一次 14:00，已取消每天重复"),
        ("训练只改时间到 15:00", "每天 15:00", "仅这一次 15:00"),
        ("训练改为每周五 16:00", "每天 16:00", "每周五 16:00"),
        ("训练取消每周提醒，改为每天 17:00", "每天 17:00，另每周五训练", "每天 17:00，原每周提醒已取消"),
        ("训练只改时间到 18:00", "每天 18:00，每周五训练", "每天 18:00"),
    ), 3):
        first = second
        original = first["body"]
        version = first["revision" if private else "version"]
        read = ("read", dict(id=first["id"]))
        assert "Unsupported recurrence" in turn(prompt, read, edit(wrong))[-1]
        assert rows() == [first]
        turn(prompt, read, edit(right))
        second, = rows()
        assert second["body"] == right
        if private:
            assert first["key"] == second["key"] and second["revision"] != version
        else:
            assert first["id"] == second["id"] and second["version"] == index
    current = ("read", dict(id=second["id"]))
    withdraw = ("revise", dict(id=second["id"], expected_version=second["revision" if private else "version"],
                                action="withdraw", reason="Cancel"))
    turn("请撤回这条记录", current, withdraw)
    assert rows() == []
    revoke()
    turn("请记住周五训练", create("周五训练"))
    assert rows() == []
    print(prefix, "missing create and correction rejected, inherited frequency, cancelled notes and next-turn reads, retry, withdrawal, revocation OK")


if __name__ == "__main__":
    for private in (True, False):
        run_fixture(exercise, private)
