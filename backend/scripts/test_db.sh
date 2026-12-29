#!/usr/bin/env bash
# Start a throw-away PostGIS on port 5433, initialised exactly like docker-compose does.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
docker rm -f agri-test-db >/dev/null 2>&1 || true
docker run -d --name agri-test-db -e POSTGRES_USER=agri -e POSTGRES_PASSWORD=agri -e POSTGRES_DB=agri -p 5433:5432 \
  -v "$ROOT/database/init/01_schema.sql:/docker-entrypoint-initdb.d/01_schema.sql:ro" \
  -v "$ROOT/database/init/02_views.sql:/docker-entrypoint-initdb.d/02_views.sql:ro" \
  -v "$ROOT/database/seed/03_seed_synthetic.sql:/docker-entrypoint-initdb.d/03_seed_synthetic.sql:ro" \
  -v "$ROOT/database/init/04_research_schema.sql:/docker-entrypoint-initdb.d/04_research_schema.sql:ro" \
  -v "$ROOT/data/synthetic:/seed-data:ro" postgis/postgis:16-3.4 >/dev/null
echo -n "waiting for seed"
for _ in $(seq 1 90); do
  if docker logs agri-test-db 2>&1 | grep -q "PostgreSQL init process complete"; then
    sleep 3; echo " ready: postgresql+psycopg://agri:agri@localhost:5433/agri"; exit 0
  fi
  echo -n "."; sleep 2
done
echo "timed out"; exit 1
