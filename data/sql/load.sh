#!/usr/bin/env bash
# Rebuild the OpsAtlas ops database from scratch (T-002).
#   1. drop and recreate database $PGDATABASE (default: opsatlas)
#   2. load schema.sql, seed.sql, rls.sql in that order, stopping on the first error
#
# Usage:  data/sql/load.sh               (uses PGHOST=/tmp/pg, PGUSER=postgres)
#         PGHOST=localhost PGPORT=5432 PGUSER=postgres data/sql/load.sh   (e.g. Docker)
# Needs a superuser connection: it creates the cluster-wide login roles in rls.sql.
# Regenerate seed.sql first with `python3 data/sql/seed.py` if seed.py changed.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PGHOST="${PGHOST:-/tmp/pg}"
export PGUSER="${PGUSER:-postgres}"
DB="${PGDATABASE:-opsatlas}"

if [[ ! -f "$HERE/seed.sql" ]]; then
  echo "seed.sql missing; run: python3 $HERE/seed.py" >&2
  exit 1
fi

psql -X -q -v ON_ERROR_STOP=1 -d postgres -c "DROP DATABASE IF EXISTS \"$DB\" WITH (FORCE);"
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c "CREATE DATABASE \"$DB\" ENCODING 'UTF8' TEMPLATE template0;"
for f in schema.sql seed.sql rls.sql; do
  echo "loading $f"
  psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -f "$HERE/$f"
done
psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "ANALYZE;"
echo "done: database $DB"
