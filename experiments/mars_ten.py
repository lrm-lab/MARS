"""Run ten isolated MARS handoffs. Only report/ is intended for sharing."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
import signal
import sys
import uuid
from pathlib import Path

from ten_cases import generate
from ten_local import ROOT, Local


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, path)


def load(path):
    return json.loads(path.read_text())


def once(path, call):
    if path.exists():
        return load(path)
    # Never repeat an ambiguous model turn, even after an abrupt exit.
    path.with_suffix(".pending").touch(exist_ok=False)
    result = call()
    save(path, result)
    path.with_suffix(".pending").unlink()
    return result


def execute(client, case, run):
    from ten_score import score

    tag = format(case["n"], "02d")
    folder = run / tag
    folder.mkdir(exist_ok=True)
    report = run / "report"
    out = report / (tag + ".json")
    if out.exists():
        if client.staging and not (folder / "closed.json").exists():
            raise RuntimeError("closure evidence missing")
        return load(out)
    if client.staging and (folder / "closed.json").exists():
        raise RuntimeError("previously closed incomplete batch")
    turns = {}
    pages = {}
    ids = set()
    if client.staging:
        client.before_start()
    try:
        space = once(folder / "start.json", lambda: client.begin(case))
        for i, prompt in enumerate(case["writes"] + [case["question"]]):
            step = "B" if i == len(case["writes"]) else "A" + str(i + 1)
            result = once(
                folder / (step + ".json"),
                lambda step=step, prompt=prompt: client.turn(case, space, step, prompt),
            )
            turns[step] = result
            for e in result["events"]:
                v = e["value"]
                if (
                    isinstance(v, dict)
                    and e["name"] in ("ledger_remember", "ledger_revise")
                    and v.get("id")
                ):
                    ids.add(v["id"])
            if step == "B" or (case["n"] in (6, 8, 9) and i == 0):
                path = folder / (step + "-page.json")
                if not path.exists():
                    save(path, client.snapshot(case, space, ids, report / (tag + step)))
                pages[step] = load(path)
        record = score(case, space, turns, pages, client.staging)
        if client.staging:
            record["audit"] = client.check_audit(case, space, turns)
        record["question"] = case["question"]
        record["inputs"] = case["writes"]
        save(out, record)
        print(tag, record["status"], flush=True)
        return record
    finally:
        if client.staging:
            client.close(case, folder)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def write_index(report, summary):
    import html

    text = [
        '<!doctype html><html lang="zh"><meta charset="utf-8"><title>MARS 十题</title><style>body{max-width:960px;margin:auto;font:16px/1.6 system-ui;overflow-wrap:anywhere}pre{white-space:pre-wrap}img{max-width:45%}</style><h1>MARS 十题 · '
        + summary["mode"]
        + "</h1>"
    ]
    text.append(
        "<p>自动规则核对，需人工复核语义。首段文字可能是进度。回环服务停止后请查原图。</p>"
    )
    text.append(
        "<pre>"
        + html.escape(json.dumps(summary, ensure_ascii=False, indent=2))
        + "</pre>"
    )
    if "review_url" in summary:
        text.append('<a href="' + html.escape(summary["review_url"]) + '">登录查看十题结果</a>')
    for p in sorted(report.glob("[0-9][0-9].json")):
        r = load(p)
        text.append(
            f'<h2><a href="{p.name}">{p.stem}</a> ' + html.escape(r["status"]) + "</h2>"
        )
        text.append(html.escape(", ".join(r["issues"])))
        text.append("<pre>" + html.escape(r["answers"]["B"][0][1]) + "</pre>")
        text.append(
            "<details><summary>末答</summary><pre>"
            + html.escape(r["answers"]["B"][-1][1])
            + "</pre></details>"
        )
        close = report / (p.stem + "-close.json")
        if close.exists():
            evidence = load(close)
            text.append(f'<a href="{close.name}">关窗证据</a>')
            if "retained_url" in evidence:
                text.append(
                    '<a href="'
                    + html.escape(evidence["retained_url"])
                    + '">登录复查</a>'
                )
        for page in r["pages"]["B"]:
            if page.get("url"):
                text.append('<a href="' + html.escape(page["url"]) + '">运行时详情</a>')
            text.append(
                "<p>" + html.escape(page["id"]) + " v" + str(page["version"]) + "</p>"
            )
            for img in page.get("images", []):
                text.append(f'<a href="{img}"><img loading="lazy" src="{img}"></a>')
    (report / "index.html").write_text("".join(text) + "</html>")


def rescore(run, plan, dest):
    """Local-only offline recheck. Never changes original results or dispatches a model."""
    import shutil

    from ten_score import score

    dest.mkdir(parents=True, exist_ok=False)
    summary = {"mode": "offline recheck", "sha": digest(plan), "cases": []}
    for case in plan:
        tag = format(case["n"], "02d")
        folder = run / tag
        if not (folder / "B-page.json").exists():
            summary["cases"].append("not_run")
            continue
        turns = {p.stem: load(p) for p in sorted(folder.glob("A[0-9].json"))}
        turns["B"] = load(folder / "B.json")
        pages = {p.name.split("-")[0]: load(p) for p in folder.glob("*-page.json")}
        for rows in pages.values():
            for row in rows:
                for name in row["images"]:
                    if Path(name).name != name or not name.endswith(".png"):
                        raise ValueError("image")
                    shutil.copyfile(run / "report" / name, dest / name)
        result = score(case, load(folder / "start.json"), turns, pages, False)
        result.update(question=case["question"], inputs=case["writes"])
        save(dest / (tag + ".json"), result)
        summary["cases"].append(result["status"])
    rc = 2 if "not_run" in summary["cases"] else int("fail" in summary["cases"])
    summary["status"] = ["pass", "fail", "incomplete"][rc]
    save(dest / "summary.json", summary)
    write_index(dest, summary)
    print(summary)
    return rc


def staging_plan():
    plan = generate()
    group = uuid.uuid4()
    for case in plan:
        case["round"] = str(group)
        case["batch"] = str(uuid.uuid5(group, f"mars-ten/{case['n']}"))
    return plan


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("mode", choices=["local", "staging"])
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--close-only", action="store_true")
    ap.add_argument("--rescore", type=Path)
    args = ap.parse_args()
    if args.rescore and (not args.resume or args.mode != "local"):
        ap.error("rescore requires local --resume")
    os.umask(0o077)
    run = args.run.resolve()
    if args.mode == "local" and (args.config or args.close_only):
        ap.error("staging option")
    if args.close_only and not args.resume:
        ap.error("use --resume")
    if args.run.is_symlink():
        ap.error("use a dedicated directory")
    if not args.resume and run.exists() and any(run.iterdir()):
        ap.error("need empty directory")
    if args.resume and not (run / "plan.json").is_file():
        ap.error("missing plan")
    run.mkdir(parents=True, exist_ok=True)
    if run.stat().st_mode & 0o077:
        if args.resume:
            ap.error("resume directory must be private")
        run.chmod(0o700)
    lock = (run / ".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    report = run / "report"
    report.mkdir(exist_ok=True)
    if not args.resume and (run / "plan.json").exists():
        ap.error("run already started")
    if not args.resume:
        plan = staging_plan() if args.mode == "staging" else generate()
        save(run / "plan.json", plan)
        save(run / "identity.json", {"mode": args.mode, "sha": digest(plan)})
    plan = load(run / "plan.json")
    if load(run / "identity.json") != {"mode": args.mode, "sha": digest(plan)}:
        ap.error("plan or mode changed")
    if args.rescore:
        try:
            return rescore(run, plan, args.rescore)
        finally:
            lock.close()
    binding = {
        "mode": args.mode,
        "connector": hashlib.sha256(
            (ROOT / "connectors/pi.ts").read_bytes()
        ).hexdigest()
        if args.mode == "local"
        else None,
        "config": digest(load(args.config))
        if args.config and args.config.exists()
        else None,
    }
    linked = run / "binding.json"
    if linked.exists() and load(linked) != binding:
        ap.error("different config or connector")
    summary = {
        "mode": args.mode,
        "sha": digest(plan),
        "status": "not_run",
        "cases": ["not_run"] * 10,
    }
    client = None
    rc = 2
    try:
        if args.mode == "staging":
            from ten_stage import Stage

            client = Stage(run, args.config)
        else:
            client = Local(run)
        if args.mode == "staging":
            client.recover(plan)
        if not args.close_only:
            summary["preflight"] = client.preflight()
            if client.staging and "round" in plan[0]:
                summary["review_url"] = client.origin + "/coforge/qa/results?round=" + plan[0]["round"]
            summary["binding"] = binding
            save(linked, binding)
        if args.close_only:
            rc = 0
            summary["status"] = "closed"
            return 0
        summary["status"] = "incomplete"
        if client.staging:
            for j, c in enumerate(plan):
                try:
                    summary["cases"][j] = execute(client, c, run)["status"]
                except Exception as exc:  # noqa: BLE001 - report only the type, never provider data
                    summary.setdefault("errors", {})[j + 1] = type(exc).__name__
                    if (
                        type(exc).__name__ == "CleanupError"
                        or not (run / format(c["n"], "02d") / "closed.json").exists()
                    ):
                        break
                save(report / "summary.json", summary)
        else:
            with concurrent.futures.ThreadPoolExecutor(3) as pool:
                futures = [pool.submit(execute, client, c, run) for c in plan]
                for j, f in enumerate(futures):
                    try:
                        summary["cases"][j] = f.result()["status"]
                    except Exception as exc:  # noqa: BLE001 - report only the type, never provider data
                        summary.setdefault("errors", {})[j + 1] = type(exc).__name__

                    save(report / "summary.json", summary)
        rc = (
            2
            if "errors" in summary
            else int(any(c != "pass" for c in summary["cases"]))
        )
        summary["status"] = ["pass", "fail", "incomplete"][rc]
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - sanitize diagnostic
        summary["error"] = type(exc).__name__
    finally:
        if client:
            client.stop()
        if not args.close_only:
            totals = {
                "ended": 0,
                "failed": 0,
                "nonempty": 0,
                "empty": 0,
                "pre_text_direct": 0,
            }
            for p in report.glob("[0-9][0-9].json"):
                record = load(p)
                totals["ended"] += len(record["calls"])
                totals["failed"] += record["failed_calls"]
                totals["nonempty"] += record["search_nonempty"]
                totals["empty"] += sum(c.get("hits") == 0 for c in record["calls"])
                totals["pre_text_direct"] += int(record["read_before_first_text"])
            summary["calls"] = totals
        if (
            summary.get("error") == "CleanupError"
            or "CleanupError" in summary.get("errors", {}).values()
        ):
            rc = 3
            summary["status"] = "cleanup_unverified"
        if not args.close_only and not (report / "first-summary.json").exists():
            save(report / "first-summary.json", summary)
        save(report / ("recovery.json" if args.close_only else "summary.json"), summary)
        if not args.close_only:
            write_index(report, summary)
        print(summary, flush=True)
        lock.close()
    return rc


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(130))
    sys.exit(main())
