#!/usr/bin/env bash
# Docker init for the OpsAtlas Postgres container (T-016). Mounted by docker-compose.yml as
# /docker-entrypoint-initdb.d/10-opsatlas.sh; runs once, on an empty data volume.
#   1. data/sql/load.sh       -> ops database (schema, seed, login roles, RLS)
#   2. store/schema.sql       -> docs.chunks (+ indexes), dims from config/thresholds.yaml
#   3. store/rls.sql          -> RLS + SELECT grants on docs.chunks
# Chunks are loaded afterwards from the host: python -m opsatlas.store.loader
#
# Paths default to the container mounts; OPSATLAS_ROOT overrides them (used to test this script
# against a local Postgres). `docker-init.sh --print-store-vars CONFIG` prints the psql -v flags.
set -euo pipefail

ROOT="${OPSATLAS_ROOT:-/opsatlas}"

# Read store.<key>.value from config/thresholds.yaml (2-space YAML indentation, as in the repo).
# Prints nothing if absent; the caller validates.
store_value() {
  awk -v key="$2" '
    /^[^[:space:]#]/      { in_store = ($0 ~ /^store:[[:space:]]*$/); in_key = 0; next }
    in_store && /^  [^[:space:]#]/ { in_key = ($0 ~ "^  " key ":[[:space:]]*$"); next }
    in_store && in_key && /^    value:/ { sub(/^    value:[[:space:]]*/, ""); sub(/[[:space:]]*(#.*)?$/, ""); print; exit }
  ' "$1"
}

store_vars() {
  local cfg="$1" key val
  for key in embedding_dim hnsw_m hnsw_ef_construction; do
    val="$(store_value "$cfg" "$key")"
    if [[ ! "$val" =~ ^[1-9][0-9]*$ ]]; then
      echo "docker-init: store.$key in $cfg is missing or not a positive integer: '$val'" >&2
      return 1
    fi
    printf -- '-v\n%s=%s\n' "$key" "$val"
  done
}

if [[ "${1:-}" == "--print-store-vars" ]]; then
  store_vars "${2:?config path required}"
  exit 0
fi

export PGHOST="${PGHOST:-/var/run/postgresql}"
export PGUSER="${PGUSER:-${POSTGRES_USER:-postgres}}"
DB="${PGDATABASE:-opsatlas}"

mapfile -t VARS < <(store_vars "$ROOT/config/thresholds.yaml")
[[ ${#VARS[@]} -eq 6 ]] || { echo "docker-init: could not read store settings" >&2; exit 1; }

bash "$ROOT/data/sql/load.sh"
psql -X -q -v ON_ERROR_STOP=1 "${VARS[@]}" -d "$DB" -f "$ROOT/store/schema.sql"
psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -f "$ROOT/store/rls.sql"
echo "docker-init: done (ops DB + docs.chunks schema in $DB; load chunks with python -m opsatlas.store.loader)"
