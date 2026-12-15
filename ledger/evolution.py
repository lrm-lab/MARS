"""Project decisions onto individual claims, never entire documents."""
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter


def replacement(pair):
    if pair["resolution"] == "newer_current":
        return pair["older"], pair["newer"]
    if pair["resolution"] == "older_current":
        return pair["newer"], pair["older"]
    return None


def project(pairs, *, checking=None):
    # Nodes identify a particular occurrence, not just its value. A real A → B → A
    # change has three distinct occurrences and must remain reviewable.
    graph = defaultdict(set)
    edges = defaultdict(list)
    separated = set()
    for pair in pairs:
        if pair["resolution"] == "separate_contexts":
            separated.add(frozenset(pair[side]["run_id"] for side in ("older", "newer")))
        change = replacement(pair)
        if change:
            old, new = (side["run_id"] for side in change)
            graph[old].add(new)
            edges[old, new].append(pair)

    # Databases created before cycle checks may already contain loops. Reopen
    # their edges in the read projection; keep the stored decisions for repair.
    while graph:
        try:
            order = TopologicalSorter()
            for old, successors in graph.items():
                for new in successors:
                    order.add(new, old)
            order.prepare()
            break
        except CycleError as error:
            path = error.args[1]
            for old, new in zip(path, path[1:]):
                for pair in edges[old, new]:
                    if pair["id"] == checking:
                        raise ValueError("此判断会形成循环替代，请先撤销冲突的判断。")
                    pair.update(resolution="open", cycle=True)
                graph[old].remove(new)

    historical = {key for key, successors in graph.items() if successors}
    # A historical record is evidence, not a fresh challenge to every new
    # claim. Keep direct reviews so they can be inspected or undone.
    visible = []
    disputed = set()
    for pair in pairs:
        nodes = {pair[side]["run_id"] for side in ("older", "newer")}
        if pair["resolution"] == "open":
            if (nodes & historical or frozenset(nodes) in separated) and not pair.get("cycle"):
                continue
            disputed.update(nodes)
        visible.append(pair)
    for pair in visible:
        for side in ("older", "newer"):
            part = pair[side]
            key = part["run_id"]
            part["status"] = "historical" if key in historical else "disputed" if key in disputed else "current"
    return sorted(visible, key=lambda row: row["resolution"] != "open")


def claim_states(claims, conflicts):
    statuses = {pair[side]["run_id"]: pair[side]["status"]
                for pair in conflicts for side in ("older", "newer")}
    by_entry = defaultdict(list)
    seen = set()
    for claim in claims:
        key = claim["claim_id"]
        if key not in seen:
            seen.add(key)
            by_entry[claim["entry"]].append({**claim, "status": statuses.get(claim["run_id"], "current")})
    return by_entry


def active_body(facts, fallback):
    lines = []
    for claim in facts:
        if claim["status"] == "historical" or not claim["quote"]:
            continue
        prefix = "待核对 · " if claim["status"] == "disputed" else ""
        scope = f"（{claim['scope']}）" if claim["scope"] else ""
        lines.append(f"{prefix}{claim['entity']} · {claim['property']}{scope} = {claim['value']}")
    if lines:
        return " · ".join(dict.fromkeys(lines))
    return "" if any(f["status"] == "historical" for f in facts) else fallback
