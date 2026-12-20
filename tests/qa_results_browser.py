"""Loopback only. Two interleaved rounds, real HostedHandler and synthetic OIDC."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from staging_qa_smoke import StagingQA, qa, uid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from mars_ten import staging_plan  # noqa: E402


def exercise(c):
    member = uid()
    c.spec["viewers"] = [member]
    c.main.qa = qa.Service(c.db, c.spec)
    first, second = staging_plan(), staging_plan()
    assert len({x["batch"] for x in first + second}) == 20
    # 10 batches in round one. Round two stops after two batches.
    for item in first[:2] + second[:1] + first[2:8] + second[1:2] + first[8:]:
        n = item["n"]
        c.batch = item["batch"]
        start = c.call("start")
        assert c.call("start") == start
        if item in second:
            c.save(body="Other round")
            if n == 1:
                c.call("close")
            continue
        if n == 6:
            original = c.save(body="Superseded text")
            fix = c.save(action="correct", expected_version=1, reason="Update",
                         title="交接安排", body="周四下午三点在南门交接。")
            assert fix["revision"] == 2 and fix["entry"] == original["entry"]
            c.save(key="old", body="Withdrawn text")
            c.call("publish", action="withdraw", expected_version=1, key="old", reason="Cancelled")
        else:
            c.save(title="合成记录", body="Rejected text" if n in (2, 4, 10) else "合成事实")
        if n == 4:
            with patch.object(qa, "time", return_value=start["expires_at"]):
                assert c.call("status")["state"] == "expired"
        elif n != 10:
            flags = {"discard": True} if n == 2 else {}
            end = c.call("close", **flags)
            assert end == c.call("close", **flags) and end["grants"] == 0
    c.main.qa = qa.Service(c.db, c.spec)  # interrupted batches fail and lose access
    for item in first + second[:2]:
        c.batch = item["batch"]
        assert c.call("status")["grants"] == 0
    print("12 batches, 2 rounds, retries stable, zero remaining grants")

    def check(label, subject, expected):
        receipt = dict(origin=c.url, cookie=c.sign_in(subject), label=label, expected=expected,
                       rounds=[x[0]["round"] for x in (first, second)],
                       batches=[x["batch"] for x in first], entry=fix["entry"])
        subprocess.run(["node", str(Path(__file__).with_suffix(".cjs"))], check=True,
                       input=json.dumps(receipt), text=True, timeout=60)

    check("viewer", member, 200)
    check("reviewer", c.spec["reviewer"], 200)
    check("outsider", uid(), 403)
    with patch.object(qa, "time", return_value=c.spec["retain_until"]):
        check("expired", member, 403)


if __name__ == "__main__":
    if os.environ.get("MARS_TEST_LOOPBACK") != "1":
        raise SystemExit(2)
    case = StagingQA()
    try:
        case.setUp()
        exercise(case)
    finally:
        case.doCleanups()
