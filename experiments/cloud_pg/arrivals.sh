#!/usr/bin/env bash
set -euo pipefail
out="$1"
mkdir -p "$out"
for arm in sql1 pg1 pg2 sql2; do
  backend=sqlite
  if [[ $arm == pg* ]]; then backend=postgres; fi
  taskset -c "${CPUS:-0-3}" python3 -u "$(dirname "$0")/followup.py" "$out/$arm" "$backend" "${FIXTURE:-$out/fixture}" "${@:2}"
done
