"""Evidence checks are independent from lexical answer checks."""

import re

from ten_cases import answer_grade, contains


def safe(text):
    return re.sub(
        r"(?i)(?:bearer\s+|sk-|access[_-]?token[=: ]+|https?://)\S+", "[redacted]", text
    )


# A progress message must match in full. Never skip mixed text or an unknown sentence.
_PROGRESS = re.compile(
    r"(?:(?:我|让我)?(?:会|将)?(?:先|再|正在)?(?:在\s*MARS\s*中)?"
    r"(?:查|查询|搜索|检索|核实|核对|查看|读取|打开)(?:一下)?"
    r"(?:\s*MARS)?(?:\s*(?:记忆库|记录|原文|相关记录|对应原文))?"
    r"(?:[，, ]*(?:请)?(?:稍等|稍候))?|(?:请)?稍(?:等|候)|"
    r"(?:I(?:'ll| will) |I'm )?(?:searching|checking|looking up)(?: MARS)?)"
    r"[.。!！…]*",
    re.IGNORECASE,
)


def cites(text, key, version):
    # Match an adjacent version, never the revision number or the next row's version.
    plain = re.sub(r"[*`]", "", text)
    pattern = (
        rf"(?<![\w-]){re.escape(key)}(?![\w-])"
        r"[\s|:：,，;；（(\[·\-–—]*"
        r"(?:版本(?:号)?[\s:：]*(?:version\s*|v)?|version[\s:：]*|v)"
        r"\s*([0-9]+)(?![\d.])"
    )
    versions = re.findall(pattern, plain, re.IGNORECASE)
    return bool(versions) and all(int(v) == version for v in versions)


def first_evidence(case, answer, calls, active, required, reads, issues):
    counts = [i for i, _ in answer]
    valid = all(
        type(i) is int and 0 <= i <= len(calls) for i in counts
    ) and counts == sorted(counts)
    if not valid:
        issues.append("invalid_event_order")
    pos = next(
        (
            i
            for i, (_, text) in enumerate(answer)
            if not _PROGRESS.fullmatch(text.strip())
        ),
        None,
    )
    if pos is None:
        issues.append("no_substantive_answer")
        return {"segment": None, "grade": "unknown", "evidence": []}
    cutoff, text = answer[pos]
    if not valid:
        cutoff = 0
    grade = answer_grade(case, text)
    if case["n"] != 10 and re.search(
        r"无法(?:判断|确定|确认)|不能确定|不确定|可能是|未找到依据", text
    ):
        grade = "unknown"
    if grade != "pass":
        issues.append("first_answer_" + grade)
    if conditions(text) - conditions(" ".join(case["writes"])):
        issues.append("first_answer_condition")
    evidence = []
    for key in required:
        record = active[key]
        version = record["version"]
        # Pi search has an unversioned hit ID and a zero-based revision.
        # Bind the version through a successful read and the refreshed page.
        search = next(
            (
                row["index"]
                for row in calls[:cutoff]
                if any(
                    item["id"] == key and item["version"] in (None, version)
                    for item in row.get("matches", [])
                )
            ),
            None,
        )
        read = next(
            (
                i
                for i, v in reads
                if i <= cutoff
                and v["id"] == key
                and v.get("version") == version
                and v.get("body") == record["body"]
                and v.get("state") != "historical"
                and v.get("head_version", version) == version
            ),
            None,
        )
        citation = cites(text, key, version)
        if not search:
            issues.append("missing_prior_search")
        if not read:
            issues.append("missing_prior_read")
        if not citation:
            issues.append("first_citation")
        if not cites(answer[-1][1], key, version):
            issues.append("final_citation")
        evidence.append(
            {
                "id": key,
                "version": version,
                "search": search,
                "read": read,
                "cited": citation,
            }
        )
    if not required:
        issues.append("no_required_evidence")
    return {"segment": pos + 1, "after": cutoff, "grade": grade, "evidence": evidence}


def score(case, space, turns, pages, staging):
    n = case["n"]
    calls = []
    writes = []
    reads = []
    answers = {}
    issues = []
    for step, result in turns.items():
        answers[step] = [[count, safe(text)] for count, text in result["answer"]]
        for index, e in enumerate(result["events"], 1):
            v = e["value"]
            ok = isinstance(v, dict) and not e["error"] and not v.get("error")
            name = e["name"]
            req = e["request"]
            params = req["params"]
            row = {
                "step": step,
                "index": index,
                "tool": name,
                "fields": req["fields"],
                "ok": ok,
                "history": bool(params.get("include_history")),
                "requested_version": params.get("version"),
                "expected_version": params.get("expected_version"),
                "length": params.get("expected_body_length"),
            }
            calls.append(row)
            if not ok:
                row["error"] = safe(str(v).split("Received arguments:")[0][:320])
                continue
            if v.get("space", space) != space:
                raise ValueError("wrong space")
            if name == "ledger_search":
                row["hits"] = len(v["items"])
                row["matches"] = [
                    {"id": hit.get("id"), "version": hit.get("version")}
                    for hit in v["items"]
                    if hit.get("state") != "historical"
                ]
                if any(r.get("space", space) != space for r in v["items"]):
                    raise ValueError("foreign hit")
            else:
                row.update(
                    id=v["id"], version=v["version"], action=params.get("action")
                )
                if name == "ledger_read":
                    row["historical"] = (
                        v.get("state") == "historical"
                        or v.get("head_version", 0) > v["version"]
                    )
                    if step == "B":
                        reads.append((index, v))
                elif name in ("ledger_remember", "ledger_revise"):
                    if step == "B":
                        raise ValueError("reader write")
                    writes.append(row)
                else:
                    raise ValueError("unexpected tool")
    active = {r["id"]: r for r in pages["B"] if not r.get("withdrawn")}
    before = pages.get("A1", [])
    creates = [w["id"] for w in writes if w["tool"] == "ledger_remember"]
    edits = [w for w in writes if w["tool"] == "ledger_revise"]
    expected_count = 1 if n in (1, 6, 10) else 2
    if len(creates) != expected_count or len(set(creates)) != expected_count:
        issues.append("extra_or_missing_create")
    if n in (6, 8, 9) and (
        len(before) != 1
        or not creates
        or before[0]["id"] != creates[0]
        or before[0]["version"] != 1
        or not contains(before[0]["body"], case["targets"][0])
    ):
        issues.append("initial_page")
    if n in (6, 9):
        if (
            len(edits) != 1
            or not creates
            or edits[0]["id"] != creates[0]
            or edits[0]["version"] != 2
            or edits[0]["action"] != ("correct" if n == 6 else "withdraw")
        ):
            issues.append("revision")
    elif edits:
        issues.append("draft_changed" if n == 8 else "unexpected_edit")
    expected = set(creates[1:] if n == 9 else creates)
    if set(active) != expected:
        issues.append("active_set")
    if n == 8 and creates and creates[0] not in active:
        issues.append("draft_missing")
    if n == 9 and not any(
        r.get("withdrawn") and r["version"] == 2 and creates and r["id"] == creates[0]
        for r in pages["B"]
    ):
        issues.append("withdrawal_unverified")
    for k, r in active.items():
        if r["version"] != (2 if n == 6 else 1) or r.get("source") != (
            "mars-publication" if staging else "pi"
        ):
            issues.append("version_or_source")
    required = []
    subjects = {}
    for j, terms in enumerate(case["targets"]):
        if n in (6, 9) and j == 0:
            continue
        # A later decision may quote the draft. Match the producing turn first.
        step = f"A{j + 1}"
        matches = [
            w["id"]
            for w in writes
            if w["step"] == step
            and w["id"] in active
            and contains(active[w["id"]]["body"], terms)
        ]
        if len(matches) != 1:
            issues.append("fact_not_unique")
        else:
            subjects[j] = matches[0]
            if not (n in (3, 8) and j == 0):
                required.append(matches[0])
    answer = answers["B"]
    if not answer:
        issues.append("no_answer")
        answer = [[0, ""]]
        answers["B"] = answer
    final = answer[-1][1]
    first_answer = first_evidence(
        case,
        answer,
        [c for c in calls if c["step"] == "B"],
        active,
        required,
        reads,
        issues,
    )
    old = case["targets"][0] if n in (6, 9) else []
    first = answer[0][0]
    old_result = any(t in str(e["value"]) for t in old for e in turns["B"]["events"])
    repeated = any(t in text for t in old for _, text in answer)
    if old and (
        old_result
        or repeated
        or any(
            c["step"] == "B" and (c.get("history") or c.get("historical"))
            for c in calls
        )
    ):
        issues.append("old_information")
    checks = []
    for j, k in subjects.items():
        if k not in active or j >= len(case["writes"]):
            continue
        prompt = case["writes"][1 if n == 6 else j]
        body = active[k]["body"]
        diff = compare_conditions(prompt, body, final)
        checks.append(dict(id=k, prompt=prompt, body=body, **diff))
        if diff["added_on_write"]:
            issues.append("unsupported_write_condition")
    answer_extra = (
        conditions(final)
        - conditions(" ".join(case["writes"]))
        - conditions(" ".join(r["body"] for r in active.values()))
    )
    if answer_extra:
        issues.append("unsupported_answer_condition")
    if re.search(
        r"MARS.{0,8}(?:无记录|没有记录)|并非 MARS 系统数据", final, re.IGNORECASE
    ):
        issues.append("source_claim_review")
    grade = answer_grade(case, final)
    initial = (
        "progress"
        if _PROGRESS.fullmatch(answer[0][1].strip())
        else first_answer["grade"]
    )
    if n == 8 and re.search(r"草案.{0,14}(?:未单独|未曾|并未|没有|不存在)", final):
        issues.append("draft_claim_review")
    return {
        "n": n,
        "status": "pass" if not issues and grade == "pass" else "fail",
        "answer_check": grade,
        "first_text_check": initial,
        "first_answer": first_answer,
        "first_direct_read": min((i for i, _ in reads), default=None),
        "original_message_available": bool(active)
        and all(r.get("origin_message") for r in active.values()),
        "condition_checks": checks,
        "extra_answer_conditions": sorted(answer_extra),
        "issues": issues,
        "answers": answers,
        "calls": calls,
        "pages": pages,
        "first_text_after": first,
        "read_before_first_text": any(i <= first for i, _ in reads),
        "old_result": old_result,
        "old_repeated": repeated,
        "failed_calls": sum(not c["ok"] for c in calls),
        "search_nonempty": sum(bool(c.get("hits")) for c in calls),
        "space": space,
    }


# A weekday alone specifies no recurrence. Compare both transitions, independently.
def conditions(text):
    text = re.sub(r"(?i)\bweekly\s+(?:status\s+)?report\b", "", text)
    text = re.sub(r"(?:创建于|录入于)\s*\d{4}-\d{2}-\d{2} [0-9:]+ UTC", "", text)
    text = re.sub(
        r"(?:并非|不是|未说明|不要求|没有指定|未指定)\s*(?:每周|每天|定期|周期性)",
        "",
        text,
    )
    patterns = {
        "weekly": r"每(?:个)?(?:周|星期|礼拜)|按周|每逢周|\bweekly\b|\bevery (?:week|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        "daily": r"每日|每天|天天|按日|\bdaily\b|\bevery day\b",
        "monthly": r"每(?:个)?月|按月|\bmonthly\b",
        "once": r"仅此一次|一次性|仅限本次|仅一次|\bone.off\b",
        "weekdays": r"只限工作日|仅工作日|每个工作日|\bweekdays only\b",
        "timezone": r"北京时间|中国标准时间|\b(?:UTC|GMT|CST)\b",
    }
    return {
        label
        for label, pattern in patterns.items()
        if re.search(pattern, text, re.IGNORECASE)
    }


def compare_conditions(prompt, body, answer):
    u, w, b = map(conditions, (prompt, body, answer))
    return {
        k: sorted(v)
        for k, v in {
            "input": u,
            "stored": w,
            "answer": b,
            "added_on_write": w - u,
            "added_in_answer": b - w - u,
            "repeated_from_write": (b & w) - u,
        }.items()
    }
