#!/bin/bash
# Linux with Bubblewrap, CI Python environment and a built portal. Never mount host /data or /run.
set -eu
cd "$(dirname "$0")/.."
test -s portal/dist/index.html
v=${VIRTUAL_ENV:-$(dirname "$(dirname "$(command -v python3)")")}
exec bwrap --unshare-net --unshare-pid --die-with-parent --new-session --clearenv \
  --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
  --proc /proc --dev /dev --tmpfs /tmp --tmpfs /data --tmpfs /run --dir /home/test \
  --ro-bind "$v" /venv --ro-bind ledger /src/ledger --ro-bind tests/managed_start.py /src/test.py \
  --ro-bind deploy/hosted.py /src/hosted.py --ro-bind portal/dist /src/portal/dist --chdir /src \
  --setenv PATH /venv/bin:/usr/bin:/bin --setenv PYTHONDONTWRITEBYTECODE 1 \
  --setenv HOME /home/test --setenv CODEX_HOME /home/test/codex --setenv LANG C.UTF-8 \
  --setenv OPENBLAS_NUM_THREADS 1 -- /venv/bin/python test.py
