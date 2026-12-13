"""Constrained evidence selection within one existing rerank pool.

Positions are indices in fused order, not database IDs. Use turn numbers
within a single conversation, or pass per-row conversation keys.
No answer, annotated support or model calls.
"""
from collections import Counter
from math import log


def _neighbors(i, j, turns, groups):
    if groups is not None and (groups[i] is None or groups[i] != groups[j]):
        return False
    return abs(turns[i] - turns[j]) <= 3


def pack(selected, turns, terms, query, *, facets=True, temporal=True, groups=None):
    """Keep the first eight, greedily fill the last two. Keep presentation stable."""
    n = len(turns)
    if (n != len(terms) or (groups is not None and len(groups) != n)
            or len(set(selected)) != len(selected)
            or any(not 0 <= i < n for i in selected)):
        raise ValueError("Invalid ranking or history")
    if len(selected) != 10 or not (facets or temporal):
        return list(selected)
    # r_i is bounded rank relevance plus a bonus for retaining the model's pick.
    prior = [12 / (12 + i) for i in range(n)]
    value = [.45 * p + .24 * (i in selected) for i, p in enumerate(prior)]
    features = [dict() for _ in turns]
    if facets:
        matches = [sorted(set(query).intersection(doc)) for doc in terms]
        counts = Counter(w for doc in matches for w in doc)
        idf = {w: log((1+n) / c) for w, c in counts.items()}
        scale = max((sum(idf[w] for w in doc) for doc in matches), default=0) or 1
        for i, doc in enumerate(matches):
            features[i].update({("q", w): .55 * idf[w] / scale for w in doc})
    if temporal:
        # A record represents nearby candidate turns with distance decay.
        windows = [{("t", j): prior[j] / (1 + abs(t-u))
                    for j, u in enumerate(turns) if _neighbors(i, j, turns, groups)}
                   for i, t in enumerate(turns)]
        scale = max(sum(row.values()) for row in windows) or 1
        for i, row in enumerate(windows):
            features[i].update({key: .45 * v / scale for key, v in row.items()})

    covered = {}

    def add(i):
        for key, v in features[i].items():
            covered[key] = max(v, covered.get(key, 0))

    def marginal(i):
        return value[i] + sum(max(v - covered.get(key, 0), 0)
                              for key, v in features[i].items())

    chosen = list(selected[:8])
    for i in chosen:
        add(i)
    for _ in range(2):
        best = max((i for i in range(n) if i not in chosen), key=marginal)
        chosen.append(best)
        add(best)
    return [i for i in selected if i in chosen] + [i for i in chosen if i not in selected]


def guarded(selected, turns, terms, query, *, groups=None):
    """Accept only a single substitution that adds query words without losing any.

    A removed turn must also have a surviving neighbor. This protects isolated
    context heuristically, not the truth or completeness of its facts.
    """
    proposal = pack(selected, turns, terms, query, groups=groups)
    dropped = set(selected) - set(proposal)
    if len(dropped) != 1:
        return list(selected)
    old, = dropped
    if not any(_neighbors(old, i, turns, groups) for i in selected if i != old):
        return list(selected)

    def covered(indices):
        return set(query).intersection(w for i in indices for w in terms[i])

    return proposal if covered(selected) < covered(proposal) else list(selected)
