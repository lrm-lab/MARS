"""Literal keyword retrieval over a single authorized snapshot (cloud experiment 108)."""
from heapq import nlargest
from itertools import chain
from math import log

from .store import keyword_terms, matching_excerpt


def hits(store, db, query, where, args, count, offset, relaxed, exclude_strict):
    strict = keyword_terms(query)
    parts = [p for p in keyword_terms(query, True) if len(p) >= 3] if relaxed else strict
    if not parts:
        return []

    # Compute corpus statistics *after* the publication, lease and space filters.
    # Literal strpos keeps %, _, quotes and one-character CJK terms searchable.
    filters = []
    values = []
    labels = {}
    for term in dict.fromkeys(strict + parts):
        label = "t" + str(len(labels))
        labels[term] = label
        filters.append(f"(strpos(lower(title),lower(?))>0 OR strpos(lower(body),lower(?))>0 "
                       f"OR strpos(lower(labels),lower(?))>0) AS {label}")
        values.extend([term] * 3)
    exact = " AND ".join(labels[p] for p in strict) or "TRUE"
    match = " OR ".join(labels[p] for p in parts) if relaxed else exact
    if exclude_strict:
        match = f"({match}) AND NOT ({exact})"
    ranked = [p for p in parts if len(p) >= 3]
    df = "".join(f", count(*) FILTER (WHERE {labels[p]}) AS df_{labels[p]}" for p in ranked)
    candidates = f"""
        WITH visible AS (
            SELECT e.id,e.title,e.body,e.updated_at,
                (SELECT coalesce(string_agg(value,' '),'') FROM json_array_elements_text(e.tags::json)) AS labels
            FROM entries e WHERE {' AND '.join(where)}
        ), docs AS (
            SELECT *, {', '.join(filters)} FROM visible
        ), stats AS (
            SELECT count(*) AS n, count(*) FILTER (WHERE {exact}) AS strict_count,
                avg(greatest(length(title)-2,0)+greatest(length(body)-2,0)+greatest(length(labels)-2,0)) AS avg_len
                {df} FROM docs
        ) SELECT id,title,body,labels,updated_at,stats.* FROM docs CROSS JOIN stats
            WHERE {match} ORDER BY id"""

    def score(doc):
        avg = float(doc["avg_len"]) or 1
        fields = [doc[k].lower() for k in ("title", "body", "labels")]
        size = sum(max(0, len(f) - 2) for f in fields)
        value = 0
        for term in ranked:
            word = term.lower()
            # FTS5 trigram phrase occurrences may overlap.
            freq = 0
            for field, weight in zip(fields, (5, 1, 2)):
                pos = field.find(word)
                while pos >= 0:
                    freq += weight
                    pos = field.find(word, pos + 1)
            df = doc["df_" + labels[term]]
            idf = max(1e-6, log((doc["n"] - df + .5) / (df + .5)))
            value += idf * 2.2 * freq / (freq + 1.2 * (.25 + .75 * size / avg))
        return query.lower() in fields[0], value, doc["updated_at"]

    # Stream bodies in bounded batches. Only scores and IDs survive a batch.
    with db.stream(candidates, [*args, *values]) as rows:
        rows = iter(rows)
        first = next(rows, None)
        if first is None:
            return []
        if exclude_strict:
            offset = max(0, offset - first["strict_count"])
        scores = ((score(doc), doc["id"]) for doc in chain([first], rows))
        page = nlargest(offset + count, scores, key=lambda pair: pair[0])[offset:]
    if not page:
        return []
    rows = db.execute("""SELECT e.*,
        (SELECT state FROM topic_reviews WHERE topic=e.id) AS topic_state,
        (SELECT count(*) FROM topic_sources WHERE topic=e.id) AS topic_source_count
        FROM entries e WHERE e.id=ANY(?)""", ([key for _, key in page],))
    items = {r["id"]: store.unpack(r) for r in rows}
    output = []
    for _, key in page:
        item = items[key]
        body = item.pop("body")
        item["excerpt"] = matching_excerpt(body, parts)[1] or body[:350]
        if relaxed:
            item["relaxed"] = True
        output.append(item)
    return output
