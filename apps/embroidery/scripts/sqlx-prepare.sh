#!/usr/bin/env bash
# Regenerates `.sqlx/`, the offline query metadata, against a throwaway PostgreSQL with every
# migration applied. With `--check`, fails instead if `.sqlx/` is stale for the current queries and
# migrations; CI runs it that way.
#
# Needs Docker and sqlx-cli 0.9. Run from `apps/embroidery`.

set -euo pipefail

# Same major version as Cloud SQL and the integration tests.
readonly POSTGRES_IMAGE=postgres:18-alpine
readonly PASSWORD=embroidery

# Another process can take the random host port before Docker binds it; a new run gets a new port.
for attempt in $(seq 5); do
    container=$(docker run --detach --rm --publish 127.0.0.1:0:5432 \
        --env POSTGRES_PASSWORD="$PASSWORD" "$POSTGRES_IMAGE") && break
    if [ "$attempt" -eq 5 ]; then
        exit 1
    fi
    sleep 1
done
trap 'docker stop "$container" > /dev/null' EXIT

# The image's entrypoint first runs a temporary server on the Unix socket only; a TCP `pg_isready`
# passes once the final server is up.
for _ in $(seq 120); do
    if docker exec "$container" pg_isready --host 127.0.0.1 --username postgres > /dev/null; then
        break
    fi
    sleep 0.5
done
docker exec "$container" pg_isready --host 127.0.0.1 --username postgres > /dev/null

port=$(docker port "$container" 5432/tcp | head -n 1)
export DATABASE_URL="postgres://postgres:${PASSWORD}@${port}/postgres"
# The project sets SQLX_OFFLINE=true for every other task; prepare needs the live database.
export SQLX_OFFLINE=false

sqlx migrate run --source migrations
cargo sqlx prepare "$@" -- --all-targets --locked
