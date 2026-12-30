#!/usr/bin/env bash
# Writes a .env with fresh random tokens and passwords, for
# CI runs. They exist only for that run. Refuses to replace an existing .env,
# so it can't wipe out the one on your computer.
set -euo pipefail

cd "$(dirname "$0")/.."
if [ -e .env ]; then
  echo ".env already exists; not replacing it" >&2
  exit 1
fi

# Only the owner can read the file.
umask 077
{
  echo "ADMIN_TOKEN=$(openssl rand -hex 32)"
  echo "AUDIT_TOKEN=$(openssl rand -hex 32)"
  for name in POSTGRES_PASSWORD GATEWAY_DB_PASSWORD SQL_READER_DB_PASSWORD ADMIN_DB_PASSWORD AUDIT_DB_PASSWORD REDIS_PASSWORD GRAFANA_ADMIN_PASSWORD; do
    echo "$name=$(openssl rand -hex 24)"
  done
} > .env
