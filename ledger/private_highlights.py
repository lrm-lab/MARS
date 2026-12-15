"""Offline rule grammar for private highlights. No storage or inference."""
import re


# Only select short, self-contained user statements. Never use an assistant's
# speculation or an entire turn as a fallback when extraction is uncertain.
SIGNALS = (
    ("correction", "experience", r"纠正|更正|说过了|说错|弄错|不对(?:[：:]|$)|改成|改为|改用|改在|不要把|我说过好几次|别再|不要再|别放|不得|禁止|不允许|\b(?:correction|instead of|stop doing)\b"),
    ("decision", "decision", r"决定|敲定|拍板|最终确定|确认采用|定了(?:[：:]|$)|定于|定在|已确认|正式发布|上线成功|里程碑|\b(?:decision|decided|agreed|milestone)\b"),
    ("preference", "preference", r"以后|今后|默认|偏好|每次都|始终|\b(?:always|prefer|from now on|by default)\b"),
    ("important", "fact", r"重要|关键|牢记|记住|务必|\b(?:important|critical|remember)\b"),
)
RULES = [(signal, kind, re.compile(pattern, re.I)) for signal, kind, pattern in SIGNALS]
EMPHASIS = re.compile(r"^(?:(?:这(?:件事情|件事|事|个事情|个|一点|条)?)?(?:非常|很|特别)?重要|请记住|important)$", re.I)
FRICTION = re.compile(r"^(?:不对|错了|又错了|不是这个意思|没听懂|wrong|that's wrong)$", re.I)
IGNORE = re.compile(r"不(?:要|用|必)记|别记|不重要|临时|一次性|仅本次|只限这次|这次先|仅今天|只限今天|\b(?:ignore|temporary|one[- ]off|do not (?:save|remember))\b", re.I)


UNCERTAIN = re.compile(
    r"(?:还没|尚未|并未|没有|没|无法|未能|再|待|尚待|暂不)决定|没定|待定|暂定|尚未确认|不确定|"
    r"(?:以后|今后)(?:就|都)?(?:按|照|像)(?:这个|这样|之前|那个)(?:来|做|办|吧)?$|"
    r"\b(?:not yet decided|undecided|no decision|haven't decided|tentative)\b", re.I)


def eligible(part, *, allow_asides=False):
    return (0 < len(part) <= 240 and not part.endswith(("?", "？")) and "\0" not in part
            and (allow_asides or not IGNORE.search(part)) and not UNCERTAIN.search(part)
            and not re.search(r"比如说|假设|举个例子|for example", part, re.I))


def statements(text):
    return [s.strip(" ，,") for s in re.split(r"[。！!；;\n]+|(?<=[.?？])\s+|(?<=[？?])", text)
            if s.strip(" ，,")]


def skip(text):
    return (text.startswith(("[CoForge ", "<memory-index>", "<standing-prompt-update>"))
            or re.search(r"(?:不要|别|不用)(?:把.{0,20})?(?:记住|保存|记录|记下来|存进)|do not (save|remember|record)", text, re.I))


# Extract complete clauses and preserve the original message as the source.
BOUNDARY = re.compile(r"[，,]|[—–]+|\s+[-/]\s+")
ASIDE = re.compile(
    r"(?:临时|一次性|仅本次|只限这次|这次先|仅今天|只限今天)|"
    r"(?:快递|包裹)?(?:取件|提货|取餐|订单|快递|外卖|验证|排队|快递单)(?:号|码)|"
    r"(?:我)?(?:今天|刚才|昨天|刚刚|今晚|中午|早上|晚上)(?:我|的)?(?:早[饭餐]|午[饭餐]|晚[饭餐]|吃|喝|买|天气|下雨|收到了)|"
    r"(?:我|刚)?(?:早[饭餐]|午[饭餐]|晚[饭餐])(?:吃|喝|是|还是)|"
    r"\b(?:temporary|one[- ]off|(?:pickup|order|tracking|verification) (?:code|number)|"
    r"(?:today |yesterday )?i (?:ate|had|bought|drank)|(?:today's )?lunch (?:was|is))\b", re.I)
# A relative-time phrase can be part of a dated decision, but it should
# not become a second instruction just because it contains "need" or "use".
TRANSIENT = re.compile(
    r"今天|今晚|昨天|刚刚|刚才|我刚|我还|我买了|我吃了|这会儿|等会儿|一会儿|"
    r"\b(?:today|tonight|yesterday|i just|i need to)\b", re.I)
QUALIFIER = re.compile(
    r"^(?:但|不过|然而|除非|除了|仅当|仅限|如果|若|只要|只有|否则|前提|而|仅对|"
    r"(?:but|except|unless|if|only|provided|otherwise|however)\b)", re.I)
# Only accept complete predicates for an exception. Matching the same
# language or a noun somewhere in both clauses is not sufficient.
LANG = (r"(?:(?:中|英|法|日|德|韩|俄|葡|西|意|荷兰|意大利|西班牙|葡萄牙|阿拉伯|"
        r"瑞典|波兰|土耳其|越南|印尼|泰|汉)(?:文|语)|繁体|简体)")
LANG_EN = (r"(?:English|Chinese|French|German|Spanish|Japanese|Korean|Russian|Portuguese|"
           r"Italian|Dutch|Arabic|Swedish|Polish|Turkish|Vietnamese|Indonesian|Thai)")
DOC = r"(?:周报|日报|月报|会议纪要|纪要|报告|邮件|简报|通知|公文|文档)"
AUDIENCE = r"(?:(?:海外|国内|国际|内部|外部|境外|对外|对内|外国)(?:客户|团队|用户|读者|同事|分部|版本)?|客户|[\u4e00-\u9fff]{2,5}(?:和[\u4e00-\u9fff]{2,5})?(?:分部|分公司|团队))"
LANG_CHANGE = re.compile(
    rf"(?:但是?|不过|除非|如果|仅对|而)?(?:给|对)?(?P<audience>{AUDIENCE})?(?:的)?(?P<doc>{DOC})?"
    rf"(?:仍然?|继续|依然|还|则|统一)?(?:使用|用|改用|改为|要求|保留|写成){LANG}(?:版)?")
LANG_CHANGE_EN = re.compile(
    rf"(?:(?:but|except|unless) )?(?:keep|use|write in) {LANG_EN} for "
    r"(?:[A-Z][a-z]{1,18}(?: and [A-Z][a-z]{1,18})?|(?:overseas|internal|external|international) (?:clients|teams|customers))"
    rf"|except for [A-Z][a-z]{{1,18}} where we use {LANG_EN}")
UNIT = re.compile(r"公制|英制|\b(?:metric|imperial|met(?:er|re)s?|miles?|feet|km)\b", re.I)
DIRECTIVE = re.compile(r"仍然?|依然|继续|需|必须|应当|改为|改用|要保留|要删除|不写|去掉|不用|要求|"
                       r"使用|采用|保留|输出|写成|附上|用.{1,12}(?:语|文|版|格式)$|\b(?:still|must|use|keep|remain|only|instead)\b", re.I)
RETRACTED = re.compile(
    r"撤回|收回刚才|作废|当我没说|取消(?:刚才|之前|前面|上次|这[个条])的?(?:决定|要求|偏好)|"
    r"\b(?:forget (?:that|this)|scratch that|disregard (?:that|this)|take that back)\b", re.I)


def related(head, clause):
    if re.fullmatch(rf"(?:除{AUDIENCE}外|{AUDIENCE}(?:除外|例外))", clause):
        return True
    match = LANG_CHANGE.fullmatch(clause)
    if match and re.search(LANG, head):
        document = match["doc"]
        return (not document or document in head) and bool(match["audience"] or document)
    if re.search(LANG_EN, head, re.I) and LANG_CHANGE_EN.fullmatch(clause):
        return True
    if UNIT.search(head):
        return bool(re.fullmatch(r"除非客户要求(?:公制|英制)|(?:but )?(?:keep|use) (?:miles|feet|km) for "
                                 r"(?:[A-Z]{2} )?(?:routes|maps|charts)|except for existing "
                                 r"(?:charts|maps|routes) in (?:feet|miles|km)", clause))
    # Explicitly announced corrections and complementary redaction rules.
    if re.fullmatch(r"(?:纠正一下|不对|定了|周[一二三四五六日天]定了)", head):
        return bool(re.fullmatch(rf"(?:客户|内部|外发|对外)?(?:{DOC}|材料)(?:去掉|不写|保留|加上)(?:报价|手机号|价格|电话|地址)", clause))
    return bool(re.search(r"别放|不写|去掉|不要把", head)
                and re.fullmatch(r"(?:但)?(?:内部|对内|原始|原版)(?:成本表|报价单|表格|文件)(?:要|需)?保留", clause))


# A scoped requirement restating its own subject is independently useful.
SCOPED_RULE = re.compile(
    rf"(?:内部|外部|对外|客户|海外|国内)(?:合规|审计|财务)?{DOC}(?:需|应|必须|要)(?:附上?|包含|保留|注明)(?:决策|任务|成本|风险|项目|审核|附件)(?:列表|清单|明细|记录|结果|表)")
# Recognize incidental events on their own, without matching the topic of
# any other clause. Unknown qualifications still cause abstention.
EVENT = re.compile(
    r"(?:我|今天|昨天|刚才|刚刚|我的|今天的)?(?:快递|包裹|外卖|订单|快件)(?:已|刚|已经)?(?:到|放|寄|送|取|收|在|来)|"
    r"(?:my |the )?(?:parcel|package|delivery|order|courier) (?:has |was |is )?(?:arrived|delivered|left|at)\b", re.I)
SEPARATE = re.compile(
    r".{1,16}的.{1,18}(?:需要|需附|必须|要用|需用|要买)|"
    r".{1,16}(?:快递|包裹|外卖|取件|收货)|"
    r".*\b(?:courier|delivery|parcel|package|homework|groceries|taxi|lunch|dinner)\b", re.I)
PAREN = re.compile(r"\s*(?:\(([^()]+)\)|（([^（）]+)）)\s*$")


AMBIGUOUS = re.compile(
    r"顺便|另外|对了|话说|说不准|不一定|再说|看情况|可能|也许|待确认|还没定|不知道|"
    r"(?:以后|今后).{0,6}(?:前面|上面|之前|刚才).{0,4}(?:这个|那个|那样|这样)|这个先|那个先|还没想好|这次|是否|或许|暂时|顺带|回头再|待商量|先别|(?:这样|那样|那个|这个)(?:吧|办|来)?$|[（()）]|"
    r"\b(?:maybe|perhaps|by the way|not sure|tbd)\b|"
    r"\d{5,}|(?<![a-z0-9_])(?=[a-z0-9_-]*[a-z])(?=[a-z0-9_-]*\d)[a-z0-9_-]{5,}\b", re.I | re.ASCII)
# Only truncate an unpunctuated suffix after a completed instruction.
# A number mentioned *in* a policy must never turn "never store ..." into
# an incomplete or inverted instruction.
COMPLETE = re.compile(
    r"(?:文|语|版|格式|发布|上线|生效|报价|成本|完成|通过|"
    r"english|chinese|french|spanish)$", re.I)
EVENT_START = re.compile(
    r"(?:今天|昨天|今晚|刚才|刚刚|早上|中午|晚上|我|午饭|晚饭|早饭|i |today |yesterday )", re.I)
SCOPE_CHANGE = re.compile(r"但|除非|如果|不过|例外|仅限|仍用|否则|除外|除.+外|\b(?:but|if|unless|except)\b", re.I)
LABEL = re.compile(r"^(?:请记住|重要|决定|纠正|更正|important|decision|correction)[：:]\s*", re.I)


# Positive grammar for the payload of an automatic memory. Signal words
# classify a statement; they never authorize copying arbitrary trailing text.
CHOICE = rf"(?:{LANG}|PDF|CSV|TSV|Markdown|HTML|PNG|SVG|公制|英制|电子版|纸质版|红色|蓝色)"
DOCUMENT = rf"(?:{DOC}|发票|账单|表格|清单|图表|稿件|对外稿|材料)"
EN_DOCUMENT = r"(?:reports?|invoices?|meeting minutes|slides?|emails?|images?|charts?|documents?|summaries)"
EN_VALUE = rf"(?:{LANG_EN}|PDF|CSV|TSV|Markdown|HTML|PNG|SVG|metric units|imperial units|meters|feet)"
DAY = r"(?:今天|明天|下周|本周|周[一二三四五六日天]|(?:下周|本周)[一二三四五六日天])"
EN_DAY = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day"
# Parse conjunctions inside an object or a value before looking for
# boundaries. Each accepted clause must consume the entire candidate.
FORMS = tuple(re.compile(pattern, re.I) for pattern in (
    rf"(?:(?:以后|今后|默认|每次都|始终|请|不要再|全部|把|{AUDIENCE})){{0,4}}"
    rf"(?:{DOCUMENT}(?:和{DOCUMENT})?)?(?:都|默认|统一)?"
    rf"(?:采用|使用|用|改为|改用|改成|输出为|导出为?|以)\s*{CHOICE}(?:和{CHOICE})?(?:为主|版)?",
    rf"(?:今后|以后|默认)?(?:发票|账单|邮件)(?:寄到|发送给|发给)(?:财务部|负责人|团队|客户)",
    rf"(?:今后|以后|默认)?会议(?:改为|定在|改在){DAY}",
    rf"(?:以后|每次都|请|务必)?(?:保留|附上|不写|去掉|别放)?(?:原始|内部|外部|客户|对外|附件)?"
    rf"(?:{DOCUMENT}|报价|价格|成本|数据)(?:(?:不写|别放|保留|去掉)(?:报价|成本|价格|电话|手机号))?",
    rf"(?:禁止|不要把|不得|不允许)(?:在首页展示|客户|内部|外部)?(?:电话|手机号|报价|成本|地址)"
    rf"(?:写在(?:对外|内部|客户)?{DOCUMENT}(?:上|里)?)?",
    rf"(?:纠正一下|不对|定了|{DAY}定了|[A-Za-z甲乙丙]方案)",
    rf"(?:(?:决定|确认采用|最终确定|敲定|拍板|已确认|里程碑)[：:]?)?"
    rf"(?:[\u4e00-\u9fff]{{1,8}}项目|新版本|{DOCUMENT})?{DAY}?"
    r"(?:开始)?(?:发布|上线|交付|迁移数据|封版|推迟|试运行|部署|验收|完成|启用|延期)(?:新版本|版本|新功能)?",
    rf"(?:[\u4e00-\u9fff]{{1,8}}项目){DOCUMENT}",
    rf"(?:(?:By default|Always|From now on) )?(?:export|write|prepare|send|use|keep) "
    rf"(?:(?:a |the )?{EN_DOCUMENT}(?: and {EN_DOCUMENT})? (?:in|as) |a )?"
    rf"{EN_VALUE}(?: and {EN_VALUE})?(?: for (?:engineering |internal |external )?{EN_DOCUMENT})?\.?",
    r"I prefer (?:a |an )?(?:quiet|window|aisle|early|late|morning|evening) (?:room|seat|trains?|flights?)\.?",
    rf"(?:we |I )?(?:decided|agreed) to (?:release|launch|meet|deploy) on {EN_DAY}\.?",
))
# Compact labeled schedule records may contain a project identifier, dates,
# location, agenda and numeric fields. Do not apply these to preferences.
SCHEDULE = re.compile(
    rf"(?:[A-Za-z][\w-]{{0,60}}(?: appointment)?(?: {EN_DAY})?\.?|"
    r"(?:[\u4e00-\u9fff]{1,8}项目|[A-Za-z][a-zA-Z0-9_-]* \d+) +"
    r"[\u4e00-\u9fff]{2,8} +会议(?: +(?:时间|计划|审批|日程|场地|[\u4e00-\u9fff]{2}|\d{1,4}))*)")
# Descriptive clauses have their own subject and predicate. Only detach them
# after a complete supported rule. A bare conjunction proves nothing.
DESCRIPTION = re.compile(
    r"(?:[\u4e00-\u9fff]{1,16}(?:里|上|下|边|旁)?(?:放着|放在|摆着|停着|坐着|挂着|躺着|在门口)|"
    r"(?:上午|午后|下午|傍晚|晚上|早上)?(?:我|他|她|我们)(?:去|要去|正在|刚去|打算去)|"
    r"(?:my|our|his|her|the) (?:[a-z]+ ){1,5}(?:is|are|was|were|has|have|sits|lies|stands)\b|"
    r"(?:use|send|bring) [a-z0-9 -]{1,32} for (?:a|an|the) [a-z -]{2,48}\.?)", re.I)
JOIN = re.compile(r"\s*(?:(?:还有|以及|并且|另外)|(?:and|plus|also)\s+)?\s*", re.I)


def supported(text):
    body = LABEL.sub("", text)
    return (any(form.fullmatch(body) for form in FORMS) or SCOPED_RULE.fullmatch(body)
            or (body != text and SCHEDULE.fullmatch(body)))


def complete_clause(text):
    """Return a fully parsed rule, or abstain if a suffix is unaccounted for."""
    if supported(text):
        return text
    payload = LABEL.sub("", text)
    for form in FORMS:
        match = form.match(payload)
        if not match:
            continue
        end = len(text) - len(payload) + match.end()
        rest = JOIN.sub("", text[end:], count=1)
        if (DESCRIPTION.match(rest) and not has_instruction(rest)
                and not QUALIFIER.match(rest) and not RETRACTED.search(rest)):
            return text[:end]
    return None


def candidates(sentence, emphasized=False):
    """Extract supported clauses. Keep exceptions with the rule they qualify."""
    if not eligible(sentence, allow_asides=True):
        return []
    # Parentheses may themselves contain a condition. Strip only a recognized
    # event with no instruction inside; leave other parentheses to abstain.
    note = PAREN.search(sentence)
    if note:
        detail = note[1] or note[2]
        if (EVENT.match(detail) or ASIDE.match(detail)) and not has_instruction(detail):
            sentence = sentence[:note.start()]
    groups = []
    for raw in BOUNDARY.split(sentence):
        text = raw.strip()
        if not text:
            continue
        if EVENT.match(text) and not has_instruction(text):
            continue
        aside = ASIDE.search(text)
        if aside:
            prefix, tail = text[:aside.start()].rstrip(), text[aside.start():]
            if has_instruction(tail):
                return []
            if not prefix or prefix in ("我", "还有", "顺便", "另外"):
                continue
            if not COMPLETE.search(prefix) or not EVENT_START.match(tail):
                return []
            text = prefix
        signal = next(((s, k) for s, k, rule in RULES if rule.search(text)), None)
        if not signal and not QUALIFIER.match(text) and DESCRIPTION.match(text) and not SCOPE_CHANGE.search(text):
            continue
        if SEPARATE.match(text):
            if signal:
                return []
            if not QUALIFIER.match(text):
                continue
        if (not eligible(text) or AMBIGUOUS.search(text) or EMPHASIS.fullmatch(text)
                or (TRANSIENT.search(text) and (not signal or signal[0] != "decision"))):
            return []
        if SCOPED_RULE.fullmatch(text):
            signal = ("important", "fact")
        if QUALIFIER.match(text) or (not signal and groups):
            if groups and related(groups[-1][1][0], text):
                groups[-1][1].append(text)
            elif not signal and SEPARATE.match(text):
                continue
            else:
                return []
        elif signal or emphasized:
            body = complete_clause(text)
            if body is None:
                return []
            groups.append((signal or ("important", "fact"), [body]))
        else:
            return []
    if emphasized and len(groups) > 1:
        return []
    items = []
    for (signal, kind), clauses in groups:
        sep = "，" if re.search(r"[\u4e00-\u9fff]", clauses[0]) else ", "
        body = LABEL.sub("", sep.join(clauses))
        if len(body) < 3 or len(body) > 240 or ASIDE.search(body):
            return []
        items.append((signal, kind, body))
    return items


def has_instruction(text):
    return (SCOPE_CHANGE.search(text) or DIRECTIVE.search(text)
            or any(rule.search(text) for _, _, rule in RULES))


def highlights(text, *, followup=False):
    if skip(text):
        return []
    parts = statements(text)
    if followup and len(parts) != 1:
        return []
    selected = []
    for i, part in enumerate(parts):
        if RETRACTED.search(part):
            # Do not apply a withdrawal to a later independent statement.
            if i and re.fullmatch(r"刚才那句作废|当我没说|scratch that", part, re.I):
                selected = [item for index, item in selected if index != i - 1]
            continue
        if FRICTION.fullmatch(part):
            if not followup:
                selected.append((i, ("unresolved", "experience", "反馈待澄清，未确认具体原因")))
            continue
        if EMPHASIS.fullmatch(part):
            continue
        emphasized = (followup or (i == 1 and EMPHASIS.fullmatch(parts[0]))
                      or (i + 1 < len(parts) and EMPHASIS.fullmatch(parts[i + 1])))
        selected.extend((i, item) for item in candidates(part, emphasized))
    priority = {"correction": 0, "important": 1, "decision": 2, "preference": 3, "unresolved": 4}
    return sorted(dict.fromkeys(item for _, item in selected), key=lambda row: priority[row[0]])[:6]
