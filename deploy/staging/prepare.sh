#!/usr/bin/env bash
# Build an exact, approved main commit in isolation. Never start the staging project.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
rev=${1:?Supply the full approved revision}
[[ "$rev" =~ ^[0-9a-f]{40}$ ]]
test "$(git rev-parse HEAD)" = "$rev"
git merge-base --is-ancestor "$rev" origin/main
git diff --quiet HEAD -- deploy
work=$(mktemp -d)
trap 'test -n "$work" && rm -r -- "$work"' EXIT
# The temporary root stays private. Copied application code must be readable by UID 10001.
umask 022
git archive "$rev" -- deploy ledger portal web tests/hosted_mount.mjs \
  requirements-coforge.txt requirements-deep6.txt requirements-postgres.txt | tar -xf - -C "$work"
cd "$work"
bash deploy/build-web.sh
umask 077
export MARS_IMAGE="mars-staging:git-$rev"
docker build --file deploy/Dockerfile --tag "$MARS_IMAGE" --label "org.opencontainers.image.revision=$rev" .
bash deploy/check.sh "$MARS_IMAGE"
bash deploy/staging/check.sh
id=$(docker image inspect --format '{{.Id}}' "$MARS_IMAGE")
[[ "$id" =~ ^sha256:[0-9a-f]{64}$ ]]
printf 'MARS_IMAGE=%s\nMARS_IMAGE_ID=%s\n' "$MARS_IMAGE" "$id"
