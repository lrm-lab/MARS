# Isolated synthetic runs on MARS staging

Default deployments have no QA routes or actions. Only the hosted staging origin, staging issuer and mars-staging client together accept this overlay. Keep private trials separate. Use an approved dedicated workspace, isolated synthetic inputs, two independently driven Agents and a separate observation Agent. Never provide production data, credentials in URLs, operator sessions or personal notes. Confirm who may drive the test Agents, including automatic triggers. A signed Agent identity alone cannot attest who instructed it.

## Installation

Use qa.yaml only after approval. Supply /run/secrets/mars_qa as a read-only JSON file. Generate a new namespace UUID per installation window. The other UUIDs must match the verified platform identities. All six UUIDs must be distinct and lowercase. Fields below are illustrative placeholders. Replace the deadlines with integer UTC epoch seconds.

```json
{
  "namespace": "<new namespace UUID>",
  "workspace": "<dedicated workspace UUID>",
  "writer": "<publishing Agent UUID>",
  "reader": "<reading Agent UUID>",
  "observer": "<temporary observation Agent UUID>",
  "reviewer": "<dedicated automatic review user UUID>",
  "viewers": [],
  "until": 0,
  "retain_until": 0,
  "ttl": 900,
  "batches": 12,
  "operations": 10
}
```

The start window ends within 24 hours. At until only qa.status and qa.close remain discoverable for cleanup. At retain_until all five QA actions disappear and the review page closes. An individual batch may expire sooner. Review expires later, within seven days of deployment. ttl allows up to 3600 seconds per batch, bounded by until. Use up to 100 batches per namespace and 50 successful publications or revisions per batch. Validation failures do not consume a write. The status audit contains record keys and shared receipts. Keep keys synthetic. The service cannot classify arbitrary prose as synthetic.

SQLite uses /data/qa/<namespace>/scoped. PostgreSQL requires qa-postgres.yaml and /run/secrets/mars_qa_postgres pointing to a separate empty QA database named mars_qa_ followed by the namespace without hyphens. Use a dedicated account with access only to that database. Initialize it offline with the standard MARS PostgreSQL initializer in an isolated job configured solely for the new database. The first QA launch adds qa_batches only in that catalog. Standard migration tools do not export this extra table. Use an independent full backup of the QA database when required. The regular database and default deployments need no migration. Managed Agent limits still apply and must independently allow the generated scope, otherwise access fails closed.

## Per scenario

1. Call qa.start with a new batch UUID. Only the configured writer may start, publish, check status or close. All writes require Idempotency-Key. The service creates a unique non-login owner, synthetic source Space and shared Space. It fixes the audience to the writer, reader, temporary observer, review user and owner. Never supply a target, grant, source or user.
2. Call qa.publish with batch, key, title and body. Use a stable key of 1 to 48 ASCII letters, digits, hyphens or underscores per fact. Corrections also require action=correct, expected_version and reason. Withdrawal uses batch, key, action=withdraw, expected_version and reason only. The service runs the ordinary preview, checks the complete recipient set, then confirms that exact preview. Automatic confirmation is confined to this synthetic scope. No ordinary publishing flow changes.
3. Record the returned shared entry, space and revision. A lost response can be retried with identical input and key while current. Conflicting content or stale revisions fail. Reader B uses memory.search and memory.read with this space and the same hit's ID and revision. The test catalog is excluded from ordinary inventory. Observer C uses qa.page with batch and JSON output. Browser verification uses GET /coforge/actions/qa/page?batch=UUID with Accept text/html and the observer's own authorized transport. Never embed authorization in the link. No bearer is needed by the executor when using App invocation.
4. In cleanup call qa.close with batch. Set discard=true for a rejected or incomplete run. Check qa.status for zero grants and confirm all three temporary paths deny access. On startup the service seals unfinished batches, and on expiry the sweeper removes temporary roles. Every use also checks the deadline. After an interrupted commit consult qa.status for the recovered shared revision before deciding whether a new test is needed. Failed or expired runs cannot resume or enter the review page.
5. The configured reviewer signs in normally in the specified workspace and opens /coforge/qa/results?batch=UUID. This read-only page uses the verified login and current published versions of normally closed runs only. The temporary observer loses access at close. Old bodies and withdrawn entries are excluded. Keep the installation unchanged through review. retain_until ends visibility, it does not erase the separate stores.

## Human review

The optional viewers list defaults to empty. Supply distinct approved user UUIDs in the deployment only. Each person signs in normally in the configured workspace. A viewer must be on the list both when the batch starts and when the page is opened. Reload configuration through the normal deployment process. Restart seals any active batches. Changes to this list cannot prevent cleanup. No viewer receives a Space grant, agent capability or control over a batch.

Open the runner's review_url after sign-in. The round page at /coforge/qa/results?round=UUID derives exactly ten batch IDs using UUIDv5 with the round UUID as namespace and ASCII names mars-ten/1 through mars-ten/10. Retries use the saved plan. A round without any batches has no page. Unstarted slots are separate from ongoing, discarded, expired and interrupted batches. Only normally closed slots link to retained publications. Closure describes server state and makes no assertion about answer quality. A rejected case must use discard=true. No prompt, diagnostic, score or record body is embedded in the summary. Share only the review link with approved viewers. The runner's private report may include synthetic failure evidence.

Legacy single-batch links work for the original reviewer. Existing random batches cannot be retrospectively grouped. To roll back, remove the optional viewers field before using the old code.

## Recovery

Close active batches and verify access removal before disabling the overlay. If the process died, restart the same isolated configuration first to reconcile and seal incomplete work. Review the audit and retain only approved evidence. Remove the overlays and their mounts, return to the previous image and verify the original action list. The QA catalog is separate from the ordinary portal. Retire its data under the approved retention policy. No rollback of ordinary records or grants is needed.
