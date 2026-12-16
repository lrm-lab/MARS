#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
suite=experiments/cloud_pg
out="$(mktemp -d)"
printf 'Synthetic fixture and results in %s\n' "$out"
export OPENBLAS_NUM_THREADS=1
for arm in sql1 pg1 pg2 sql2; do
    backend=sqlite
    if [[ $arm == pg* ]]; then backend=postgres; fi
    taskset -c "${CPUS:-0-3}" python3 -u "$suite/run.py" "$out/$arm" "$backend" "$out/fixture"
done
for backend in sqlite postgres; do
    taskset -c "${PROBE_CPUS:-0-3}" python3 "$suite/run.py" "$out/p-$backend" "$backend" "$out/fixture" --probes
done
taskset -c "${PROBE_CPUS:-0-3}" python3 "$suite/run.py" "$out/re1" postgres "$out/fixture" --rehearse
PYTHONPATH="$PWD/tests:$PWD" taskset -c "${CPUS:-0-3}" python3 "$suite/model.py" "$out/model"
python3 "$suite/check.py" "$out"
