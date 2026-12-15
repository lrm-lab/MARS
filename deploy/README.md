# MARS hosted application

This container serves the MARS portal, its collaboration spaces and the CoForge App read actions.
It does not publish the local Ledger interface, administrative operations, raw Space API,
personal Agent transfers or MCP. The local command keeps its loopback listener.

## Prepare the application

Build from the repository root with `docker build -f deploy/Dockerfile -t mars-hosted:local .`.
Run `bash deploy/check.sh mars-hosted:local` for a local smoke test. The check uses a
temporary volume, a synthetic login secret and a random loopback port. It inspects
the authorization redirect without sending a user to an identity provider.

Publish only a reviewed image built from the intended commit. Record its digest.
Use a dedicated Compose project and volume, one replica, and a private network
shared with the HTTPS proxy. The application has no host port. The gateway must
accept only its approved hostname, omit callback URLs, cookies, Authorization and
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
`/.well-known/coforge-agent-manifest.json` is available and portal requests
return 503. Health in this mode only certifies the manifest.

## Enable sign-in

A Workspace administrator registers the client in the matching CoForge environment.
Use the exact client ID and homepage above. The callback is
`<APP_ORIGIN>/coforge/login/callback`. Keep the default openid, profile and identity
scopes. Store the one-time client secret outside Git and the build context, readable
only by the service account. Set `MARS_SECRET_FILE` to its absolute path. Verify the
file is readable by container UID 10001 under the host's user namespace mapping.

Add `-f deploy/hosted.compose.yaml` after the base file. Validate both files together
before switching modes. The service refuses to start in hosted mode without the file.
Verify the manifest, portal, login redirect and a real login in the intended Workspace.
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
2. As the group owner, grant the same Agent **Agent · App 只读** in each group.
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

## Backup and rollback

Use a synthetic group to test member access and revocation. Back up the volume while
the app is stopped before an upgrade. To roll back, return selected Agents to native
team recall, restore the previous image digest and Compose configuration, and verify
the manifest and login. Preserve the data volume. On initial deployment, revert the
approved gateway and DNS changes if the service must be withdrawn.
