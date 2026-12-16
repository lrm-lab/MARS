# Cloud PostgreSQL validation · MARS 108

Run from the checkout containing this document. Use the isolated Linux dependencies and non-root PostgreSQL 16 environment in [README](README.md). Only generated data is supported. This experiment imports no live configuration, changes no application routes, and leaves the original experiment intact.

```bash
CPUS=0-3 PROBE_CPUS=0-3 bash experiments/cloud_pg/replay108.sh
```

The runner generates one temporary task 91 fixture per replay. Each arm starts with the same published IDs and bodies. To verify exported CSV/JSON independently, run `python3 experiments/cloud_pg/verify108.py DIRECTORY` after extracting the result bundle. It recomputes scheduled membership, throughput counts, timing and ranking metrics, and checks the migration assertions recorded in JSON. Only the full replay runs the real HTTP, SQL, dump and restore assertions.

### Publication semantics

`followup.py` runs eight ordered cases. A deterministic 409 must preserve the previous version and body. The fixture owner explicitly rechecks the recipient list and approves a fresh confirmation in these controls only. Confirmations bind the actual set at confirmation time. Removing and restoring the same member before confirmation produces the same set. No monotonic roster epoch exists in this experiment.

Each trial then starts 80 independent proposals at 50 ms spacing. A separate HTTP client submits confirmations at an absolute offset from each planned preview start. One control slot every 250 ms changes an App grant or reads a stable item, keeping slots fixed between engines. The active overlap is 44 requests/s. Ramps and drains remain in the data. A late preview postpones only its dependent confirmation. Both arrival lag and elapsed HTTP time are logged. P99 uses the nearest rank across attempts. Each cell reports 80 confirmations with no retries. The experiment checks all 80 current versions after each cell, then all 400 current versions and grant boundaries.

The short schedule uses 16 control slots during the four seconds of proposals, even when late confirmations land after the last slot. The long schedule continues control slots through the last confirmation. Four readers rotate. After eight changes the roster repeats. A 2 s offset with four changes/s deliberately tests that cycle. Compare each engine on the same schedule. Do not fit a probabilistic conflict model to a phase-locked trace. Repeats use SQLite, PG, PG, SQLite order per schedule.

### Search

The template suite has 20 topic families of five documents, nine labeled query types per topic and six empty controls. The natural suite has 20 hand-authored office records, 80 background rows, 30 labeled questions and two empty controls. Synthetic labels describe which document answers the question. The current policy is relevant to a bare policy query, while an obsolete cross-reference is a distractor. These samples cannot establish production relevance.

`chinese.py` compares the SQLite application, the previous PG adapter, tag-aware candidate retrieval without BM25, then with BM25. A single SQL snapshot computes document frequencies and aggregate lengths for the published group and returns matching documents to Python. BM25 uses overlapping trigrams, field weights 5/1/2 and k1=1.2, b=0.75. Strict results precede relaxed matches, exact title priority precedes score, and timestamps break ties. Identical timestamps, non-ASCII case folding, long snippets and Unicode normalization require separate tests. Short terms use literal matching. Results are collected in pages of three with deduplication assertions. No relevance weights are fitted. Aggregate scans and Python ranking need scale work. Tags are populated offline. This probe does not add a user-facing tag API.

### Import validation

`migration.py` instruments a new PG database while synthetic SQLite writers are stopped. A prior inventory supplies tombstones. A published deletion cascades its old snapshots. A private create receipt retains its original row via foreign key. One unreferenced private entry is deleted separately. Source mappings are reconstructed inside the importer for one owner by recomputing each candidate binding and remain invisible to the App. Existing SQLite snapshots preserve original change times and JSON. Later PG updates use the task 107 archive trigger. The two history stores have no unified history API. The preexisting publication confirmation for old SQLite versions cannot be reconstructed from the snapshot.

Fresh import digests cover mapped rows, including create receipts, grants, revisions and source bindings. Seven reversible mismatch controls check the validator. After revision five and an offline PG deletion, a new pg_restore target is checked by hash, current provenance, denied reads and stale references. Tests assume a fresh target and closed writes. This is not an incremental sync, a complete schema port, a generic deletion API or approval for a live cutover. Retain the original database until every identity, visibility, reader, deletion and replay contract is covered.
