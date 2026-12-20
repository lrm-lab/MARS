# MARS hosted application

This container serves the MARS portal, its collaboration spaces and the CoForge App read actions.
It does not publish the local Ledger interface, administrative operations, raw Space API,
personal Agent transfers or MCP. The local command keeps its loopback listener.

For the optional PostgreSQL backend, see [offline migration and rollback](postgres.md).

For the existing staging gateway and volume, use the [independent staging procedure](staging/README.md).

## Prepare the application

From a clean checkout on Linux amd64 with Node 24 and npm, run
`bash deploy/build-web.sh` first. The script uses Bun 1.4.5 and the frozen lockfile,
installing the build tool temporarily if needed. The runtime image receives only
the hosted HTML, CSS and JS from the build. Then build from the repository root with `docker build -f deploy/Dockerfile -t mars-hosted:local .`.
Run `bash deploy/check.sh mars-hosted:local` for a local smoke test. The check uses a
temporary volume, a synthetic login secret and a random loopback port. It inspects
the authorization redirect without sending a user to an identity provider.

Publish only a reviewed image built from the intended commit. Record its digest.
Use a dedicated Compose project and volume, one replica, and a private network
shared with the HTTPS proxy. The application has no host port. The gateway must
accept only its approved hostname, omit login queries, callback URLs, cookies, Authorization and
request bodies from logs, and forward to `mars-scoped:14244`. Avoid sharing the
network alias with another deployment.

Set these non-secret deployment values in the operator environment.

| Setting | Value |
| --- | --- |
| MARS_IMAGE | Published image reference with its immutable sha256 digest |
| APP_NETWORK | Existing private gateway network |
| APP_ORIGIN | Public HTTPS origin of this service, without a path |
| COFORGE_ISSUER | CoForge HTTPS origin followed by `/oidc` |
| COFORGE_CLIENT_ID | Client ID chosen for this installation |

Validate with `docker compose -f deploy/compose.yaml config --quiet`.
The base file starts in registration mode. The manifest at
`/.well-known/coforge-agent-manifest.json` and the public welcome page are available.
Login and data requests return 503 until registration is complete.

## Enable sign-in

A Workspace administrator registers the client in the matching CoForge environment.
Use the exact client ID and homepage above. The callback is
`<APP_ORIGIN>/coforge/login/callback`. Keep the default openid, profile and identity
scopes. Store the one-time client secret outside Git and the build context, readable
only by the service account. Set `MARS_SECRET_FILE` to its absolute path. Verify the
file is readable by container UID 10001 under the host's user namespace mapping.

Add `-f deploy/hosted.compose.yaml` after the base file. Validate both files together
before switching modes. The service refuses to start in hosted mode without the file.
Verify the manifest, the temporary redirect from `/` to `/app/`, and a real login in the intended Workspace. Ordinary sign-in returns to /app/. A group link also restores the validated route when the callback uses the same browser cookie within five minutes. Keep login and callback on the same replica. Check both a permitted group and a revoked account.
Verify CoForge supports `workspace_hint` and `prompt=select_account`. Test both a previously approved target among multiple workspaces and a single wrong account. On retry, sign out on the authorization page and return with the right account. Confirm an account outside the group still cannot read it.
Before rollout, check isolated gateway access and error logs with synthetic login and callback queries on both success and upstream refusal. Omit the request URI from both log streams where necessary.
The standard App needs no MARS-specific settings in CoForge Web or Daemon.
Installation leaves native memory unchanged. The Agent must choose one permitted Space for each read.

## Register and verify the read-only App

Run this from an Agent connected to the **intended pilot Workspace**. Approval installs
the App there. Use the matching issuer, client ID and public HTTPS origin from above.
The target is a conversation in that same Workspace. Skip registration if already installed.

```sh
coforge app prepare register --target "$PILOT_CONVERSATION" --name "MARS Memory" \
  --client-key "$COFORGE_CLIENT_ID" --homepage-url "$APP_ORIGIN/" \
  --redirect-url "$APP_ORIGIN/coforge/login/callback" \
  --agent-manifest-url "$APP_ORIGIN/.well-known/coforge-agent-manifest.json" \
  --when-to-use "Find a published group conclusion in one explicitly selected Space."
```

Use the approved secret storage process for the one-time delivery. Never copy the value
to chat or build logs. After sign-in is enabled, use only synthetic test notes.

1. Sign in to MARS. Create a personal Space and two collaboration groups A and B.
   Create two personal notes on the same topic. Leave one unpublished. From the other,
   preview and explicitly publish different conclusions to A and B. Verify the recipients.
2. As the group owner, grant the same Agent **App 读者** under **成员与权限 → 直接授权** in each group.
   A prior task-recall grant does not enable the App. A separate control Agent has no grant.
3. Check the following calls in the pilot Workspace. Use the IDs returned by the previous
   calls and repeat for B. A conclusion refers to its group, published entry and revision.
   It must not contain a private source ID, the private original, or the other group's result.

```sh
coforge app invoke "$COFORGE_CLIENT_ID" --list-actions
coforge app invoke "$COFORGE_CLIENT_ID" spaces.list --json
coforge app invoke "$COFORGE_CLIENT_ID" memory.search --param space="$SPACE_ID" --param q="$TOPIC" --json
coforge app invoke "$COFORGE_CLIENT_ID" memory.read --param space="$SPACE_ID" --param id="$ENTRY_ID" --json
```

4. Omitting `space` must fail input validation for both content actions. The control Agent
   must see neither group nor its contents. Remove the first Agent's App grant in A.
   Its next list must omit A, and its A reads and searches must fail while B still works.
   Revocation cannot retract content already delivered to the Agent.

The local tests use an OIDC fixture and simulated browser responses. Run
`python3 tests/coforge_login_smoke.py` and `node tests/hosted_app.mjs` with Playwright.
They do not replace installation and testing in a real pilot Workspace.

## Enable hosted group search

The default deployment never calls a model. Register and sign in first. Create the two
pilot groups and copy their group IDs from the portal. Before activating, obtain approval
to send these groups' **published titles, conclusions and search queries** to the selected
model processors. Notify publishers and Agents. The App searches those groups with the
configured providers for any nonempty query. The website has a separate opt-in checkbox.
Keep other groups out of the allowlist. Private drafts and unpublished group records are
excluded. To stop calls, remove the override and recreate the MARS service.

Mount a second protected JSON file at `/run/secrets/mars_search`. Set `MARS_SEARCH_FILE`
to its absolute host path. Use the same ownership and storage controls as the login secret.
Do not put keys in Compose variables, build arguments, source files, URLs or logs. Supply
real values through the deployment secret manager. The following is a shape example.

```json
{
  "groups": ["<approved-group-id>"],
  "models": {
    "LEDGER_AI_URL": "https://chat.example.test/v1",
    "LEDGER_CHAT_MODEL": "<chat-model>",
    "LEDGER_AI_KEY": "<chat-key>",
    "LEDGER_EMBED_URL": "https://embedding.example.test/v1",
    "LEDGER_EMBED_MODEL": "<embedding-model>",
    "LEDGER_EMBED_KEY": "<embedding-key>"
  }
}
```

Use OpenAI-compatible HTTPS endpoints for `/chat/completions` and `/embeddings`.
A separate embedding service requires its own key setting (empty for an authorized
keyless endpoint). For a single API base omit the second URL and key to use the first
pair. Use a fixed embedding dimension per model name. If required, set
`LEDGER_EMBED_QUERY_PREFIX` in the models object. Add `-f deploy/search.compose.yaml`
after both files above and validate again. Registration alone cannot start model jobs.
On a managed installation supply the equivalent secret mount, `MARS_SEARCH=enabled`,
temporary filesystem and resource limits via the approved staging deployment workflow.

Start a small API-backed pilot with two vCPUs, 2 GiB memory, a 128 MiB temporary
filesystem for the tokenizer, and at least 5 GiB free for initial application data and
image updates. Reserve additional backup space. These are starting allocations. Measure
with the pilot corpus before expanding. Each group keeps a separate derived SQLite file
beside the SQLite store or under `/data/pg-search/<space>/` when PostgreSQL is authoritative.
Disk grows with the text and the number and dimension of passage vectors. The service has no local GPU model. Use one replica and retain
the original data volume across releases.

One MARS scheduler refreshes each group's projection, indexes passages, extracts
knowledge and runs the brief and topic jobs. The input consists of manually published
conclusions. No private conversation distillation runs. Generated topics stay internal.
After disabling search, derived files remain subject to the same retention controls as
other group data. Stop the process before removing a retired derived index.

With 11 or more related conclusions, check `memory.search` for `mode=ces`, six
`signal_counts` (individual counts can be zero), `background.indexed`, `analyzed`
and `briefs`. Confirm real provider usage separately. The model selects ten rows.
Published documents have no trusted conversation order. Document CES uses query-term
coverage only and allows a single substitution that adds coverage without losing a
matched term. Check `selection=replaced` or `retained`. With at most ten candidates
`mode=deep6` and `selection=insufficient` mean there was no reranking or substitution.
Continue a query using its returned offset. The latest first page per reader and query
pins the ranking or keyword fallback for five minutes (128 sessions per group).
Restart from zero after a changed publication, expired page or eviction (HTTP 409).
A query vector with a different dimension yields `keyword` / `dimension_mismatch`.
Check the model version and rebuild its index before retrying. Model ranking returns
up to ten published conclusions. Keyword fallback uses the same page size (default
and maximum ten), with more pages when available. An incomplete index, unavailable
model or invalid ranking yields `mode=keyword` with a `fallback` reason. Regular browsing and direct
reads do not call the models. Recheck both groups, revision changes and revocation.
Run `python3 tests/hosted_search_smoke.py` with both requirements files installed for
the synthetic provider test. It exercises real SQLite, tokenization, fusion, selection,
analysis and authorization.

## Backup and rollback

For PostgreSQL, back up the database separately. The volume alone cannot restore the
catalog or records. Follow [offline rollback](postgres.md#rollback-after-the-first-postgresql-write)
before switching storage. The following volume instructions apply to SQLite.

Use a synthetic group to test member access and revocation. Back up the volume while
the app is stopped before an upgrade. To roll back, return selected Agents to native
team recall, restore the previous image digest and Compose configuration, and verify
the manifest and login. Preserve the data volume. On initial deployment, revert the
approved gateway and DNS changes if the service must be withdrawn.

## Optional published-only client access

This service can offer a separate **read-only** projection for external Pi and
Codex clients. It is off by default. No raw Space, MCP server, private data,
write or automatic recall endpoints are added. Use only on an approved hosted
installation behind HTTPS. Existing read or write grants cannot be reused.

1. The deployment owner opts in with `MARS_PUBLISHED_CLIENTS=enabled` in hosted
   mode. Registration alone does not enable it. Never log request headers or
   queries. The shipped staging configuration leaves the option off.
2. On a compatible build, the agent runs `mars pair-published ORIGIN GROUP --browser Pi`
   or uses `Codex` on its own device. The device opens a one-use loopback page in
   the signed-in local browser. The portal removes the fragment before routing.
   Manual pairing without `--browser` is for human operators only. The device generates its own key. GET
   `/v1/published/{group}/pairing` returns a signed ten-minute code. The group
   owner or a human member with read or write access confirms their own code
   in Clients under `/app/`. The browser submits `name`, `role=published` and
   `code` to `/coforge/personal-spaces/{group}/clients` with current workspace
   and member preconditions. Never log pairing bodies or codes. The signing key
   is process-local. Complete approval on the same instance before restart.
3. The device polls the pairing endpoint with `?status=1` and saves its profile
   only after verifying group, role and credential ID. Follow the
   [client steps](../docs/spaces.md#小组设备配对) for Pi or Codex. Check the
   grant in Clients and disconnect it if the device did not finish. Browser mode
   checks a published record using the saved profile. An empty result verifies
   access only. Run `python3 tests/device_agent.py /path/to/installer.pyz` with
   its matching checksum, Chromium, Pi and Codex for the scripted local smoke test.
4. For older connectors, manual setup still accepts a name and published role
   without a code. Store the one-time credential in a protected local file and
   configure a distinct profile for each device.

```json
{"endpoint":"https://mars.example.org","spaces":{"decisions":{
  "id":"00000000-0000-4000-8000-000000000001",
  "view":"published","token_file":"decisions.token","write":false
}}}
```

The bridge reads only `/v1/published/{group}/entries` and its single-entry
counterpart. It returns the same group, entry and revision as the App. Search
uses the same configured model policy as other published searches. The service
checks the specific device and membership before and after reading. The catalog
records issuance, successful search/read decisions and revocation in
`published_client_events` by time, group and credential ID. No credentials,
queries, results or private source identifiers are written to that audit table.
Removing membership revokes the member's devices. Turning off the feature
suspends access, so revoke individual devices before re-enabling if needed.

Run `python3 tests/group_pairing_smoke.py`, `python3 tests/published_clients_smoke.py`
and the native client smoke test.
Before rollout, repeat with two machines and separate grants, compare a revised
publication across both devices and the App, then revoke each independently.
External writes remain unavailable. Publication requires a separate signed-in
writer's preview and explicit audience confirmation.
