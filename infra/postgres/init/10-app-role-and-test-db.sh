#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# PostgreSQL first-boot initialisation for local development (docker compose).
#
# The official postgres image runs scripts in /docker-entrypoint-initdb.d ONLY
# when the data volume is empty (first start). It runs them as $POSTGRES_USER,
# which is the schema owner used for Alembic migrations.
#
# This script:
#   1. Creates the least-privileged runtime role used by the API. It is NOT a
#      superuser and has NO BYPASSRLS, so row-level security policies apply.
#   2. Creates the test database used by the backend test suite.
#   3. Grants the runtime role DML-only access (no DDL, no TRUNCATE) to tables
#      that migrations create later, via default privileges.
#
# To re-run it (e.g. after changing passwords): `docker compose down -v`
# (WARNING: this deletes the local database volume).
# -----------------------------------------------------------------------------
set -euo pipefail

: "${POSTGRES_APP_USER:?POSTGRES_APP_USER must be set}"
: "${POSTGRES_APP_PASSWORD:?POSTGRES_APP_PASSWORD must be set}"
POSTGRES_TEST_DB="${POSTGRES_TEST_DB:-gymnexus_test}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set=app_user="$POSTGRES_APP_USER" \
  --set=app_password="$POSTGRES_APP_PASSWORD" \
  --set=owner="$POSTGRES_USER" \
  --set=test_db="$POSTGRES_TEST_DB" <<'EOSQL'
CREATE ROLE :"app_user" WITH LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE DATABASE :"test_db" OWNER :"owner";
EOSQL

for db in "$POSTGRES_DB" "$POSTGRES_TEST_DB"; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" \
    --set=app_user="$POSTGRES_APP_USER" \
    --set=owner="$POSTGRES_USER" \
    --set=db="$db" <<'EOSQL'
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO :"app_user";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"app_user";
EOSQL
done

echo "GymNexus: created runtime role '$POSTGRES_APP_USER' and test database '$POSTGRES_TEST_DB'."
