# Independent staging on the existing application network

Use the same rootless deployment account and Docker context as the existing staging
gateway. This service owns no public ports. Caddy already routes
`https://mars-staging.coforge.cn` to `mars:14244`. The original data volume remains
external to both service lifecycles. No CoForge source tree, runtime secrets or
deployment workflow is needed to build or run this image.

## Prepare before the cutover

1. Check out a clean, reviewed commit from MARS main with successful CI. Verify the
   full SHA against that run. The build uses only tracked source from that exact
   commit. Run `bash deploy/staging/prepare.sh "$REV"` from the checkout on the
   build host with Linux amd64, Node 24, npm and Docker. It builds and tests a local image using temporary storage and
   loopback ports. It does not touch the live app, external network or data volume.
   Record the final two lines with the release record. Do not rebuild that tag
   during the rollout. A local image ID is specific to this Docker daemon.
2. Install `compose.yaml`, `hosted.yaml`, `search.yaml`, `clients.yaml`, `postgres.yaml`,
   `private-trial.yaml`, `private-tools.yaml`, `graph.yaml` and `check.sh` from this revision
   in the independent staging project directory. `check.sh` resolves every variant.
   Installing the files does not enable any overlay. Use a private directory, for
   example `/home/deploy/mars-staging`. Keep credentials out of the checkout.
   Save only the two non-secret image assignments in `image.env` there. Verify the
   project name, gateway network and external volume against the active host.
3. In the project directory, run these read-only checks. Confirm the two image
   identities match. Record the old image and configuration for rollback.

```sh
. ./image.env
export MARS_IMAGE
test "$(docker image inspect --format '{{.Id}}' "$MARS_IMAGE")" = "$MARS_IMAGE_ID"
docker volume inspect --format '{{.Name}}' coforge-staging_mars_staging_data
docker network inspect --format '{{.Name}}' coforge-staging-apps
bash check.sh
```

## Approved cutover only

The old staging service participates in the Web deployment checks. Wait for the
release owner to confirm the shared update removing that dependency is complete.
Do not run both services with the same network alias or data volume. After the
old service is stopped, verify the alias is free and no running container mounts
the volume. Back up the quiescent volume. Verify UID/GID 10001 can access the
existing data under this daemon's user namespace. Do not change ownership blindly.

Start with `docker compose --env-file image.env -f compose.yaml up -d --no-build`
after the checks above. Verify the running image ID, health, external volume, and
HTTPS root and manifest (200). The login endpoint returns 503 pending registration.
Confirm that the gateway reaches the new service and CoForge Web stays healthy.

For sign-in, provision the protected file `secrets/mars_client_secret` and append
`-f hosted.yaml` after `-f compose.yaml` before the subcommand. Only after model and
group approval, provision `secrets/mars_search` and append `-f search.yaml` after
the hosted file. Both are read-only file mounts. Verify actual readability by
container UID 10001 under rootless mapping without exposing contents. Recreate the
service on secret rotation. Never print either file. Follow the
[App login, search and isolation checks](../README.md#register-and-verify-the-read-only-app).
No automatic private indexing or CoForge provider selection is needed.

If a check fails, stop only the new project, preserve its volume and release the
alias before the release owner restores the previous service and configuration.
Verify the previous digest, HTTPS, Web health and data availability. Never use a
volume-removal option. Record the revision, image ID, mode and results without
credentials or user data.

## If the deployment host cannot reach Docker Hub

Run the manual **MARS staging image** workflow on main after review and successful
CI for both the workflow and its pinned main revision. This is an alternative to
step 1 above. Check the workflow’s `REV` against the approved commit first.
A build pinned before [PostgreSQL support](https://github.com/lrm-lab/MARS/pull/43)
does not implement `MARS_STORAGE=postgres`. The workflow runs the isolated build
and tests on Linux amd64 before pushing to the MARS repository's GHCR package. It neither changes package
visibility nor connects to staging. Use the full registry digest from the
successful job summary. A mutable tag or a local build ID is insufficient.

On the host, pull that exact digest with the deployment account. Stop if access is
denied. Verify the revision label, architecture and run the isolated smoke test
from the pinned source before recording the two assignments for step 2. Local
Docker engines may identify an image by its config or its index, so record the
actual host ID. Keep all of the volume, gateway and cutover checks above.

```sh
set -eu
test "$(git rev-parse HEAD)" = "$REV"
docker pull "$MARS_IMAGE"
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$MARS_IMAGE")" = "$REV"
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$MARS_IMAGE")" = linux/amd64
bash deploy/check.sh "$MARS_IMAGE"
bash deploy/staging/check.sh
docker image inspect --format 'MARS_IMAGE_ID={{.Id}}' "$MARS_IMAGE"
printf 'MARS_IMAGE=%s\n' "$MARS_IMAGE"
```

## Parallel Web candidate for j123

For an isolated pre-merge check, use a clean archive at the reviewed SHA. Do not
run the staging Compose project or the publication workflow for this check.
From the checkout, with Node 24 and Docker, run the following in a Bash shell.

```sh
set -euo pipefail
REV=$(git rev-parse HEAD)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git archive "$REV" | tar -xf - -C "$work"
cd "$work"
umask 022
bash deploy/build-web.sh
image="mars-candidate:git-$REV"
docker build --label "org.opencontainers.image.revision=$REV" -t "$image" -f deploy/Dockerfile .
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$image"
bash deploy/check.sh "$image"
bash deploy/staging/check.sh
```

Set LEDGER_PLAYWRIGHT to the absolute Playwright module path with Chromium installed
to exercise the built container at 390 and 1440 px. CI runs these checks. Record
the candidate SHA and image ID. For an approved main release use the pinned main
workflow above and the resulting registry digest. Its revision pin is independent
of this candidate. No running service is updated by a candidate build.

Keep the public origin, gateway and manifest unchanged. Registration mode
serves the welcome page at `/` and its stylesheet. In hosted mode expect
`GET /` to return 302 with Location `/app/`. Verify that page and its assets
return 200, and the previous portal script and unknown assets return 404.
The callback at `/coforge/login/callback` returns 303 to `/app/` after successful
sign-in. Refresh a deep link and verify the expected workspace and user.
Check an old `/#workspace=…&member=…&kind=agent&role=read` invitation in a
signed-out tab. Verify no grant occurs until an owner explicitly selects a group
and confirms. Also test a new join request with a second synthetic identity.
For SQLite image rollback, keep the previous pinned image and volume.
For a database switch, follow the [offline PostgreSQL procedure](../postgres.md).
After PostgreSQL writes, export and verify a fresh volume before resuming SQLite.

Approved device trials append `-f clients.yaml` after `-f hosted.yaml` and any
search override. It only enables the published-client feature. The operator
still needs explicit group permissions and each device needs its own grant.
Remove the override and recreate the service to disable the feature. Revoke
test grants before ending a trial. Model search has its own separate approval.

For a failed trial keep / available, stop the candidate alone, and retain the
volume. Restore the previously recorded image digest and the previous Compose
files and mode. Verify the original root, manifest, login and existing data.
If a data restore is needed, reconcile any writes since the quiescent backup
before restoring. Never mount the same volume in two running instances.

For an isolated synthetic Agent trial see [private staging actions](private-trial.md). The overlay is off by default.
