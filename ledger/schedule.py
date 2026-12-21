"""Local write checks. Callers bind host input to a turn and reads to the exact version.

No transport, storage or authorization. Never deserialize context from a tool's arguments.
"""
import re

_FREQUENCIES = {
    "weekly": re.compile(
        r"每个?(?:周|星期|礼拜)|周周|按周|每逢(?:周|星期)|\b(?:weekly|every week)\b"
        r"|\b(?:every (?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:mon|tues|wednes|thurs|fri|satur|sun)days)\b", re.I),
    "daily": re.compile(r"每天|每日|天天|每[早晚]|按天|\b(?:daily|every day)\b", re.I),
    "monthly": re.compile(r"每个?月|按月|\b(?:monthly|every month)\b", re.I),
}
_CANCEL = re.compile(
    r"(?:取消|停止|不再|不是|不要|无需|并非)\s*(?:按)?(?:每|重复|周期|循环|定期)|(?:仅|只)(?:限)?这(?:一)?次|(?:仅|只)(?:执行)?一次"
    r"|\b(?:cancel|stop|no longer|not) (?:the )?(?:recurr|repeat|weekly|daily|monthly|every )|\b(?:one[- ]off|just once)\b", re.I)
_TIME = re.compile(r"\d{1,2}\s*(?:[:：]\d{2}(?:\s*[ap]m\b)?|[点時时](?:半|\s*\d{1,2}分|\d{1,2}(?!\d|[:：点時时]))?|[ap]m\b)", re.I)
_CLOCK = re.compile(r"(?:只|仅)改(?:动)?(?:到|为|时刻|时间)|(?:时刻|时间)(?:仅|只)?改|\d{1,2}\s*(?:[:：点時时]|[ap]m\b)|\b(?:time only|only (?:the )?time)\b", re.I)
_DAY = re.compile(r"(?:星期|礼拜|周)[一二三四五六日天]|明天|后天|今天|\d+月\d+日|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_REPLACE = re.compile(r"改为|改成|改到|换成|调整为|变更为|改用|改按|转为|更正为|\b(?:switch|change|replace) (?:it )?to\b", re.I)
_MULTI = re.compile(r"另(?:外|记|一|存)|同时|分别|以及|还有|并且|[、；;\n]|和(?:记住|记录|提醒)|再记|\b(?:also|separately|another)\b", re.I)
_QUOTE = re.compile(r"《|书名|标题|名为|叫做|片名|引述|原话是|原文是|\b(?:title|book|called)\b", re.I)
_FLAGS = ("required", "can_keep", "time_only")
ERRORS = {
    "unsupported": "Unsupported recurrence. Read the current record before edits. Retry with an explicit title and body using only the user's schedule wording. A date or weekday alone proves neither repetition nor a one-off event. Write only the current arrangement. Previous versions retain the history.",
    "missing": "Missing recurrence. Retry with the explicit new frequency in the body. Do not keep a cancelled frequency.",
    "lost": "Time-only correction lost the prior recurrence. Preserve the same record's frequency in the body.",
}


# Match whole explanatory clauses, not arbitrary text around a frequency.
# Never erase a second arrangement, a question or a conditional cancellation.
_RATE = r"每(?:天|日|个?月|个?周[一二三四五六日天]?|星期[一二三四五六日天]?)"
_OLD = rf"(?:原(?:来|有)?的?\s*)?{_RATE}\s*(?:的)?(?:重复(?:的?提醒)?|提醒|安排|训练|计划)?"
# In a dated history note the subject of cancellation must be explicit.
# Do not span clauses or consume arbitrary text between dates and reminders.
_OLD_SLOT = (
    r"原(?P<rate>每天|每日|每个?月|每个?周|每星期)(?:[一二三四五六日天])?"
    rf"\s*{_TIME.pattern}\s*(?:(?:至|到|[-–—~～])\s*{_TIME.pattern})?\s*的\s*(?P=rate)提醒"
)


def _note(pattern):
    return re.compile(r"(?:^|(?<=[，,。；;、（(\n]))[ \t]*(?:" + pattern +
                      r")[ \t]*(?=$|[，,。；;、）)\n])")


# A one-off needs event wording or a standalone frequency. An adjective
# attached to a product name (一次性用品) supplies no scheduling evidence.
_EVENT = (r"完成|发生|进行|举行|举办|执行|安排|提醒|任务|事件|活动|会议|训练|日程|计划"
          r"|讲座|预约|通知|配送|交付|签收|入[仓库]|出[仓库]|收货|发货|验收|盘点|交接")
_END = r"(?=\s*(?:$|[，,。；;、）)！!:：]))"
_ONCE = re.compile(
    r"(?:仅|只)(?:限)?(?:此|这|本|某)?(?:执行|安排|举行|发生|提醒|进行)?一(?:次(?!性)|回)|仅限本次|只做一次(?!性)|就一次(?!性)|一次就好"
    rf"|一次性(?:的)?(?:{_END}|(?=\s*(?:{_EVENT}|\d{{1,2}}[:：点时])))"
    rf"|(?:不(?:再|会)?|无|不含|没有)(?:周期性?)?重复(?:{_END}|(?=的?(?:{_EVENT})))"
    r"|\b(?:one[- ]off|one[- ]time(?! (?:password|code|key|passcode))|just once|only once|does not repeat|non[- ]recurring)\b", re.I)
_QUOTED = re.compile(r"《[^》\n]+》|(?:引述|原话|原文|书名|片名|标题|名为|标语)(?:是|为|叫)?[：: ]*[“「\"‘][^”」\"’\n]+[”」\"’]")
# "Every week, just once per week" is a count within a repeating interval.
_PER_INTERVAL = re.compile(rf"({_RATE}(?:\s*{_TIME.pattern})?)\s*(?:仅|只)?(?:限)?(?:执行|提醒|安排|举办|举行)?一次(?!性)")
_LABELS = frozenset(_FREQUENCIES) | {"once"}
_CANCELLED_NOTE = _note(
    rf"(?:{_OLD}|{_OLD_SLOT})\s*已(?:经)?取消|(?:已(?:经)?)?取消\s*{_OLD}"
    rf"|不(?:再)?(?:使用|采用|沿用|按|设置|安排)?\s*{_RATE}\s*(?:的)?(?:重复(?:的?提醒)?|提醒|安排|计划)"
)
_CANCELLED_SLOT = _note(rf"(?:已(?:经)?)?取消\s*{_OLD_SLOT}")
# A named owner or location can separate the cancellation verb from its
# rate. Strip only a complete, affirmative note about a single schedule.
_SUBJECT = rf"[\w .·-]{{0,64}}{_RATE}\s*的?[\u4e00-\u9fff]{{2,4}}(?:一次)?"
_NAMED = _note(
    rf"(?:已(?:经)?)?(?:取消|停止)\s*(?P<old>{_SUBJECT})"
    rf"|(?P<ended>{_SUBJECT})已(?:经)?(?:取消|停止)"
    rf"|(?P<replaced>{_SUBJECT})(?:改为|改成|换成|调整为)一次"
)
_UNCLEAR = re.compile(r"是否|还是|不确定|尚未确认|未定|可能|如果|[吗呢么?？]")
_CLAUSES = re.compile(r"[，,。；;、（(）)\n]+")
_RATE_MENTION = re.compile("|".join(p.pattern for p in _FREQUENCIES.values()), re.I)


def _history(match):
    subject = match["old"] or match["ended"] or match["replaced"]
    if (len(_RATE_MENTION.findall(subject)) != 1 or _REPLACE.search(subject)
            or _UNCLEAR.search(subject) or _MULTI.search(subject)
            or _ONCE.search(subject) or "一次性" in subject
            or re.search(r"若|却|但|仍|照常|继续|改|另|并|然后|不|取消|停止|未|假如|建议|打算|能否|新增|重开", subject)):
        return match[0]
    return "仅一次" if match["replaced"] else ""


# Lack of evidence is not a cancellation. Keep any verified current frequency
# on a time-only edit even if a different frequency is explicitly unknown.
_OPTION = rf"(?:{_OLD}|(?:仅|只)(?:此|这|某)?一次|一次性|不重复)"
_UNKNOWN_NOTE = _note(
    rf"(?:未(?:曾)?|没有)(?:明确)?(?:说明|注明|提及|指定|确认|给出|提到)\s*"
    rf"(?:是否(?:为|按|是|需要)?|有无)?\s*{_OPTION}"
    rf"|(?:是否(?:为|按|是)?\s*)?{_OPTION}(?:[（(]或{_OPTION}[）)])?\s*"
    r"(?:尚)?(?:未知|不明|未定|未明确|未说明|未注明|未确认)"
)


def _current(text):
    text = _PER_INTERVAL.sub(r"\1", _QUOTED.sub("", text or ""))
    text = _CANCELLED_SLOT.sub("", _CANCELLED_NOTE.sub("", _UNKNOWN_NOTE.sub("", text)))
    return _NAMED.sub(_history, text)


def _count_once(text):
    # A count within an interval (每天巡查一次) is not a single occurrence.
    for part in _CLAUSES.split(text):
        if _RATE_MENTION.search(part):
            continue
        if re.search(r"(?:执行|举办|举行|安排|提醒|改为|改成|换成|调整为)一次\s*$", part):
            return True
        if (_DAY.search(part) or _TIME.search(part) or re.search(r"(?:只|仅)(?:在|于)", part)) and re.search(
                r"(?<![第上下前后每再])一次\s*$", part):
            return True
    return False


def frequencies(text):
    text = _current(text)
    labels = {kind for kind, pattern in _FREQUENCIES.items() if pattern.search(text)}
    if _ONCE.search(text) or _count_once(text):
        labels.add("once")
    return labels


def _editing(clause):
    for part in re.split(r"并且|并|且|同时", clause):
        action = re.sub(r"^(?:请|麻烦)?(?:只需|只|仅)?(?:直接)?", "", "".join(part.split()))
        if not re.fullmatch(
            r"(?:替换|覆盖|修改|更新|更正|修正)(?:原有?|原来|旧|已有|当前|同一|这)的?(?:一?条)?(?:记录|条目|记忆)"
            r"|(?:不[要用必需得]?|别|勿|禁止)(?:另外?|另行|再)?(?:新建|建|创建|新增|保存|存)(?:一条)?新?(?:记录|条目|记忆)?"
            r"|(?:保留|沿用|保持)(?:原有?|同一)(?:记录)?(?:ID|编号)(?:不变)?", action, re.I):
            return False
    return True


def _facts(prompt):
    parts = re.split(r"([，,。！？!?、；;\n]+)", prompt)
    kept = []
    for i in range(0, len(parts), 2):
        clause = parts[i].strip()
        if clause and not _editing(clause):
            if kept:
                kept.append(parts[i - 1])
            kept.append(clause)
    if kept and prompt.rstrip().endswith(("?", "？")):
        kept.append("？")
    return "".join(kept)


def _single_slot(text):
    times = list(_TIME.finditer(text))
    if len(times) != 2:
        return len(times) == 1
    gap = text[times[0].end():times[1].start()].strip()
    return bool(re.fullmatch(r"(?:至|到|[-–—~～]|to)\s*(?:上午|下午|中午|晚上|凌晨|次日)?", gap, re.I))


def _other_fact(text):
    for clause in map(str.strip, re.split(r"[，,。！？!?]", text)):
        if not clause or _CLOCK.search(clause) or frequencies(clause):
            continue
        if re.match(r"(?:请|麻烦)?(?:记住|记下|记录).+", clause):
            return True
        if not re.search(r"(?:^|\s)(?:我是|请|麻烦|别|不要|记住|记下|记录|提醒|返回|回复|回报|简短|谢谢)", clause):
            return True
    return False


def _single_intent(prompt):
    """Return just the recurrence enums and flags for this host-supplied turn."""
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    text = _facts(prompt)
    cancel = bool(_CANCELLED_NOTE.search(text) or _CANCEL.search(text)
                  or re.search(r"取消|停止", _QUOTED.sub("", text)))
    text = _current(text).strip("，,。；;、\n ")
    targets = _REPLACE.split(text)
    target = targets[-1]
    # A question or an unresolved choice cannot authorize either alternative.
    # Keep these clauses visible on the output side to reject ambiguous writes.
    # Ambiguous scope is never evidence for making the old rate mandatory.
    # Split a replacement first so its target survives a same-clause cancel.
    target = "，".join(part for part in _CLAUSES.split(target)
                      if not _UNCLEAR.search(part) and not re.search(r"取消|停止", part))
    positive = re.split(_CANCEL, target, maxsplit=1)[0]
    explicit = frequencies(positive)
    # A one-off can itself end a repeated schedule. Do not discard it when
    # splitting away a cancelled rate. A clock alone never supplies this label.
    one_off = _ONCE.search(target)
    if _count_once(target) or (len(targets) > 1 and re.match(r"\s*一次(?!性)", target)):
        explicit.add("once")
    elif one_off and not re.search(r"(?:并非|不是|若|未确认|未说明)(?:为|是|属于)?\s*$",
                                   target[:one_off.start()]):
        explicit.add("once")
    else:
        explicit.discard("once")
    keep = bool(re.search(r"(?:周期|频率)不变|keep (?:the )?frequency", text, re.I))
    required = ("once" not in explicit and len(explicit) == 1 and _single_slot(positive)
                and not _MULTI.search(text) and not _QUOTE.search(text) and not _other_fact(positive))
    return dict(explicit=sorted(explicit), required=required,
                can_keep=not cancel and not explicit and (keep or not _DAY.search(text)),
                time_only=keep or bool(_CLOCK.search(text)))


def _slots(text):
    return [re.sub(r"\s+", "", value.lower()).replace("：", ":")
            for value in _TIME.findall(text or "")]


# Only for comparing inherited tags. Never strip evidence from stored text or
# change the turn guard's interpretation of a write.
_ENDED_CLOCK = _note(
    rf"原(?:来|有)?的?[ \t]*(?:{_RATE}[ \t]*)?{_TIME.pattern}[ \t]*的?"
    r"(?P<subject>(?:(?!仍|未|不|另|和|若|或|及|但|已)[\u4e00-\u9fff]){0,8})已(?:经)?(?:取消|停止)"
)
_RATE_TAG = re.compile(
    r"(?:每天|每日|每周|每月|仅一次|只(?:执行)?一次|单次|一次性)(?:任务|提醒|安排|日程|计划)?"
    r"|(?:daily|weekly|monthly|one[- ]off)(?: task| reminder)?", re.I)
_TAG_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")


def _tag_evidence(text):
    active = _ENDED_CLOCK.sub("", text)
    facts = _current(active)
    clocks = {(int(hour), minute) for hour, minute in _TAG_CLOCK.findall(facts)}
    rates = frequencies(active)
    if re.search(r"单次(?:任务|提醒|安排|日程|计划|执行)", facts):
        rates.add("once")
    return clocks, rates


# A different slot elsewhere in the record cannot prove a replacement.
# Limit implicit cleanup to the same statement with its schedule changed,
# or an unambiguous cancellation naming the previous clock.
_TENTATIVE = re.compile(
    r"也许|或许|假如|若|建议|提议|考虑|打算|拟|候选|待定|待确认|暂定|尚未|未定|没定|未确认|待批|未通过|未获|未批准|没有|否定|驳回|撤销|未决定"
    r"|能否|不|拒绝|否决|取消|停止|别改|勿改|并非|\b(?:not|never|maybe|might|if|proposed|pending|cancelled)\b", re.I)
_TAG_WHEN = re.compile(
    rf"{_RATE}|(?:仅在|只在|仅限|仅|只)?(?:本|这|下)?(?:{_DAY.pattern})|{_ONCE.pattern}"
    r"|单次|每个?(?:早|晚)|\b(?:daily|weekly|monthly)\b", re.I)


def _statement_shape(text):
    # Keep other text and clause boundaries, including non-clock time
    # expressions. A paraphrase we cannot align is not permission to drop tags.
    # A rate moving into a different clause is a different schedule.
    shape = []
    for clause in _CLAUSES.split(text):
        if not clause.strip():
            continue
        timed = _TAG_CLOCK.sub(":", clause)
        words = _TAG_WHEN.sub("", timed)
        words = re.sub(r"[ \t]+|(?:明确)?(?:调整为|改为|改成|改到)|(?:执行|一次)(?=\s*[.]?$)", "", words)
        shape.append((words, bool(_RATE_MENTION.search(clause) or _ONCE.search(clause)
                                  or _count_once(clause) or "单次" in clause)))
    return shape


# A heading and a list of fields can echo the same event. Count occurrences
# in the actual statement before deduplicating values across the record.
_DATE_FIELD = r"\d{4}-\d{2}-\d{2}(?:（(?:本|这|下)?周[一二三四五六日天]）)?"
_ECHO_FIELD = re.compile(
    rf"-\s*(?:日期[：:]{_DATE_FIELD}|频次[：:](?:{_RATE}|{_ONCE.pattern})"
    rf"|时间[：:]{_TAG_CLOCK.pattern}(?:（(?:用户)?未注明时区）)?)")


def _event_words(text, subject, structured):
    shape = _statement_shape(text)
    if (len(shape) != 1 or len(_TIME.findall(text)) > 1 or len(_RATE_MENTION.findall(text)) > 1
            or _MULTI.search(text) or re.search(r"[和及另与]", text)):
        return None
    words = shape[0][0].replace(":", "")
    if words.count(subject) != 1:
        return None
    # An explicitly named action may precede or follow its object.
    return words.replace(subject, "").replace("负责", "") if structured else words


def _cancelled_event(text, subject):
    heading, _, body = text.partition("\n")
    statement, _, fields = body.partition("\n\n")
    statement = re.sub(rf"(?:(?:仅在|只在)[ \t]*)?{_DATE_FIELD}", "", statement)
    parts = [part for part in _CLAUSES.split(statement) if part.strip()
             and not re.fullmatch(rf"\s*补录时间[：:]{_TAG_CLOCK.pattern}\s*", part)]
    if len(parts) != 1:
        return None
    clause = parts[0]
    clocks, rates = _tag_evidence(clause)
    if not clocks or rates != _tag_evidence(text)[1]:
        return None

    # Keep non-schedule fields for exact comparison. A second schedule field
    # or an unexplained clock is not evidence for a single replacement.
    details, echoes = [], set()
    for line in fields.splitlines():
        if _ECHO_FIELD.fullmatch(line):
            name = re.split("[：:]", line, 1)[0].lstrip("- \t")
            if name in echoes or _tag_evidence(line)[0] - clocks:
                return None
            echoes.add(name)
        elif _TIME.search(line) or _RATE_MENTION.search(line):
            return None
        else:
            details.append(line)
    tasks = [line for line in details if re.match(r"-\s*任务[：:]", line)]
    if tasks and (len(tasks) != 1 or not re.fullmatch(rf"-\s*任务[：:]{subject}", tasks[0])):
        return None
    words = _event_words(clause, subject, bool(tasks))
    if words is None:
        return None
    if _TIME.search(heading) or _RATE_MENTION.search(heading):
        if (_tag_evidence(heading)[0] - clocks
                or _event_words(heading, subject, bool(tasks)) != words):
            return None
    return words, details


def inherited_tags(labels, previous, current):
    """Drop only whole schedule labels contradicted by a replacement schedule."""
    if previous == current or not any(_TAG_CLOCK.fullmatch(t) or _RATE_TAG.fullmatch(t) for t in labels):
        return labels
    old_times, old_rates = _tag_evidence(previous)
    new_times, new_rates = _tag_evidence(current)
    active, ended = _ENDED_CLOCK.subn("", current)
    if (_TENTATIVE.search(active) or _UNCLEAR.search(active)
            or len(old_times) > 1 or len(old_rates) > 1 or len(new_rates) > 1):
        return labels
    if ended:
        if ended != 1 or not old_times:
            return labels
        note = _ENDED_CLOCK.search(current)
        subject = note["subject"].removesuffix("安排")
        if not subject or _tag_evidence(note[0].strip().removeprefix("原")) != (old_times, old_rates):
            return labels
        old_event = _cancelled_event(previous, subject)
        if old_event is None or _cancelled_event(active, subject) != old_event:
            return labels
    elif _statement_shape(previous) != _statement_shape(current):
        return labels
    kept = []
    for tag in labels:
        clock = _TAG_CLOCK.fullmatch(tag)
        if clock and len(new_times) == 1 and (int(clock[1]), clock[2]) in old_times - new_times:
            continue
        if new_rates and _RATE_TAG.fullmatch(tag):
            rates = {"once"} if tag.startswith("单次") else frequencies(tag)
            if rates and rates <= old_rates - new_rates:
                continue
        kept.append(tag)
    return kept


def local_intent(prompt):
    """Only for the lifetime of one active turn. Never send slots to a host or log."""
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    text = _facts(prompt)
    if _QUOTE.search(text):
        return _single_intent(text)
    # Clocks in an explicitly cancelled history note are not additional slots.
    parts = re.split(r"[，,。！？!?、；;\n]+|(?:另记|另存|再记|另外|同时|还有|以及)", _current(text))
    timed = []
    for part in parts:
        if not _TIME.search(part):
            continue
        if not _single_slot(part):
            return None
        timed.append((_slots(part), _single_intent(part)))
    if len(timed) < 2:
        return _single_intent(text)
    # Matching requires one whole, distinct time slot. No title/body text
    # or other identifiers are retained. A repeated slot is ambiguous.
    return {"slots": [[times, item] for times, item in timed]}


def schedule_intent(prompt):
    """Portable form. A multi-item turn cannot cross a process boundary."""
    result = local_intent(prompt)
    return None if result and "slots" in result else result


def _select(intent, title, body):
    if not isinstance(intent, dict) or set(intent) != {"slots"}:
        return intent
    slots = intent["slots"]
    if not isinstance(slots, list) or len(slots) < 2:
        return None
    times = _slots(body)
    heading = _slots(title)
    if not times or heading and heading != times:
        return None
    matches = []
    for pair in slots:
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], list):
            return None
        if pair[0] == times:
            matches.append(pair[1])
    return matches[0] if len(matches) == 1 else None


def _valid(labels):
    return (isinstance(labels, list) and all(isinstance(x, str) and x in _LABELS for x in labels)
            and labels == sorted(set(labels)))


def snapshot(previous):
    """Retain only the frequencies of a verified untruncated read."""
    if isinstance(previous, dict) and all(isinstance(previous.get(k), str) for k in ("title", "body")):
        return {k: sorted(frequencies(previous[k])) for k in ("title", "body")}


def check_snapshot(intent, *, title, body, prior=None):
    intent = _select(intent, title, body)
    if (not isinstance(intent, dict) or set(intent) != {"explicit", *_FLAGS}
            or not _valid(intent["explicit"]) or any(type(intent[k]) is not bool for k in _FLAGS)
            or (intent["required"] and len(intent["explicit"]) != 1)
            or (intent["explicit"] and intent["can_keep"])):
        return "unavailable"
    if prior is not None and (not isinstance(prior, dict) or set(prior) != {"title", "body"}
                              or not all(_valid(values) for values in prior.values())):
        return "unavailable"
    inherit = intent["can_keep"] and prior is not None
    allowed = set(prior["title"] + prior["body"]) if inherit else set(intent["explicit"])
    written = frequencies(body)
    heading = set(prior["title"]) if title is None and prior else frequencies(title)
    if (heading | written) - allowed:
        return "unsupported"
    if intent["required"] and allowed - written:
        return "missing"
    if inherit and intent["time_only"] and allowed - written:
        return "lost"
    return "ok"


def check_intent(intent, *, title, body, previous=None):
    return check_snapshot(intent, title=title, body=body, prior=snapshot(previous))


def check_schedule(prompt, *, title, body, previous=None):
    return check_intent(local_intent(prompt), title=title, body=body, previous=previous)
