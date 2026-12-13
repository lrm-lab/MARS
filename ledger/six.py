"""Six-way candidate selection for the local, single-user deep search."""
from functools import lru_cache

from . import deep, fusion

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
            WHERE e.space=? AND (?='' OR e.collection=?) AND (?='' OR e.source=?)
              AND (t.state IS NULL OR t.state!='dismissed')
              AND NOT EXISTS (SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id)
            ORDER BY e.updated_at DESC, e.id LIMIT ?""",
            (space, collection, collection, source, source, WINDOW))
        items = {r["id"]: store.unpack(r) for r in rows}
    items.update((m["id"], m) for m in base)
    return list(items.values())


def candidates(store, space, collection, source, question, vector, lexical, base):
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
    ranked = fusion.fuse(lanes, fusion.WEIGHTS)
    return [records[i] for i in ranked[:len(base)]], {k: len(v) for k, v in lanes.items()}
