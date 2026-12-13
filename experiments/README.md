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
