"""Offline experiment, not a service entrypoint. Python 3.12, igraph 0.11.8.

Pass one authorized history strictly before the question, in chronological
order, and (word, POS) pairs from jieba.posseg 0.42.1. Only local row
indices are returned. Weights and proxy signals are experimental.
"""
from collections import Counter, defaultdict
from itertools import combinations
from math import log, sqrt
import random
import igraph as ig

WEIGHTS = dict(vector=40, bm=25, entity=12, community=6, label=7, graph=10)


def top(scores):
    return sorted((i for i in range(len(scores)) if scores[i] > 0),
                  key=lambda i: (-scores[i], i))[:30]


def fuse(lanes, weights):
    votes = Counter()
    for lane, weight in weights.items():
        for rank, i in enumerate(lanes[lane][:30]):
            votes[i] += weight / (12 + rank)
    return sorted(votes, key=lambda i: (-votes[i], i))


def clusters(keys):
    """Weighted noun co-occurrence network, clustered within this history."""
    nodes = {k: i for i, k in enumerate(sorted(set().union(*keys)))}
    edges = Counter(pair for row in keys for pair in
                    combinations(sorted(nodes[k] for k in row), 2))
    if not edges:
        return nodes
    ig.set_random_number_generator(random.Random(73))
    try:
        net = ig.Graph(n=len(nodes), edges=list(edges))
        groups = net.community_multilevel(weights=list(edges.values())).membership
    finally:
        ig.set_random_number_generator(None)
    return {k: groups[i] for k, i in nodes.items()}


def signals(history, question, tagged, lexical, vector, *, probes=None):
    """Rows are (turn, speaker, text). Ranking inputs must be deduplicated."""
    n = len(history)
    for lane in (lexical, vector):
        if len(set(lane)) != len(lane) or any(not 0 <= i < n for i in lane):
            raise ValueError("invalid row in ranking")
    docs = [tagged[text] for _, _, text in history]
    query = {w for w, _ in tagged[question]}
    df = Counter(w for doc in docs for w in set(t[0] for t in doc))
    idf = {w: log((n+1)/count) for w, count in df.items()}

    def strongest(words, count):
        return sorted(set(words), key=lambda w: (-idf[w], w))[:count]

    # Proper and common nouns are proxies for entity mentions. Match the
    # entire noun against the query even when its segmentation differs.
    nouns = [strongest((w for w, pos in doc if pos.startswith(("n","eng"))), 10)
             for doc in docs]
    folded = question.casefold()
    mentioned = {w for row in nouns for w in row if w in folded}
    entities = [sum(idf[w] for w in row if w in mentioned)/sqrt(1+len(row))
                for row in nouns]
    labels = [strongest((w for w, pos in doc if pos.startswith(("n","v","a","eng"))), 4)
              for doc in docs]
    tags = [sum(idf[w] for w in row if w in query) for row in labels]

    repeated = [[w for w in row if 2 <= df[w] <= max(3,.12*n)] for row in nouns]
    group = clusters(repeated)
    signal = Counter()
    for word in sorted(mentioned):
        if word in group:
            signal[group[word]] += idf[word]
    topics = [sum(signal[group[w]] for w in row)/sqrt(1+len(row)) for row in repeated]

    # One expansion from query-matched messages through shared nouns,
    # speaker and adjacent dialogue. This lane uses no other ranking.
    links = defaultdict(list)
    for i, (_, speaker, _) in enumerate(history):
        links[("speaker", speaker)].append(i)
        for word in repeated[i]:
            links[word].append(i)
    anchors = [sum(idf[w] for w in sorted(query & {k for k,_ in doc}))
               / sqrt(1+len(doc)) for doc in docs]
    walk = [0.0]*n
    edges = {kind: [0.0]*n for kind in ("term", "speaker", "adjacent")}
    for i in top(anchors)[:10]:
        for key in [*repeated[i], ("speaker",history[i][1])]:
            for j in links[key]:
                if i != j:
                    mass = anchors[i] / ((len(repeated[i])+1)*(len(links[key])-1))
                    walk[j] += mass
                    edges["speaker" if isinstance(key,tuple) else "term"][j] += mass
        for j in range(max(0,i-3), min(n,i+4)):
            if i != j:
                scale = .32 if history[j][1] == history[i][1] else .18
                mass = anchors[i]*scale/abs(i-j)
                walk[j] += mass
                edges["adjacent"][j] += mass
    if probes is not None:
        for name, values in edges.items():
            probes["only_"+name] = top(values)
            probes["without_"+name] = top([sum(v[j] for k,v in edges.items() if k!=name)
                                           for j in range(n)])
    return dict(vector=vector[:30], bm=lexical[:30], entity=top(entities),
                community=top(topics), label=top(tags), graph=top(walk))


def ablate(lanes):
    """Removal is at score level, not removal of a shared feature index."""
    plans = {"two": ("vector","bm"), "six": tuple(WEIGHTS)}
    for key in WEIGHTS:
        plans["no_"+key] = tuple(k for k in WEIGHTS if k != key)
    return {name:fuse(lanes, {k:WEIGHTS[k] for k in keys}) for name,keys in plans.items()}


def diagnose(lanes, probes):
    """Post-hoc controls. Keep the graph vote weight and replace its edge set."""
    result = {k:fuse({**lanes,"graph":v}, WEIGHTS) for k,v in probes.items()}
    for name, group in (("trio", ("vector","bm","graph")),
                        ("fast", ("vector","bm","entity"))):
        result[name] = fuse(lanes, {k:WEIGHTS[k] for k in group})
    return result
