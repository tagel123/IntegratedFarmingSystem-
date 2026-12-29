#!/bin/sh
# Container start command (Render, Vercel container runtime): initialise the database on
# first boot, apply the research schema, then run the API.
set -eu
fail() { echo "STARTUP ERROR: $*" >&2; exit 1; }
# app tables live in `public`; pin it so a user/schema named "agri" cannot shadow them
export PGOPTIONS="-c search_path=public -c client_min_messages=warning"

# Neon / Vercel Postgres integrations provide pooled and direct URLs; prefer the direct one
DATABASE_URL="${DATABASE_URL_UNPOOLED:-${POSTGRES_URL_NON_POOLING:-${DATABASE_URL:-${POSTGRES_URL:-}}}}"
export DATABASE_URL
[ -n "$DATABASE_URL" ] || fail "DATABASE_URL is not set. In Render: create a PostgreSQL database (same region), \
copy its *Internal Database URL*, and add it to this web service under Environment as DATABASE_URL. \
(Render Blueprint / Vercel Neon integration set this automatically.)"
case "$DATABASE_URL" in
  postgres://*|postgresql://*|postgresql+psycopg://*) ;;
  *) fail "DATABASE_URL must start with postgresql:// (got '$(printf '%s' "$DATABASE_URL" | cut -c1-15)...')" ;;
esac
[ -n "${JWT_SECRET:-}" ] || echo "WARNING: JWT_SECRET is not set; using an insecure development default. Set it under Environment." >&2

PSQL_URL=$(printf '%s' "$DATABASE_URL" | sed -e 's#^postgresql+psycopg://#postgresql://#' -e 's#^postgres://#postgresql://#')

echo "waiting for database..."
ok=0
for i in $(seq 1 60); do
  if psql "$PSQL_URL" -qtAc "SELECT 1" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
if [ "$ok" != 1 ]; then
  psql "$PSQL_URL" -qtAc "SELECT 1" 2>&1 | sed 's/^/  psql: /' >&2 || true
  fail "cannot reach the database after 2 minutes. Use the database's Internal URL and make sure it is in the same region as this service."
fi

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

# research schema (ref/farm/rs/agri/model): idempotent, so existing databases pick up changes on every deploy
echo "applying research schema"
psql "$PSQL_URL" -v ON_ERROR_STOP=1 -q -f ${APP_DIR:-/app}/database/init/04_research_schema.sql

cd "${BACKEND_DIR:-/app}"
# Render sets PORT; Vercel container runtime routes to port 80 unless PORT is set
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-80}" --proxy-headers --forwarded-allow-ips='*'
