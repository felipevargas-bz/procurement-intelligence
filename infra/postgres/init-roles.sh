#!/bin/sh
set -eu
export MIGRATION_PASSWORD="$(cat /run/secrets/db_migration)"
export RUNTIME_PASSWORD="$(cat /run/secrets/db_runtime)"
psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv migration_password MIGRATION_PASSWORD
\getenv runtime_password RUNTIME_PASSWORD
CREATE ROLE procurement_migration LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB PASSWORD :'migration_password';
CREATE ROLE procurement_runtime LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB PASSWORD :'runtime_password';
REVOKE ALL ON DATABASE procurement FROM PUBLIC;
GRANT CONNECT ON DATABASE procurement TO procurement_migration, procurement_runtime;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO procurement_migration;
GRANT USAGE ON SCHEMA public TO procurement_runtime;
SQL
