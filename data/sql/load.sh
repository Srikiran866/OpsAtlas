#!/usr/bin/env bash
# Rebuild the OpsAtlas ops database from scratch (T-002).
#   1. drop and recreate database $PGDATABASE (default: opsatlas)
#   2. load schema.sql, seed.sql, rls.sql in that order, stopping on the first error
#
# Usage:  data/sql/load.sh               (uses PGHOST=/tmp/pg, PGUSER=postgres)
#         PGHOST=localhost PGPORT=5432 PGUSER=postgres data/sql/load.sh   (e.g. Docker)
# Needs a superuser connection: it creates the cluster-wide login roles in rls.sql.
# seed.sql is regenerated (python3 seed.py, deterministic) if it is missing. If it is older than
# seed.py or pinned_links.yaml, a warning is printed; regenerate with `python3 data/sql/seed.py`.
# pinned_links.yaml (T-011) is checked against the corpus with extract_pinned_links.py --check
# when data/docs/corpus exists; a stale file is a warning, not an error.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PGHOST="${PGHOST:-/tmp/pg}"
export PGUSER="${PGUSER:-postgres}"
DB="${PGDATABASE:-opsatlas}"

PY="${PYTHON:-python3}"
if [[ -d "$HERE/../docs/corpus" ]]; then
  "$PY" "$HERE/extract_pinned_links.py" --check >&2 \
    || echo "WARNING: pinned_links.yaml differs from the corpus; run: $PY $HERE/extract_pinned_links.py && $PY $HERE/seed.py" >&2
fi
if [[ ! -f "$HERE/seed.sql" ]]; then
  echo "seed.sql missing; regenerating with $PY $HERE/seed.py" >&2
  "$PY" "$HERE/seed.py" --out "$HERE/seed.sql"
fi
for src in seed.py pinned_links.yaml; do
  if [[ "$HERE/$src" -nt "$HERE/seed.sql" ]]; then
    echo "WARNING: $src is newer than seed.sql; run: $PY $HERE/seed.py" >&2
  fi
done

psql -X -q -v ON_ERROR_STOP=1 -d postgres -c "DROP DATABASE IF EXISTS \"$DB\" WITH (FORCE);"
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c "CREATE DATABASE \"$DB\" ENCODING 'UTF8' TEMPLATE template0;"
for f in schema.sql seed.sql rls.sql; do
  echo "loading $f"
  psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -f "$HERE/$f"
done
psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "ANALYZE;"
echo "done: database $DB"
