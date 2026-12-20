"""Evidence checks are independent from lexical answer checks."""

import re

from ten_cases import answer_grade, contains, obsolete_terms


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


# Closed vocabulary for lookup intentions and intermediate retrieval updates.
# Free-form complements could hide an early (even incorrect) answer.
_LOOKUP = re.compile(
    r"(?:(?:我|让我)?(?:来|会|将)?(?:先|再|正在)?(?:在\s*MARS\s*中)?"
    r"(?:查|查找|查询|搜索|检索|核实|核对|查看|读取|打开)(?:一下)?\s*"
    r"(?:MARS\s*中?的?)?(?:与|和|关于)?\s*(?:样本|订单|取件单|交接单|记录|活动)?\s*"
    r"(?P<subject>[A-Z][A-Z0-9-]{2,})?\s*(?:的)?"
    r"(?:信息|存放位置|位置|相关的?记录|现有记录|原文|(?:周报|报告|项目)?(?:语言|提交)?(?:要求|规定))?"
    r"(?:，以(?:找到|了解|核对)相关的?(?:计划|项目)?背景)?"
    r"|(?:I(?:'ll| will)|Let me) (?:search|check|look up)(?: MARS)?"
    r"(?: for)?(?: the)?(?: (?P<ref>[A-Z][A-Z0-9-]{2,}))?"
    r"(?: (?:parcel|package|order|delivery|project|event))?(?: (?:pickup|delivery))?"
    r"(?: records?| details| information)?"
    r"|(?:下面|接下来|现在|然后)(?:我会|我将)?(?:查看|核对|读取|打开)"
    r"(?:这条|这些|相关的?)?记录(?:对应)?的?原文"
    r"|(?:已经|已)?(?:找到|查到|检索到)[一二两三四五六七八九十\d]+条(?:相关)?记录"
    r"[。，,]\s*(?:现在|正在|接下来)?打开(?:原文(?:进行)?核实|核实原文)"
    r"|第[一二两三四五六七八九十\d]+条记录只(?:给出|提供)了(?:储物柜|编号|位置|线索)"
    r"[，,]接下来(?:我)?(?:要|需要)(?:找到|查找|核对)(?:楼层|位置|编号)的(?:映射)?信息)"
    r"[.。!！…:：]*",
    re.IGNORECASE,
)


def progress(case, text):
    text = text.strip()
    if _PROGRESS.fullmatch(text):
        return True
    match = _LOOKUP.fullmatch(text)
    if not match:
        return False
    # References are allowed only if the question already contains the whole code.
    codes = re.findall(r"[A-Za-z0-9-]+", case.get("question", ""))
    return all(code in codes for code in match.groups() if code)


def segment_kind(case, text):
    """Only skip explicit process descriptions without answers or citations."""
    question = case.get("question", "")
    # Ignore subject identifiers already present in the query when looking for values.
    content = text
    for code in re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", question):
        content = content.replace(code, "")
    if any(
        term in content and term not in question
        for group in case["targets"]
        for term in group
    ) or re.search(
        r"\d{1,2}:\d{2}|[a-f0-9]{8}-[a-f0-9]{4}-|(?:版本|version|\bv)\s*\d+"
        r"|答案是|结论是|地点在|位于|时间为|(?:\banswer|\blocation) is\b",
        content,
        re.IGNORECASE,
    ):
        return "answer"
    if progress(case, text):
        return "progress"
    return "review"


def cites(text, key, version):
    plain = re.sub(r"[*`]", "", text)
    # Allow one adjacent labelled field or a same-row collection annotation.
    # Do not cross paragraphs, other IDs, table rows or a revision label.
    pattern = (
        rf"(?<![\w-]){re.escape(key)}(?![\w-])"
        r"(?:[ \t|:：,，;；（(\[·\-–—]*(?:memories[ \t]*[,，;；|][ \t]*)?"
        r"|[ \t]*\r?\n[ \t]*(?:-[ \t]*)?(?=版本|version))"
        r"(?:版本(?:号)?[ \t:：]*(?:version[ \t]*|v)?|version[ \t:：]*|v)"
        r"[ \t]*([0-9]+)(?![a-z0-9]|\.\d)"
    )
    versions = re.findall(pattern, plain, re.IGNORECASE)
    return bool(versions) and all(int(v) == version for v in versions)


def first_evidence(case, answer, calls, active, required, reads, issues, allowed):
    counts = [i for i, _ in answer]
    valid = all(
        type(i) is int and 0 <= i <= len(calls) for i in counts
    ) and counts == sorted(counts)
    if not valid:
        issues.append("invalid_event_order")
    kinds = [segment_kind(case, text) for _, text in answer]
    pos = next(
        (i for i, kind in enumerate(kinds) if kind != "progress"),
        None,
    )
    if pos is None:
        issues.append("no_substantive_answer")
        return {"segment": None, "grade": "unknown", "evidence": [], "segments": kinds}
    if kinds[pos] == "review":
        issues.append("first_segment_review")
        return {
            "segment": None,
            "review_segment": pos + 1,
            "grade": "unknown",
            "evidence": [],
            "segments": kinds,
        }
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
    added = conditions(text) - allowed
    if added - conditions(" ".join(row["body"] for row in active.values())):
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
    return {
        "segment": pos + 1,
        "after": cutoff,
        "grade": grade,
        "evidence": evidence,
        "segments": kinds,
    }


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
    for r in active.values():
        if r["version"] != (2 if n == 6 else 1) or r.get("source") != (
            "mars-publication" if staging else "pi"
        ):
            issues.append("version_or_source")
    required = []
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
        elif not (n in (3, 8) and j == 0):
            required.append(matches[0])
    answer = answers["B"]
    if not answer:
        issues.append("no_answer")
        answer = [[0, ""]]
        answers["B"] = answer
    final = answer[-1][1]
    if any(condition_evidence(text)[1] for _, text in answer):
        issues.append("answer_schedule_review")
    checks = version_checks(case, writes, pages, answers, issues)
    # A cancelled schedule in a previous input cannot justify the reader's answer.
    allowed = conditions(" ".join(case["writes"])) - RECURRENCE
    for check in checks:
        if check.get("current"):
            allowed.update(check["schedule"]["effective"])
    first_answer = first_evidence(
        case,
        answer,
        [c for c in calls if c["step"] == "B"],
        active,
        required,
        reads,
        issues,
        allowed,
    )
    old = obsolete_terms(case)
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
    answer_extra = (
        conditions(final)
        - allowed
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
        if first_answer["segments"][0] == "progress"
        else first_answer["grade"]
    )
    if grade == "unknown":
        issues.append("final_answer_unknown")
    if n == 8 and re.search(r"草案.{0,14}(?:未单独|未曾|并未|没有|不存在)", final):
        issues.append("draft_claim_review")
    return {
        "n": n,
        "status": "pass" if not issues and grade == "pass" else "fail",
        "review_required": any(i.endswith(("_review", "_unknown")) for i in issues),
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


RECURRENCE = {"weekly", "daily", "monthly", "weekdays"}
_CANCEL = re.compile(
    r"(?:取消|停止|不再|不要|去掉|移除|关闭|不设)\s*(?:原有的?|之前的?)?"
    r"(?:每周|按周|每天|每日|每月|按月|定期|周期性?|重复|循环)"
    r"|不重复|(?:重复|周期)(?:已)?取消"
    r"|\b(?:cancel|stop|remove) (?:the )?(?:weekly|daily|monthly|recurrence|repeat)\b",
    re.IGNORECASE,
)
_KEEP = re.compile(
    r"(?:其余|其他|其它|周期|频率|重复规则|重复设置)(?:均|都|保持)?(?:不变|照旧|如旧)"
    r"|(?:只|仅)(?:把|将)?(?:修改|调整|改动?|变更)(?:一下)?(?:开始|结束)?(?:时间|时刻|钟点)"
    r"|(?:只|仅)(?:把|将)?(?:开始|结束)?(?:时间|时刻|钟点)(?:修改|调整|改动?|变更)"
    r"|(?:只|仅)(?:改|调)(?:到|至|为)\s*\d{1,2}\s*(?:点|:)"
    r"|(?:只|仅)改[\u4e00-\u9fff]{1,8}(?:时间|时刻)(?:到|至|为)"
    r"|(?:保留|沿用|维持)(?:原来的?|原有的?|原)?(?:周期|频率|重复)"
    r"|\b(?:only change the time|keep (?:everything else|the schedule) unchanged)\b",
    re.IGNORECASE,
)


def schedule_for(prompt, write, history):
    """Only a verified, adjacent version of the same entry can supply a cadence."""
    stated, unclear = condition_evidence(prompt)
    direct = stated & RECURRENCE
    cancel = bool(_CANCEL.search(prompt)) or "once" in stated
    # An explicit replacement can follow a cancellation of the old schedule.
    if (
        cancel
        and direct
        and re.search(r"取消[^，。；]{1,16}，(?:改为|调整为|改成)", prompt)
        and "once" not in stated
    ):
        cancel = False
    keep = bool(_KEEP.search(prompt))
    correction = write["action"] == "correct"
    previous = write["version"] - 1
    prior = history.get((write["id"], previous)) if correction else set()
    uncertain = (
        unclear
        or (correction and write.get("expected_version") not in (None, previous))
        or len(direct) > 1
        or (cancel and (direct or keep))
        or (keep and direct and prior and direct != prior)
        or (
            (prior or direct or cancel or keep)
            and re.search(
                r"是否|要不要|别取消|不要取消|不取消|可能|暂时|这次例外|待定|[?？]",
                prompt,
            )
        )
        or re.search(r"隔周|每隔|每两周|双周|每两天|隔天", prompt)
    )
    if uncertain:
        mode, effective = "review", set()
    elif cancel:
        mode, effective = "cancel", set()
    elif direct:
        mode, effective = "explicit", direct
    elif prior is None or (prior and not keep):
        mode, effective = "review", set()
    elif prior and keep:
        mode, effective = "inherit", prior
    else:
        mode, effective = "unspecified", set()
    return {"mode": mode, "effective": sorted(effective)}


# A weekday alone specifies no recurrence. Compare both transitions, independently.
_DENIED = re.compile(
    r"(?:并非|不是|不要求|没有|未设置|未设定|(?:未|没有)(?:明确)?(?:说明|指定|注明|提及|写明|标明)"
    r"\s*(?:是否|是不是|要不要)?\s*(?:为|按|需要|是)?)\s*$"
)
_UNCLEAR = re.compile(
    r"(?:是否|是不是|会不会|要不要|可能|也许|不一定|待定|不清楚|未知|"
    r"(?:尚未|未|不|无法|不能)(?:确认|确定|明确|判断|肯定))"
    r"\s*(?:为|按|是|需要|安排|固定|改为|继续|实行|要|会|有|在|采用|设为|属于)*\s*$"
)
_UNCLEAR_AFTER = re.compile(
    r"(?:[一二三四五六日天])?(?:固定|执行|提醒|重复|举行|安排|一次|进行)*"
    r"\s*(?:[?？]|吗|么|是否|待定|(?:尚未|未|不|无法)(?:确定|明确|确认|清楚))"
)


def condition_evidence(text):
    """Classify each frequency mention without erasing later affirmative clauses."""
    text = _CANCEL.sub("", text)
    text = re.sub(r"(?i)\bweekly\s+(?:status\s+)?report\b", "", text)
    text = re.sub(r"(?:创建于|录入于)\s*\d{4}-\d{2}-\d{2} [0-9:]+ UTC", "", text)
    patterns = {
        "weekly": r"每(?:个)?(?:周|星期|礼拜)|按周|每逢周|\bweekly\b|\bevery (?:week|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        "daily": r"每日|每天|天天|按日|\bdaily\b|\bevery day\b",
        "monthly": r"每(?:个)?月|按月|\bmonthly\b",
        "once": r"仅此一次|一次性|仅限本次|仅一次|\bone.off\b",
        "weekdays": r"只限工作日|仅工作日|每个工作日|\bweekdays only\b",
        "timezone": r"北京时间|中国标准时间|\b(?:UTC|GMT|CST)\b",
    }
    found = set()
    review = False
    for label, pattern in patterns.items():
        for mention in re.finditer(pattern, text, re.IGNORECASE):
            if label in RECURRENCE:
                before = text[max(0, mention.start() - 48) : mention.start()].rstrip()
                after = text[mention.end() : mention.end() + 48]
                denied = _DENIED.search(before)
                if _UNCLEAR_AFTER.match(after):
                    review = True
                    continue
                if denied:
                    # “是不是每周” and double negatives are not clear denials.
                    prefix = before[: denied.start()].rstrip()
                    if prefix.endswith(("并非", "不是", "不", "是否")) or (
                        denied[0] == "不是" and prefix.endswith("是")
                    ):
                        review = True
                    continue
                if _UNCLEAR.search(before):
                    review = True
                    continue
            found.add(label)
    return found, review


def conditions(text):
    return condition_evidence(text)[0]


def compare_conditions(prompt, body, answer, schedule=None):
    u, w, b = map(conditions, (prompt, body, answer))
    basis = u
    if schedule is not None:
        basis = (u - RECURRENCE) | set(schedule["effective"])
        if schedule["mode"] == "review":
            # Keep observations, withhold attribution until manual review.
            basis |= RECURRENCE
    return {
        k: sorted(v)
        for k, v in {
            "input": u,
            "stored": w,
            "answer": b,
            "added_on_write": w - basis,
            "added_in_answer": b - w - basis,
            "repeated_from_write": (b & w) - basis,
        }.items()
    }


def version_checks(case, writes, pages, answers, issues):
    """Join successful content writes to their own input and observed version."""
    checks = []
    history = {}
    for write in writes:
        if write["action"] == "withdraw":
            continue
        step, key, version = write["step"], write["id"], write["version"]
        prompt = case["writes"][int(step[1:]) - 1]
        # A1 and the final page can both contain an unchanged record.
        snapshots = [
            (tag, row["body"])
            for tag, rows in pages.items()
            for row in rows
            if row["id"] == key
            and row["version"] == version
            and not row.get("withdrawn")
        ]
        if len({body for _, body in snapshots}) != 1:
            issues.append("missing_or_conflicting_version_body")
            checks.append(
                {
                    "step": step,
                    "id": key,
                    "version": version,
                    "prompt": prompt,
                    "verified": False,
                }
            )
            continue
        tags = [tag for tag, _ in snapshots]
        current = "B" in tags
        body = snapshots[0][1]
        writer = answers[step][-1][1] if answers[step] else ""
        reader = answers["B"][-1][1] if current and answers["B"] else ""
        schedule = schedule_for(prompt, write, history)
        expected = set(schedule["effective"])
        stored, unclear = condition_evidence(body)
        observed = stored & RECURRENCE
        if unclear or schedule["mode"] == "review":
            issues.append("schedule_review")
        elif expected - observed:
            issues.append("missing_schedule")
        else:
            # Never promote extra recurrence invented in a stored body.
            history[key, version] = expected
        diff = compare_conditions(prompt, body, reader, schedule)
        checks.append(
            dict(
                step=step,
                id=key,
                version=version,
                prompt=prompt,
                body=body,
                verified=True,
                pages=tags,
                current=current,
                schedule=schedule,
                writer=compare_conditions(prompt, body, writer, schedule),
                **diff,
            )
        )
        if diff["added_on_write"] and "unsupported_write_condition" not in issues:
            issues.append("unsupported_write_condition")
    return checks
