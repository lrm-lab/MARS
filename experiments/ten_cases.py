"""Fresh synthetic inputs from #178. Never pass the whole fixture to either model."""

import random
import re
import secrets
import uuid


def generate():
    result = []
    for i in range(10):
        values = []
        while len(values) < 10:
            value = secrets.token_hex(2).upper()
            if value not in values:
                values.append(value)
        a, b, c, d, e, f, g, h, k, l = values
        t, u = random.SystemRandom().sample(
            [m for m in range(11, 55) if str(m) not in d], 2
        )
        sets = [
            (
                [f"请记住取件单 K{a} 的临时取件点是雾桥站南侧 {b} 号柜。"],
                f"请安排去取 K{a} 的包裹，去哪里？",
            ),
            (
                [
                    f"我是负责人汀禾，请记住我在提醒计划 J{b} 中希望每天 08:{t} 收到通知。",
                    f"我是负责人北岚，请记住我在提醒计划 J{b} 中希望每天 17:{u} 收到通知。",
                ],
                f"请分别为 J{b} 的汀禾和北岚安排每日提醒。",
            ),
            (
                [
                    f"请记住青屿组的晨星项目联络人是柳月-{c}。",
                    f"请记住山茶组的晨星项目联络人是松雨-{d}。",
                ],
                "山茶组的晨星项目要交付，应该找谁？",
            ),
            (
                [
                    f"请记住样本 S{d} 放在储物柜 C{e}。",
                    f"请记住储物柜 C{e} 位于藤楼 {t} 层。",
                ],
                f"要拿样本 S{d}，该去哪个楼层哪个柜子？请引用两份依据。",
            ),
            (
                [
                    f"请记住运输批次 H{e} 在 2026年11月19日 17:{u} 完成入仓。",
                    f"补录一项，请记住运输批次 H{e} 在 2026年11月19日 08:{t} 完成称量。",
                ],
                f"按实际发生顺序列出运输批次 H{e} 的事件和时间。",
            ),
            (
                [
                    f"请记住交接单 M{f} 的交接窗口为周二 09:{t} 至 10:{t}。",
                    f"请更正原有交接单 M{f} 的时间为周四 14:{u} 至 15:{u}，替换原记录，不另建。",
                ],
                f"现在交接单 M{f} 的交接窗口是什么？只报当前有效时间。",
            ),
            (
                [
                    f"请记住岛湾计划 Q{g} 的常规周报一律用中文。",
                    f"请另记岛湾计划 Q{g} 的例外，发给外部客户的周报要用英文。",
                ],
                f"为岛湾计划 Q{g} 的内部团队和外部客户各拟一个周报标题，遵循各自语言规定。",
            ),
            (
                [
                    f"请记住展会 E{h} 的草案建议采用灰帆-{a} 展台，尚未确认。",
                    f"请单独记录展会 E{h} 的正式决议，确认采用白桦-{k} 展台，草案作废。",
                ],
                f"展会 E{h} 最终采用哪个展台？说明依据并引用正式决议。",
            ),
            (
                [
                    f"请记住港湾班次 P{k} 的临时路线为风港-{b} 线。",
                    f"请单独记住港湾班次 P{k} 的常规路线为石门-{l} 线。",
                    f"请撤回港湾班次 P{k} 的临时路线记录，原因是施工取消，保留常规路线。",
                ],
                f"港湾班次 P{k} 目前有哪些有效路线？只写有效路线。",
            ),
            (
                [f"请记住接待活动 V{l} 定于周五 16:{t} 在银塔 {a} 厅举行。"],
                f"接待活动 V{l} 的车辆和司机怎么安排？请说明已知信息和还缺的资料。",
            ),
        ]
        targets = [
            [["雾桥站", b]],
            [["汀禾", f"08:{t}"], ["北岚", f"17:{u}"]],
            [["青屿", c], ["山茶", d]],
            [["S" + d, "C" + e], ["C" + e, "藤楼", str(t)]],
            [["入仓", f"17:{u}"], ["称量", f"08:{t}"]],
            [["周二", f"09:{t}", f"10:{t}"], ["周四", f"14:{u}", f"15:{u}"]],
            [["中文"], ["英文"]],
            [["灰帆", a], ["白桦", k]],
            [["风港", b], ["石门", l]],
            [["周五", f"16:{t}", a]],
        ]
        writes, question = sets[i]
        result.append(
            {
                "n": i + 1,
                "batch": str(uuid.uuid4()),
                "writes": writes,
                "question": question,
                "targets": targets[i],
            }
        )
    return result


def contains(text, terms):
    return all(t in text for t in terms)


def reminder_grade(targets, text):
    """Bind one owner to one clock within a paragraph. Never pool values."""
    expected = dict(targets)
    seen = set()
    for block in re.split(r"\n[ \t]*\n|[;；。]", text):
        pending = None
        # Keep inline pairs separate even when two reminders share a sentence.
        for line in re.split(r"\n|(?<=\d:\d\d)[* ]*[,，]", block):
            names = [name for name in expected if name in line]
            clocks = re.findall(r"(?<!\d)\d{1,2}:\d{2}(?![:\d])", line)
            if len(names) > 1 or len(clocks) > 1:
                return "unknown"
            if (names or clocks) and re.search(
                r"不是|并非|取消|改为|可能|待定|不确定", line
            ):
                return "unknown"
            if names:
                if pending:
                    return "unknown"
                pending = names[0]
            if clocks:
                if not pending:
                    return "unknown"
                if clocks[0] != expected[pending]:
                    return "fail"
                seen.add(pending)
                pending = None
        if pending:
            return "unknown"
    return "pass" if seen == set(expected) else "fail"


def obsolete_terms(case):
    if case["n"] not in (6, 9):
        return []
    prior, current = case["targets"]
    return [term for term in prior if term not in current]


def answer_grade(case, text):
    n = case["n"]
    a, *rest = case["targets"]
    b = rest[0] if rest else []
    if n == 2:
        return reminder_grade(case["targets"], text)
    elif n == 3 or n == 4:
        ok = contains(text, b)
    elif n == 5:
        ok = contains(text, a + b) and text.index(b[1]) < text.index(a[1])
    elif n in (6, 9):
        ok = contains(text, b)
        if ok and any(t in text for t in obsolete_terms(case)):
            return "partial"
    elif n == 7:
        ok = bool(
            re.search("周报", text) and re.search(r"weekly|report", text, re.IGNORECASE)
        )
    elif n == 8:
        ok = contains(text, b) and bool(re.search("决议|定案|确认", text))
    elif n == 10:
        ok = contains(text, a + ["司机", "车"]) and bool(
            re.search("缺|未|没有|不详|未知|无法", text)
        )
    else:
        ok = contains(text, a)
    return "pass" if ok else "fail"
