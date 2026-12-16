"""Six-way candidate selection for one isolated search corpus."""
from collections import Counter
from functools import lru_cache

from . import deep, evidence_pack, fusion

WINDOW = 512


@lru_cache(maxsize=1)
def tokenizer():
    # The basic application and original deep search need neither package.
    import igraph  # noqa: F401
    import jieba.posseg as pos
    return pos.cut


def history(store, space, collection, source, base):
    # Retain the two original lanes even when a hit predates the recent window.
    # Only bounded excerpts enter the scorer. No persistent secondary index.
    with store.connect() as db:
        rows = db.execute("""
            SELECT e.id, e.title, e.collection, e.source, e.space, e.tags, e.project,
                   e.origin, e.origin_message, e.kind, e.pinned, e.created_at, e.updated_at,
                   e.native_id, e.revision,
                   CASE WHEN e.collection='threads' THEN coalesce(
                       (SELECT substr(m.text,1,850) FROM messages m
                        WHERE m.thread=e.id ORDER BY ordinal LIMIT 1),'')
                   ELSE substr(e.body,1,850) END AS excerpt,
                   t.state AS topic_state,
                   (SELECT count(*) FROM topic_sources s WHERE s.topic=e.id) AS topic_source_count
            FROM entries e LEFT JOIN topic_reviews t ON t.topic=e.id
            WHERE e.collection!='withdrawn' AND e.space=? AND (?='' OR e.collection=?) AND (?='' OR e.source=?)
              AND (t.state IS NULL OR t.state!='dismissed')
              AND NOT EXISTS (SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id)
            ORDER BY e.updated_at DESC, e.id LIMIT ?""",
            (space, collection, collection, source, source, WINDOW))
        items = {r["id"]: store.unpack(r) for r in rows}
    items.update((m["id"], m) for m in base)
    return list(items.values())


class Complement:
    """Request-local features in the same order as the fused candidate pool."""

    def __init__(self, *, documents=False):
        self.documents = documents
        self.status = "insufficient"

    def prepare(self, pool, chats, rows, question, tagged):
        # Count turns before truncating to the pool. Never treat fused rank,
        # storage order or separate channels as chronological neighbors.
        offsets = Counter()
        turns = []
        for chat in chats:
            turns.append(offsets[chat])
            offsets[chat] += 1
        self.turns = [turns[i] for i in pool]
        self.groups = [chats[i] for i in pool]
        self.terms = [[w for w, _ in tagged[rows[i][2]]] for i in pool]
        self.query = [w for w, _ in tagged[question]]

    def refine(self, selected):
        if len(selected) != 10:
            return selected
        if self.documents:
            # Published conclusions have no trusted conversation/turn metadata.
            # Use facet coverage only. Do not invent temporal neighbors.
            proposal = evidence_pack.pack(selected, self.turns, self.terms, self.query, temporal=False)
            def covered(indices):
                return set(self.query).intersection(w for i in indices for w in self.terms[i])
            if len(set(selected) - set(proposal)) == 1 and covered(selected) < covered(proposal):
                self.status = "replaced"
                return proposal
            self.status = "retained"
            return selected
        if not any(self.groups[i] is not None for i in selected[8:]):
            self.status = "no_context"
            return selected
        result = evidence_pack.guarded(selected, self.turns, self.terms, self.query, groups=self.groups)
        self.status = "replaced" if result != selected else "retained"
        return result


def candidates(store, space, collection, source, question, vector, lexical, base, *, complement=None):
    cut = tokenizer()
    records = history(store, space, collection, source, base)
    events = {m["id"]: deep.metadata(m) for m in records if m["collection"] == "memories"}

    def order(m):
        event = events.get(m["id"])
        return (not event, event[2] if event else m["created_at"], m["id"])

    records.sort(key=order)
    rows, chats = [], []
    for i, m in enumerate(records):
        event = events.get(m["id"])
        chat = (m["source"], m["project"], event[1]) if event else None
        speaker = (chat, event[0]) if event else i
        text = m["excerpt"][:850]
        if not event:
            text = m["title"] + " " + text
        rows.append((i, speaker, text))
        chats.append(chat)
    tagged = {s: [(w.word.lower(), w.flag) for w in cut(s)
                  if len(w.word) > 1 and w.word.lower() != "bot"]
              for s in dict.fromkeys([question] + [t for _, _, t in rows])}
    index = {m["id"]: i for i, m in enumerate(records)}
    lanes = fusion.signals(rows, question, tagged, [index[m["id"]] for m in lexical],
                           [index[m["id"]] for m in vector], conversations=chats)
    ranked = fusion.fuse(lanes, fusion.WEIGHTS)[:len(base)]
    if complement is not None:
        complement.prepare(ranked, chats, rows, question, tagged)
    return [records[i] for i in ranked], {k: len(v) for k, v in lanes.items()}
