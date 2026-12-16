#!/usr/bin/env bash
# Run after the portal build, with Pi, Codex and Playwright available.
set -euo pipefail
mkdir -p "$1"
out=$(realpath "$1")
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if [[ ${2:-} != --verify ]]; then
  python3 release/build.py "$out"
fi
python3 release/build.py "$scratch/old" --version 0.0.0
files=("$out"/mars-*-linux.pyz)
test "${#files[@]}" = 1
file=$(basename "${files[0]}")
(
  cd "$out"
  sha256sum -c "$file.sha256"
  cp "$file" "$file.sha256" "$scratch"
)
(
  cd "$scratch"
  printf x >> "$file"
  if sha256sum -c "$file.sha256" --status; then exit 1; fi
  echo 'Corrupted package rejected'
  export HOME="$scratch/clean"
  mkdir -p "$HOME/.local/bin"
  echo existing > "$HOME/.local/bin/mars"
  if python3 -I "$out/$file"; then exit 1; fi
  grep -qx existing "$HOME/.local/bin/mars"
  rm "$HOME/.local/bin/mars"
  python3 -I "$out/$file"
  "$HOME/.local/bin/mars" --version
)
export MARS_TEST_BIN="$scratch/clean/.local/bin/mars"
MARS_LOCAL_WEB=1 node tests/web_smoke.mjs
node tests/web_smoke.mjs
node portal/graph.test.mjs
node portal/records.test.mjs
python3 tests/release_clients.py "$scratch"/old/*.pyz "$out/$file"
