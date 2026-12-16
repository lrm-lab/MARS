#!/usr/bin/env bash
# Run from the repository root. PostgreSQL has only a private Unix socket.
set -euo pipefail
umask 077
root=$(mktemp -d /tmp/mars-test.XXXXXXXX)
pg=''
web=''
cleanup() {
  if [[ -n "$web" ]]; then docker rm -fv "$web" >/dev/null; fi
  if [[ -n "$pg" ]]; then docker stop "$pg" >/dev/null; fi
  rm -rf -- "$root"
}
trap cleanup EXIT
export MARS_TEST_SOCKET="$root/socket"
mkdir -m 0777 "$MARS_TEST_SOCKET"
pg=$(docker run -d --rm --network none -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$MARS_TEST_SOCKET:/var/run/postgresql" postgres:18.6 -c listen_addresses='')
for i in {1..60}; do
  if docker exec "$pg" pg_isready -U postgres >/dev/null && \
     [[ $(docker exec "$pg" cat /proc/1/comm) == postgres ]]; then break; fi
  sleep .5
done
docker exec -i "$pg" psql -U postgres -v ON_ERROR_STOP=1 <<'SQL'
SELECT version();
CREATE ROLE mars LOGIN CONNECTION LIMIT 16;
CREATE DATABASE mars;
GRANT CREATE ON DATABASE mars TO mars;
SQL
python3 tests/postgres_hosted.py
python3 tests/postgres_migration.py
python3 tests/postgres_load.py

if [[ $# == 1 ]]; then
  # Exercise the image's installed CLI, configuration file and health probe.
  echo 'host=/socket dbname=mars user=mars' > "$root/db"
  openssl rand -hex 32 > "$root/fixture"
  chmod 0444 "$root/db" "$root/fixture"
  options=(--network none --read-only --cap-drop=ALL --security-opt=no-new-privileges
    -v "$MARS_TEST_SOCKET:/socket:ro" -v "$root/db:/run/secrets/mars_postgres:ro"
    -v "$root/fixture:/run/secrets/mars_client_secret:ro"
    -e MARS_MODE=hosted -e MARS_STORAGE=postgres -e COFORGE_CLIENT_ID=mars-staging
    -e COFORGE_ISSUER=https://staging.example.test/oidc -e APP_ORIGIN=https://mars-staging.example.test)
  docker run --rm "${options[@]}" "$1" python -m ledger.pg_migrate init --offline
  web=$(docker run -d "${options[@]}" "$1")
  for i in {1..30}; do
    if docker exec "$web" python hosted.py check >/dev/null 2>&1; then break; fi
    sleep .5
  done
  docker exec "$web" python hosted.py check
  docker exec "$web" python -c 'from pathlib import Path; assert not Path("/data/scoped").exists()'
  echo "PostgreSQL hosted image passed"
fi
