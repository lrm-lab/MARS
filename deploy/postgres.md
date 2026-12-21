# PostgreSQL for the hosted service

SQLite remains the default. Workstation stores, the standalone scoped command and
registration keep their existing storage. Only the hosted container accepts
`MARS_STORAGE=postgres`. It uses the same signed identity checks, API routes,
audience confirmation, version snapshots and publication references as SQLite.
This option grants no additional API, Agent, model or device access.

## Database and process

Use one dedicated UTF-8 PostgreSQL 18 database and a dedicated login with
CONNECT and CREATE on that database and ownership of the schemas it creates.
No extensions, superuser, role administration or database creation privileges
are needed by the application. Use a direct connection with normal session
semantics. The process holds a shared maintenance lock in each pooled session.
Use one application replica. Budget 1–12 pool connections, one short connection
per health check and spare capacity for maintenance. A limit of 16 sessions is
a starting point for one replica. The pool waits 5 seconds for checkout, with
5 seconds for connection and lock timeouts and 30 seconds per statement.

The operator mounts one libpq connection file, readable by UID 10001, as
`/run/secrets/mars_postgres`. Include host, port, dbname, user, password and
the approved TLS settings. For network connections use sslmode=verify-full
and the matching CA file mounted read-only at the path named by sslrootcert.
Keep the contents out of environment variables, logs, image layers and command
arguments. In the main Compose project set `MARS_POSTGRES_FILE` to the absolute
file path and append `-f deploy/postgres.compose.yaml` after the hosted file.
The independent staging overlay uses `-f postgres.yaml` with
`./secrets/mars_postgres`. Check the resolved configuration before use.
A missing configuration, inaccessible database, or missing schema version
stops startup. The server never silently changes backends.

The database has a catalog schema and one schema per canonical space UUID.
Only the catalog creates spaces. Search path changes last one transaction.
Per-group locks serialize roster changes, device grants and publication
confirmations. A private source row is locked through the confirmation commit.
Changing the audience or published version requires a new preview. Restarting
also invalidates outstanding previews. The usual idempotent create receipts
are preserved. Entry history and cascading deletion follow scoped Store rules,
including the existing foreign key on entries with create receipts.
There is no additional HTTP history or deletion endpoint.

Keyword matching uses literal terms, strict before relaxed, with title priority,
trigram phrase scoring and ID tie breaking. Statistics and candidate scans are
limited to visible records. The scan and per-space DDL cost need measurement on
the intended workload. Ranking may differ from SQLite FTS5. When model search
is separately enabled, its rebuildable published-only SQLite projection lives
under /data/pg-search. Only PostgreSQL provides authoritative records and grants.
Allow disk space for that projection, and rebuild it on a fresh volume after a restore.

## Offline cutover

Use the reviewed image pinned by digest. Stop all writers, including background
jobs. Keep traffic drained until acceptance checks pass. Take a verified backup
of the original volume, including WAL files. Record image, configuration, issuer
and volume identity. Preserve the source untouched. Use a **writable disposable
copy** of the stopped volume for the importer so SQLite can manage WAL sidecars.
Ensure the copy is complete and contains /data/scoped/catalog.sqlite3 plus
all referenced space directories. Never import a workstation private store.
The CLI assumes the SQLite snapshot is offline. The maintenance lock excludes
running PostgreSQL application sessions but cannot fence SQLite processes or
external SQL writers.

Run the following commands inside separate one-shot containers using the same
reviewed image, network, mounted database configuration and applicable /data
volume. Allow maintenance time and disk space for a full snapshot. Store the JSON
output in protected operations records. It includes counts and digests per table
and space, without bodies or grant values.

1. For an existing deployment, mount the snapshot copy and use a fresh dedicated
   target database. Run `python -m ledger.pg_migrate import --offline` followed
   by `python -m ledger.pg_migrate verify --offline`. Compare the space count
   and aggregate SHA-256. Import creates the schemas, copies the scoped tables
   and verifies row counts and canonical hashes in one transaction. On failure
   the transaction rolls back. Retrying an existing import only verifies it.
   If the target differs, stop and investigate. Use a fresh target for another
   import. Only a brand new service with no source data uses
   `python -m ledger.pg_migrate init --offline` in place of import.
2. Confirm the role, endpoint, backup policy and independent restore test. Test
   a reverse export to an empty temporary volume. Run verify against it, then
   compare the hashes with the original report. Unexpected or missing tables,
   dangling spaces and integrity errors block migration. Derived FTS and model
   indexes are excluded. SQLite FTS is rebuilt on export.
3. Start the candidate alone on the approved target, retaining the original
   volume and configuration for recovery. Verify health, manifest, login
   callback, workspace and space IDs, grants, isolation, version-bound reads,
   publication conflicts, new writes and revocations. Keep writes drained
   until the release owner accepts the checks. Record any validation writes.

## Upgrade publication references from 854339e5

Plan a maintenance window. The catalog version stays at 1. A new image refuses
an existing PostgreSQL database until the catalog has
`publication_writer_epochs` and **every** space has `publication_details`.
SQLite creates these tables on demand. Preserve a stopped copy of the whole
SQLite tree including WAL files before opening it with a new image.

1. Drain traffic and stop all replicas, jobs and independent SQL writers. Keep
   the old image and configuration. Back up the stopped PostgreSQL database
   with `pg_dump -Fc`, retain role definitions securely and test
   `pg_restore --single-transaction` in an empty isolated database with matching
   roles and ownership. Verify each connection target before mounting its file.
2. Use the one-shot containers described above. With the old image, export the
   original to an empty directory and verify against the restored database.
   Repeat with the new image and another empty directory, e.g.
   `python -m ledger.pg_migrate export --offline --directory /data/before` on
   the original, then `python -m ledger.pg_migrate verify --offline --directory /data/before`
   on the restore. Compare reports within each tool version. The new inventory
   counts missing additive tables as empty, so the two versions can hash the
   same records differently.
3. On the stopped original run
   `python -m ledger.pg_migrate add-references --offline` with the new image.
   This idempotent transaction checks the space inventory and adds the tables
   under the maintenance lock. Its empty report does not verify the records.
   Run the new verify command against /data/before again. Stop on any mismatch,
   lock error or unexpected schema. Start the candidate alone, check health,
   old publications and grants, then test an approved change to a cited source,
   downstream review flags, revocation and PDF page citations after restart.
4. After any writes, drain again before recovery. Back up and independently
   restore the latest state. Export to a fresh directory with the **new** tool
   and verify the restore. Keep both new tables. Legacy export and verify can
   reject them. The old image can inspect existing rows in isolation but cannot
   enforce the new reference rules or present all review and PDF metadata.
   Keep traffic closed and block writes externally. A read-only transaction
   default alone can be overridden. Never run mixed writers. Recheck the latest
   snapshot with the new tool and resume only with a compatible, verified image.
   Restoring the earlier backup after writes loses subsequent changes.

The hosted image needs the pinned pypdf dependency and the POSIX
`ledger/source_reader.py` worker. Allow up to two PDF workers per process,
each limited to 512 MiB address space, four CPU seconds and a six-second
parent timeout. Test under the deployment limits. A PDF can be at most 2 MiB
and 80 pages with 256 KiB of extracted text. Only confirmed page text is saved.
Empty or image-only pages keep their page numbers and provide no text evidence.

## Rollback after the first PostgreSQL write

Stop the candidate and drain all writers. Retain a PostgreSQL backup including
the latest writes. Mount a **new, empty** destination volume at /data. Run
`python -m ledger.pg_migrate export --offline` and then
`python -m ledger.pg_migrate verify --offline`. The exporter uses one consistent
snapshot and publishes the rebuilt scoped directory by rename after verification.
A retry verifies an existing destination and never overwrites it. If cutover
writes have occurred, use this verified volume with the SQLite configuration
and compatible image. It includes new spaces, history, deletions, grants,
revocations and device audit rows. Recheck counts, recent changes, denied reads
and search before reopening traffic. Never resume from the stale pre-cutover
volume after new writes. If PostgreSQL is unavailable, keep writes closed until
it can be recovered and reconciled.

## Isolated verification

Install requirements-coforge.txt, requirements-deep6.txt and requirements-postgres.txt.
The PDF test fixtures also require `reportlab==4.5.1` on the test host.
Build the image as in the [hosted guide](README.md). From the checkout root run
`bash deploy/check-postgres.sh mars-hosted:local`. The script runs PostgreSQL 18.6
on a temporary Unix socket with no TCP listener. It creates disposable databases,
replays signed login, search and grant tests, verifies forward and reverse
migration with post-cutover changes, then tests the installed CLI and health
probe. The fixture uses synthetic data and simulated models throughout.
