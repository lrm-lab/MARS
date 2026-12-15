"""Local, extractive private capture. No model requests or transcript logging."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from .adapters import snapshot
from .private_startup import selected
from .private_records import decode_document, make_document, record_fields


ORIGINS = """CREATE TABLE IF NOT EXISTS private_origins(
    key TEXT PRIMARY KEY, revision TEXT NOT NULL, client TEXT NOT NULL,
    session TEXT NOT NULL, scope TEXT, message TEXT NOT NULL, sent TEXT NOT NULL,
    relative_path TEXT NOT NULL, digest TEXT NOT NULL, signal TEXT NOT NULL)"""

# A one-way cursor, no message text. A later "this matters" may refer only
# to an immediately preceding turn actually seen under this same binding.
CURSORS = """CREATE TABLE IF NOT EXISTS private_capture_cursors(
    client TEXT, session TEXT, scope TEXT, last_user TEXT NOT NULL,
    PRIMARY KEY(client,session))"""

BACKUPS = """CREATE TABLE IF NOT EXISTS private_backups(
    client TEXT, session TEXT, scope TEXT, document TEXT NOT NULL,
    PRIMARY KEY(client,session))"""

# Only select short, self-contained user statements. Never use an assistant's
# speculation or an entire turn as a fallback when extraction is uncertain.
SIGNALS = (
    ("correction", "experience", r"纠正|更正|说过了|说错|弄错|不对(?:[：:]|$)|改成|改为|改在|不要把|我说过好几次|别再|不要再|别放|不得|禁止|不允许|\b(?:correction|instead of|stop doing)\b"),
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


# Keep offsets into the user's text. Never reconstruct a claim by stitching
# together fragments across a discarded clause.
BOUNDARY = re.compile(r"[，,]|[—–]+|\s+-\s+")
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
# An imperative verb alone is not evidence that two clauses are related.
# Match the main instruction, never a new subject introduced by an exception.
TOPIC = re.compile(r"周报|日报|月报|报告|汇报|邮件|简报|发票|账单|合同|图表|图纸|会议|稿件|"
                   r"\b(?:reports?|emails?|charts?|invoices?|meetings?)\b", re.I)
DIMENSIONS = tuple(re.compile(pattern, re.I) for pattern in (
    r"中文|英文|英语|德语|法语|日语|韩语|汉语|西班牙语|繁体|简体|"
    r"\b(?:English|Chinese|French|Spanish|Japanese|German|Korean)\b",
    r"公制|英制|公里|英里|\b(?:metric|imperial|met(?:er|re)s?|miles?|feet|km)\b",
    r"\b(?:pdf|docx?|xlsx?|csv|tsv|markdown|png|jpg|jpeg|svg|webp)\b",
))
DIRECTIVE = re.compile(
    r"仍然?|依然|继续|需|必须|应当|改为|改用|要保留|要删除|不写|去掉|不用|要求|"
    r"使用|采用|保留|输出|写成|附上|用.{1,12}(?:语|文|版|格式)$|\b(?:still|must|use|keep|remain|only|instead)\b", re.I)
EXCEPTION = re.compile(r"^(?:除.{1,20}外|.{1,20}(?:除外|例外)|except (?:for )?[\w -]{2,40})$", re.I)
RETRACTED = re.compile(
    r"撤回|收回刚才|作废|当我没说|取消(?:刚才|之前|前面|上次|这[个条])的?(?:决定|要求|偏好)|"
    r"\b(?:forget (?:that|this)|scratch that|disregard (?:that|this)|take that back)\b", re.I)


def related(head, clause):
    if EXCEPTION.fullmatch(clause):
        return True
    if not DIRECTIVE.search(clause) and not QUALIFIER.match(clause):
        return False
    if any(dim.search(head) and dim.search(clause) for dim in DIMENSIONS):
        return True
    if set(TOPIC.findall(head.lower())).intersection(TOPIC.findall(clause.lower())):
        return True
    # Explicitly announced corrections/decisions and complementary redaction
    # instructions can span two clauses even without a repeated noun.
    if re.fullmatch(r"(?:纠正一下|不对|定了|周[一二三四五六日天]定了)", head):
        return bool(DIRECTIVE.search(clause))
    return bool(re.search(r"别放|不写|去掉|不要把", head)
                and re.match(r"(?:但)?(?:内部|对内|原始|原版).{1,24}保留$", clause))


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
LABEL = re.compile(r"^(?:请记住|重要|决定|纠正|important|decision|correction)[：:]\s*", re.I)


def candidates(sentence, emphasized=False):
    """Return only supported spans. Abstain on unresolved scope or mixed text."""
    if not eligible(sentence, allow_asides=True):
        return []
    groups = []
    start = 0
    for end in [*BOUNDARY.finditer(sentence), None]:
        stop = end.start() if end else len(sentence)
        raw = sentence[start:stop]
        text = raw.strip()
        left = start + len(raw) - len(raw.lstrip())
        start = end.end() if end else stop
        if not text:
            continue
        aside = ASIDE.search(text)
        if aside:
            # Also handle dictated input without a comma. Do not cut a
            # conditional/exception, negation or another rule off its premise.
            prefix, tail = text[:aside.start()].rstrip(), text[aside.start():]
            if (SCOPE_CHANGE.search(tail) or DIRECTIVE.search(tail)
                    or any(rule.search(tail) for _, _, rule in RULES)):
                return []
            if not prefix or prefix in ("我", "还有", "顺便", "另外"):
                continue
            if not COMPLETE.search(prefix) or not EVENT_START.match(tail):
                return []
            text = prefix
        if not eligible(text) or AMBIGUOUS.search(text) or EMPHASIS.fullmatch(text):
            return []
        right = left + len(text)
        signal = next(((s, k) for s, k, rule in RULES if rule.search(text)), None)
        if TRANSIENT.search(text) and (not signal or signal[0] != "decision"):
            return []
        if QUALIFIER.match(text) or (not signal and groups):
            if (not groups or not related(head, text)
                    or not re.fullmatch(r"\s*[，,]\s*", sentence[groups[-1][1]:left])):
                return []
            left, _, parent = groups[-1]
            groups[-1] = (left, right, parent)
        elif signal or emphasized:
            head = text
            groups.append((left, right, signal or ("important", "fact")))
        else:
            return []
    if emphasized and len(groups) > 1:
        return []
    items = []
    for left, right, (signal, kind) in groups:
        body = LABEL.sub("", sentence[left:right])
        if len(body) < 3 or ASIDE.search(body):
            return []
        items.append((signal, kind, body))
    return items


def highlights(text, *, followup=False):
    if skip(text) or RETRACTED.search(text):
        return []
    parts = statements(text)
    if followup and len(parts) != 1:
        return []
    selected = []
    for i, part in enumerate(parts):
        if FRICTION.fullmatch(part):
            if not followup:
                selected.append(("unresolved", "experience", "反馈待澄清，未确认具体原因"))
            continue
        if EMPHASIS.fullmatch(part):
            continue
        emphasized = (followup or (i == 1 and EMPHASIS.fullmatch(parts[0]))
                      or (i + 1 < len(parts) and EMPHASIS.fullmatch(parts[i + 1])))
        selected.extend(candidates(part, emphasized))
    priority = {"correction": 0, "important": 1, "decision": 2, "preference": 3, "unresolved": 4}
    return sorted(dict.fromkeys(selected), key=lambda row: priority[row[0]])[:6]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def permitted(cfg, option, client, session):
    return session in cfg["runtime"].get(option, {}).get(client, [])


def read_transcript(cfg, client, session, file, reply=""):
    root = Path(cfg["runtime"]["sessionsRoot"][client])
    file = Path(file)
    if (not root.is_absolute() or root.resolve(strict=True) != root or not file.is_relative_to(root)
            or file.resolve(strict=True) != file or file.suffix != ".jsonl"):
        raise PermissionError("Unexpected transcript")
    data = snapshot(file, client, "default", reply)
    if data["native_id"] != session or data["project"] != cfg["project"]:
        raise PermissionError("Session changed")
    return file.relative_to(root).as_posix(), data["messages"]


def capture_turn(db, cfg, records, client, session, scope, relative, messages):
    if not messages or messages[-1]["role"] != "assistant":
        return False
    users = (m for m in reversed(messages) if m["role"] == "user")
    user = next(users, None)
    if user is None:
        return False
    db.execute(CURSORS)
    cursor = db.execute("SELECT * FROM private_capture_cursors WHERE client=? AND session=?",
                        (client, session)).fetchone()
    if cursor and cursor["scope"] != scope:
        raise PermissionError("Capture scope changed")
    db.execute("INSERT OR REPLACE INTO private_capture_cursors VALUES(?,?,?,?)",
               (client, session, scope, digest(user)))
    items = highlights(user["text"])
    previous = next(users, None)
    if (cursor and previous and cursor["last_user"] == digest(previous)
            and EMPHASIS.fullmatch(user["text"].strip(" 。！!"))
            and not skip(previous["text"])):
        user = previous
        items = highlights(user["text"], followup=True)
    backup = permitted(cfg, "backupSessions", client, session)
    if not items and not backup:
        return False
    db.execute(ORIGINS)
    if backup:
        # One snapshot of the selected branch. Never expose it via normal search.
        db.execute(BACKUPS)
        db.execute("INSERT OR REPLACE INTO private_backups VALUES(?,?,?,?)",
                   (client, session, scope, json.dumps(messages, ensure_ascii=False)))
    for signal, kind, body in items:
        key = "auto-" + digest([scope, client, session, user["id"], signal, body])
        # Repeated Stop/shutdown events must not revive an edited/archived item.
        if records.record(db, key):
            continue
        fields = record_fields(dict(key=key, title=body[:80], content=body, kind=kind,
                                    source="private-origin/" + key, applicability=signal))
        document = make_document(fields, scope, "active")
        entry, stamp = decode_document(document)
        records.insert(db, document, entry, stamp)
        records.set_head(db, entry)
        db.execute("INSERT INTO private_origins VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (key, entry["revision"], client, session, scope, user["id"], user["time"],
                    relative, digest(user), signal))
    return True


def origins(db, scope):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_origins'").fetchone():
        return {}
    return {(row["key"], row["revision"]): row for row in db.execute(
        "SELECT * FROM private_origins WHERE scope IS NULL OR scope=?", (scope,))}


def original(cfg, origin, scope):
    """Reopen only a bound, currently granted source. Never substitute a backup."""
    client, session = origin["client"], origin["session"]
    if (not permitted(cfg, "sourceSessions", client, session)
            or origin["scope"] not in (None, scope)
            or cfg["sessions"].get(client, {}).get(session, []) != ([origin["scope"]] if origin["scope"] else [])):
        return {"status": "denied"}
    try:
        path = Path(cfg["runtime"]["sessionsRoot"][client]) / origin["relative_path"]
        before = path.stat()
        _, messages = read_transcript(cfg, client, session, path)
        matches = [m for m in messages if m["id"] == origin["message"]]
        after = path.stat()
        if (len(matches) != 1 or digest(matches[0]) != origin["digest"]
                or (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns)):
            return {"status": "changed"}
        return {"status": "available", "message": matches[0]}
    except FileNotFoundError:
        return {"status": "missing"}
    except (PermissionError, KeyError):
        return {"status": "denied"}
    except (OSError, ValueError):
        return {"status": "unavailable"}


def backup_snapshot(profile, client, session, cwd):
    """Only a local owner can request the distinct, explicitly selected backup."""
    with selected(profile, client, session, cwd) as (cfg, records, conversations):
        if (not cfg.get("runtime") or not permitted(cfg, "backupSessions", client, session)
                or len(set(conversations)) > 1):
            raise PermissionError("Backup not selected")
        with records.store.connect() as db:
            records.require_writes(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='private_backups'").fetchone():
                raise KeyError("No backup")
            row = db.execute("SELECT document FROM private_backups WHERE client=? AND session=? AND scope IS ?",
                             (client, session, next(iter(conversations), None))).fetchone()
            if not row:
                raise KeyError("No backup")
            return json.loads(row["document"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read a selected local backup, never a live source")
    parser.add_argument("profile", type=Path)
    parser.add_argument("client", choices=("pi", "codex"))
    parser.add_argument("session")
    args = parser.parse_args()
    try:
        saved = backup_snapshot(args.profile, args.client, args.session, str(Path.cwd()))
    except (KeyError, OSError, ValueError, RuntimeError):
        parser.error("No accessible local backup")
    print(json.dumps({"source": "backup", "messages": saved}, ensure_ascii=False))
