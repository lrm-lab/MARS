# MARS cloud database experiment · task 107

This disposable experiment runs the task 91 workload against two HTTP implementations at MARS base `9f1d8895b77e42741bd4e37cea110d430ddf21ff`. It has no application import path, production deployment, or persistent database service. Local private memory stays on SQLite.

## Replay on an isolated Linux host

Use a non-root user, Python 3.12 with SQLite FTS5 trigram and an installation of PostgreSQL 16 including pg_trgm, initdb, pg_ctl, pg_dump, createdb and pg_restore. Use a clean environment without PostgreSQL client settings. Run from the repository root. The host needs a C.UTF-8 locale, loopback HTTP, Unix sockets, a writable temporary directory and taskset. The shell script prints a new temporary output path. Select four available CPU IDs.

```bash
set -eu
python3 -m venv .venv-107
. .venv-107/bin/activate
python3 -m pip install -r experiments/cloud_pg/requirements.txt
export PATH="$(pg_config --bindir):$PATH"
CPUS=0-3 PROBE_CPUS=0-3 bash experiments/cloud_pg/replay.sh
```

Use only generated data. The script owns a fresh temporary PostgreSQL cluster for each PG arm, disables TCP, and shuts it down on exit. The HTTP identity provider and model are local fixtures. Never supply production files or an existing catalog. Use a new output directory per run. The SHA of seed.json must match within a pair. Fresh replays have new IDs and timestamps.

To verify exported CSV/JSON without a database or dependencies, run `python3 experiments/cloud_pg/check.py RESULTS_DIRECTORY`. The checker recomputes operation counts, percentiles, failures and migration/recovery assertions from the exported measurements. Replaying the live integrity assertions needs the databases created by the full runner.

## What the harness measures

- `bench.py` is byte-identical to task 91, SHA-256 `830ca8177cdda2e606e85656dac99bb60f7b75d6df71766743436b461ec533b2`. Import it via `run.py`. Its old standalone entry point names the historical baseline. Each arm uses one copy of a synthetic snapshot, four spaces of each kind under the same synthetic owner, 404 private rows and 400 publications. SQLite uses the current application. PG imports only mapped fields for this fixture. The original SQLite server idles during PG requests.
- The four timed processes run sequentially in SQLite, PG, PG, SQLite order. Each runs one-group, four-group and four-group ACL churn at 1, 4, 8, 16 closed-loop workers. Each wave plans 80 cycles of 20 calls. The first two modes mix eight searches, eight reads, a grant, a revoke, a preview and a confirm. ACL churn mixes two searches, two reads, eight grants and eight revokes. A failed preview skips its confirmation. HTTP 0 means no response. Count 409 separately as a failed confirmation that requires renewed approval. No automatic confirmation retries.
- The timer covers HTTP, identity, application, database calls and local scheduling. `ok_s` counts all HTTP 200s. Latencies include every attempt. `cpu_cores` and `peak_KiB` cover only Python. PG bytes use pg_database_size, SQLite bytes include files under the catalog. The SQLite lock meter measures BEGIN IMMEDIATE. PG's space meter measures an owner lookup with FOR UPDATE including the socket round trip. These resource and wait fields are unsuitable for direct cost ratios.
- `--probes` measures one warmed ID read inside an open transaction on each engine, then controls IDs, text, timestamps and revisions for 14 Chinese queries. Use p-sqlite and p-postgres to compare ranking. Post-load search snapshots can differ after concurrent confirmations. `model.py` separately runs the task 91 SQLite keyword and simulated six-signal/CES workload. No real model or inference latency is measured.
- `--rehearse` exercises a clean migration, writes, pg_dump/restore and offline replay into a fresh SQLite copy. The reverse test covers current and previous published bodies, IDs, bindings, revisions, update timestamps, original hashes, FTS and a durable App grant change. The synthetic dataset starts at revision one with no prior history. Internal SQLite version change times are regenerated. The temporary signing key rotates on restore, so stale previews must be renewed.

## Scope and cutover limits

The PG adapter provides only owner publishing, app_agent grant/revoke, and App listing, search and detail. It serializes the group roster and publication on the same target row, binds confirmations to the audience and source stamp, preserves old revisions through a trigger and rechecks access and revision after reading. It uses literal LIKE with pg_trgm indexes and a recency tie-break. SQLite uses the application's FTS5 and BM25 ranking. The adapter omits the full store, user/agent collaborator roles, live channel roster, team mirror, conflicts, knowledge, tags and embedding pipeline. It assumes a fixed synthetic owner and immutable sources. It cannot replace the production HTTP handler. No measured speed ratio isolates the database engine.

Before a real migration, inventory every table and role, implement all missing authorization and visibility checks, and compare fixed publication IDs, binding, version history, bodies, provenance and reader sets. Stop writers and background jobs, drain requests, take a WAL-aware SQLite backup of every space and catalog at a common boundary, and keep the source frozen. Verify counts, digests, denied reads, Chinese ranking and restore before resuming writes. Before the first new write, revert to that frozen snapshot. After new writes, stop again and replay every committed change including revocations and deletions into a fresh copy with checks. Keep writes stopped if the replay is incomplete. A stale snapshot can restore a revoked grant.
