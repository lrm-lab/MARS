#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
out="$(mktemp -d)"
printf 'Disposable synthetic results and fixture at %s\n' "$out"
export FIXTURE="$out/fixture"
bash arrivals.sh "$out"
bash arrivals.sh "$out/long" --long
taskset -c "${PROBE_CPUS:-0-3}" python3 chinese.py "$out/zh" language "$FIXTURE"
taskset -c "${PROBE_CPUS:-0-3}" python3 chinese.py "$out/natural" language "$FIXTURE" --natural
taskset -c "${CPUS:-0-3}" python3 migration.py "$out/history" history "$FIXTURE"
python3 verify108.py "$out"
