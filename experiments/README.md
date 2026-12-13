# Offline chat retrieval ablation

This directory contains offline ablations. The optional local deep6 mode shares
the scorer in ledger/fusion.py. The experiments do not call the service.

Use Python 3.12 with `igraph==0.11.8` and `jieba==0.42.1`. From the repository
root run `python -m unittest experiments.test_chat_fusion`.

Pass a single authorized, chronological history containing only records available
at query time. Both rankings consist of local zero-based row positions in the same
history. Never pool permission scopes. For example:

```python
import jieba.posseg as pos
from experiments.chat_fusion import signals, ablate, diagnose

history = [(1, "A", "供应商确认发货"), (2, "B", "明天到货"), (3, "A", "补录运单")]
question = "供应商什么时候到货？"
texts = [text for _, _, text in history] + [question]
tagged = {s: [(w.word.lower(), w.flag) for w in pos.cut(s)
              if len(w.word) > 1 and w.word.lower() != "bot"] for s in texts}
probes = {}
lanes = signals(history, question, tagged, lexical=[0, 1], vector=[1, 0], probes=probes)
rankings = ablate(lanes)
print(rankings["six"][:10], rankings["no_graph"][:10])
print(diagnose(lanes, probes)["trio"][:10])
```

Six ranks vote with weights of 40 for supplied semantic search, 25 for
supplied full-text search, 12 for noun matches, 6 for noun communities, 7 for
automatic labels and 10 for graph expansion. Each vote is divided by 12 plus
the zero-based rank within that lane, capped at 30 rows per lane. A row absent
from a lane gets zero from that lane. A tie favors the earlier input position.
The two-lane control keeps the semantic and full-text weights. Each leave-one-out
control removes only that vote. Shared feature extraction stays in place.

The entity proxy matches nouns and Latin tokens. It does not resolve aliases.
Communities are Louvain groups on a weighted co-occurrence graph of repeated
nouns. Labels use up to four high-IDF terms per record. The graph lane spreads
weight from query-matching messages to messages with shared nouns or speakers
and to their three nearest neighbors on either side. The diagnostic runs isolate
or remove each type of edge. These are heuristic approximations inspired by
[Nowledge Mem's public design](https://mem.nowledge.co/docs/concepts/search-architecture).
The weights and features are experimental. Do not interpret scores as a benchmark
of that product. Run offline in a single process because igraph's RNG is global.

## Constrained evidence selection

`evidence_pack.pack` tests a second stage after the joint ranker. Pass ten
distinct positions from the ranker, one chronological **turn number** per
candidate in fused rank order, token lists in that same order and query terms.
Use one conversation and one authorized cutoff. Incomplete selections pass
through. The function makes no model calls. The local ces mode applies the guard with conversation keys and turn offsets.
The deep6 API remains a control. See the [bilingual preprint](../papers/ces/README.md).

Freeze the first eight positions. Greedily add two records that maximize a
modular relevance prior plus two maximum-coverage terms. Relevance uses
0.45 times 12/(12 + fused rank), plus 0.24 for a model-selected record.
One feature per matching query word uses inverse candidate frequency and
weight 0.55. One per candidate turn uses reciprocal turn distance through
three turns and the represented turn's rank prior, weight 0.45. Normalize
each family by its largest per-record mass before selection. Each feature
counts only its largest contribution across selected records. This gives a
monotone submodular objective. Word overlap and neighboring turns are proxies
for evidence. Objective improvements do not guarantee correct answers.

Turn off either family with `facets=False` or `temporal=False`. Turning both
off preserves the original ranking. `guarded` only accepts a single swap
when the replaced turn has a retained neighbor and the new set covers a
strict superset of query terms. Run `python -m unittest experiments.test_evidence_pack`.

Related work includes [budgeted submodular selection](https://arxiv.org/abs/2607.00725),
[MemCompile](https://arxiv.org/abs/2610.23313), and
[EviCover](https://arxiv.org/abs/2611.10170). We use a training-free heuristic
and do not reproduce their implementations or results.
