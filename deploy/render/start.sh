#!/bin/sh
# Render start command: initialise the database on first boot, then run the API.
set -eu
PSQL_URL=$(printf '%s' "$DATABASE_URL" | sed -e 's#^postgresql+psycopg://#postgresql://#' -e 's#^postgres://#postgresql://#')

echo "waiting for database..."
for i in $(seq 1 60); do
  psql "$PSQL_URL" -qtAc "SELECT 1" >/dev/null 2>&1 && break
  sleep 2
done

if [ "$(psql "$PSQL_URL" -qtAc "SELECT to_regclass('public.agricultural_plots') IS NOT NULL")" != "t" ]; then
  echo "empty database: creating schema and loading SYNTHETIC demonstration data"
  psql "$PSQL_URL" -v ON_ERROR_STOP=1 -q -f ${APP_DIR:-/app}/database/init/01_schema.sql
  psql "$PSQL_URL" -v ON_ERROR_STOP=1 -q -f ${APP_DIR:-/app}/database/init/02_views.sql
  if [ "${LOAD_SYNTHETIC_DATA:-true}" = "true" ]; then
    psql "$PSQL_URL" -v ON_ERROR_STOP=1 -q -v datadir="$DATA_DIR/synthetic" -f ${APP_DIR:-/app}/database/seed/03_seed_synthetic.sql
  fi
else
  echo "database already initialised"
fi

cd "${BACKEND_DIR:-/app}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" --proxy-headers --forwarded-allow-ips='*'
