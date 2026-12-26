#!/usr/bin/env bash
set -euo pipefail

VERIFY_RESTORE=false
if [[ "${1:-}" == "--verify-restore" ]]; then
  VERIFY_RESTORE=true
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/infra/compose/docker-compose.yml"
ENV_FILE="$REPO_ROOT/.env"
BACKUP_DIR="$REPO_ROOT/infra/backups"
mkdir -p "$BACKUP_DIR"

TS="$(date +%Y%m%d_%H%M%S)"
DUMP_FILE="$BACKUP_DIR/fuelnet_${TS}.dump"
CONTAINER_DUMP="/tmp/fuelnet_backup_${TS}.dump"
VERIFY_DB="fuelnet_restore_check"

dc() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

cleanup() {
  if [[ "$VERIFY_RESTORE" == "true" ]]; then
    dc exec -T db psql -U fuelnet -d postgres -c "DROP DATABASE IF EXISTS ${VERIFY_DB};" >/dev/null 2>&1 || true
    dc exec -T db rm -f "/tmp/fuelnet_verify_${TS}.dump" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

dc exec -T db pg_dump -U fuelnet -Fc -f "$CONTAINER_DUMP" fuelnet
dc cp "db:${CONTAINER_DUMP}" "$DUMP_FILE"
dc exec -T db rm -f "$CONTAINER_DUMP"
echo "Backup saved: $DUMP_FILE"

if [[ "$VERIFY_RESTORE" == "true" ]]; then
  VERIFY_DUMP="/tmp/fuelnet_verify_${TS}.dump"
  dc cp "$DUMP_FILE" "db:${VERIFY_DUMP}"
  dc exec -T db psql -U fuelnet -d postgres -c "DROP DATABASE IF EXISTS ${VERIFY_DB};"
  dc exec -T db psql -U fuelnet -d postgres -c "CREATE DATABASE ${VERIFY_DB};"
  dc exec -T db psql -U fuelnet -d "$VERIFY_DB" -c "CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS pgcrypto;"
  dc exec -T db pg_restore -U fuelnet -d "$VERIFY_DB" --no-owner --no-privileges "$VERIFY_DUMP"

  STATIONS="$(dc exec -T db psql -U fuelnet -d "$VERIFY_DB" -tAc "SELECT COUNT(*) FROM fnp.stations;" | tr -d '[:space:]')"
  HOURLY="$(dc exec -T db psql -U fuelnet -d "$VERIFY_DB" -tAc "SELECT COUNT(*) FROM fnp.station_hourly_grade;" | tr -d '[:space:]')"
  CELLS="$(dc exec -T db psql -U fuelnet -d "$VERIFY_DB" -tAc "SELECT COUNT(*) FROM fnp.demand_cells;" | tr -d '[:space:]')"
  ROADS="$(dc exec -T db psql -U fuelnet -d "$VERIFY_DB" -tAc "SELECT COUNT(*) FROM fnp.road_segments;" | tr -d '[:space:]')"
  echo "Restore row counts -> stations=$STATIONS, station_hourly_grade=$HOURLY, demand_cells=$CELLS, road_segments=$ROADS"

  if [[ "$STATIONS" != "24" || "$HOURLY" != "155520" || "$CELLS" != "539" || "$ROADS" != "12266" ]]; then
    echo "ERROR: Row count mismatch in restored DB!" >&2
    exit 1
  fi
  echo "BACKUP & RESTORE VERIFICATION PASSED."
fi
