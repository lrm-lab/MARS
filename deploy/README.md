# MARS hosted application

This container serves the CoForge portal, its collaboration spaces and signed group recall.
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
CoForge Web also needs `COFORGE_MARS_HOSTED_ORIGIN` and `COFORGE_MARS_HOSTED_APP_KEY`
matching the homepage and client ID. Installation leaves memory selections unchanged.

Use a synthetic group to test member access and revocation. Back up the volume while
the app is stopped before an upgrade. To roll back, return selected Agents to native
team recall, restore the previous image digest and Compose configuration, and verify
the manifest and login. Preserve the data volume. On initial deployment, revert the
approved gateway and DNS changes if the service must be withdrawn.
