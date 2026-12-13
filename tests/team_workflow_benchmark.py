"""Synthetic required-handoff and isolation questions over the scoped HTTP API."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid5
import json

from scoped_smoke import exchange, scoped_server, url
from ledger.scoped import SpaceCatalog


def uid(name):
    return str(uuid5(NAMESPACE_URL, "mars-team-workflow/" + name))


def query(endpoint, scope, token, terms):
    return exchange(endpoint, url(scope, "?" + urlencode({"q": terms, "limit": 5})), token)


def upload(endpoint, scope, sync, record, version, title="", body="", state="active"):
    path = f"/v1/spaces/{scope}/mirrors/{uid(record)}"
    data = {"version": version, "state": state}
    if state == "active":
        data.update(title=title, body=body, source_url=f"https://example.test/decisions/{record}/{version}")
    status, result = exchange(endpoint, path, sync, data, "PUT")
    if status != 200:
        raise AssertionError((record, status, result))
    return result


def run():
    counts = Counter()
    details = []
    latency = []
    revocation_ms = []
    cases = [
        ("Orion", "20", "Marin", "slow replica", "Tuesday"),
        ("Vega", "40", "Ari", "expired lease", "Thursday"),
        ("Lyra", "90", "Sam", "stale cache", "Friday"),
    ]
    with TemporaryDirectory() as directory:
        catalog = SpaceCatalog(Path(directory))
        with scoped_server(catalog) as endpoint:
            for project, minutes, reviewer, cause, day in cases:
                team = catalog.create_space("release", "team", project)["space"]
                baseline = catalog.create_space("release", "agent", project + "-reviewer")["space"]
                reader = catalog.issue(team, project + "-reviewer", "read")
                sync = catalog.issue(team, "approved-memory-mirror", "sync")["token"]
                own = catalog.issue(baseline, project + "-reviewer", "write")["token"]
                private_path = url(baseline)
                status, private = exchange(endpoint, private_path, own, {
                    "request_id": uid(project + "-draft"),
                    "title": f"{project} personal draft",
                    "body": "unreviewed ambition: bypass after 5 minutes",
                })
                assert status == 200
                cache_key = project + "-rollback"
                owner_key = project + "-owner"
                report_key = project + "-review"
                upload(endpoint, team, sync, cache_key, 1, f"{project} rollback", "Rollback timeout: 10 minutes.")
                decision = upload(endpoint, team, sync, cache_key, 2, f"{project} rollback",
                                  f"Rollback timeout: {minutes} minutes. Previous decision superseded.")
                owner = upload(endpoint, team, sync, owner_key, 1, f"{project} handoff",
                               f"Escalation owner: {reviewer}. Review due {day}.")
                report = upload(endpoint, team, sync, report_key, 1, f"{project} handoff",
                                f"Sign-off condition: verify the {cause}.")
                questions = [
                    ("current_version", f"What is the current rollback timeout for {project}?",
                     project + " rollback", {decision["entry_id"]}, [minutes + " minutes"]),
                    ("assigned_agent", f"Who owns the {project} escalation?",
                     project + " handoff", {owner["entry_id"]}, [reviewer]),
                    ("temporal_handoff", f"On what day is the {project} review due?",
                     project + " handoff", {owner["entry_id"]}, [day]),
                    ("multi_hop", f"Who signs off {project}, and which condition must they check?",
                     project + " handoff", {owner["entry_id"], report["entry_id"]}, [reviewer, cause]),
                ]
                for category, question, terms, ids, phrases in questions:
                    start = perf_counter_ns()
                    status, result = query(endpoint, team, reader["token"], terms)
                    latency.append((perf_counter_ns() - start) / 1_000_000)
                    assert status == 200
                    hits = {item["id"]: item for item in result["items"]}
                    solo_status, solo = query(endpoint, baseline, own, terms)
                    assert solo_status == 200
                    natural_status, natural = query(endpoint, team, reader["token"], question)
                    assert natural_status == 200
                    natural_ok = ids.issubset({item["id"] for item in natural["items"]})
                    solo_ok = ids.issubset({item["id"] for item in solo["items"]})
                    found = ids.issubset(hits)
                    evidence = []
                    for record in ids.intersection(hits):
                        status, item = exchange(endpoint, url(team, "/" + record), reader["token"])
                        assert status == 200 and item["provenance"] == hits[record]["provenance"]
                        evidence.append(item)
                    content = " ".join(item["body"] for item in evidence)
                    passed = found and all(phrase in content for phrase in phrases)
                    details.append({"type": category, "question": question, "query": terms,
                                    "with_team": passed, "without_team": solo_ok,
                                    "natural_query_all": natural_ok, "evidence_count": len(evidence)})
                    counts["positive"] += 1
                    counts["with_team"] += passed
                    counts["without_team"] += solo_ok
                    counts["natural_query_all"] += natural_ok

                controls = [
                    ("unapproved draft hidden", query(endpoint, team, reader["token"], "unreviewed ambition")[1]["items"] == []),
                    ("matching private record unreadable", exchange(endpoint, url(team, "/" + private["id"]), reader["token"])[0] == 404),
                    ("ungranted reader blocked", query(endpoint, team, own, project)[0] == 403),
                ]
                upload(endpoint, team, sync, report_key, 2, state="archived")
                upload(endpoint, team, sync, report_key, 1, f"{project} stale", cause)
                controls.append(("archive survives stale event", exchange(
                    endpoint, url(team, "/" + report["entry_id"]), reader["token"])[0] == 404))
                start = perf_counter_ns()
                assert catalog.revoke(reader["credential"])["revoked"]
                controls.append(("revoked reader blocked on next request",
                                 query(endpoint, team, reader["token"], project)[0] == 401))
                revocation_ms.append((perf_counter_ns() - start) / 1_000_000)
                counts["negative"] += len(controls)
                counts["negative_pass"] += sum(passed for _, passed in controls)
                details.extend({"type": "visibility", "question": project + " " + control,
                                "pass": passed} for control, passed in controls)
    ordered = sorted(latency)
    return {
        "method": "Synthetic evidence retrieval on real HTTP; lexical and unedited question queries; no generation",
        "sources": ["https://github.com/snap-research/LoCoMo", "https://comembench.world/",
                    "https://huggingface.co/datasets/Ray368/GateMem"],
        "scope": "3 projects, 12 required-handoff questions, 15 visibility controls",
        "counts": dict(counts),
        "p95_local_search_ms": round(ordered[(len(ordered) * 95 + 99) // 100 - 1], 3),
        "local_revoke_and_check_ms": [round(duration, 3) for duration in revocation_ms],
        "details": details,
    }


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    c = result["counts"]
    raise SystemExit(not (c["with_team"] == c["positive"] and c["negative_pass"] == c["negative"]))
