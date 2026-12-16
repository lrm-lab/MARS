#!/usr/bin/env bash
# Build only the browser assets required by the independent hosted image.
set -euo pipefail
cd "$(dirname "$0")/../portal"
node -e 'if (+process.versions.node.split(".")[0] !== 24) throw Error("Use Node 24")'
if command -v bun >/dev/null && [[ "$(bun --version)" == 1.4.5 ]]; then
  bun install --frozen-lockfile --ignore-scripts
else
  tools=$(mktemp -d)
  trap 'rm -rf -- "$tools"' EXIT
  npm install --prefix "$tools" --ignore-scripts --no-audit --no-fund @oven/bun-linux-x64@1.4.5
  "$tools/node_modules/@oven/bun-linux-x64/bin/bun" install --frozen-lockfile --ignore-scripts
fi
npm run build
test -s dist/index.html
