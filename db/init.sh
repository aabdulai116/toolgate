#!/bin/sh
# Postgres runs this once, the first time it starts with an empty data volume.
# It makes the four login roles and the two databases. To run it again,
# remove the volume: docker compose down -v
set -eu

# Fail at once with a clear message instead of creating roles with no password.
: "${GATEWAY_DB_PASSWORD:?set GATEWAY_DB_PASSWORD in .env}"
: "${SQL_READER_DB_PASSWORD:?set SQL_READER_DB_PASSWORD in .env}"
: "${ADMIN_DB_PASSWORD:?set ADMIN_DB_PASSWORD in .env}"
: "${AUDIT_DB_PASSWORD:?set AUDIT_DB_PASSWORD in .env}"

run_psql() {
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --no-password "$@"
}

run_psql --dbname postgres \
    -v gateway_password="$GATEWAY_DB_PASSWORD" \
    -v reader_password="$SQL_READER_DB_PASSWORD" \
    -v admin_password="$ADMIN_DB_PASSWORD" \
    -v audit_password="$AUDIT_DB_PASSWORD" \
    -f /toolgate-db/roles.sql
run_psql --dbname postgres -c "CREATE DATABASE shop" -c "CREATE DATABASE toolgate"
run_psql --dbname shop -f /toolgate-db/shop.sql
run_psql --dbname toolgate -f /toolgate-db/toolgate.sql
