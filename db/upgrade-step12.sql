-- For a toolgate database made before Step 12, which db/init.sh won't touch
-- again. Makes what Step 12's db/roles.sql and db/toolgate.sql make on a new
-- database: the audit-service role and its empty audit schema. audit-service
-- then makes the new audit table with Flyway when it starts.
--
-- The old public.audit_log table is left as it was, so no history is lost.
-- Nothing writes to it any more.
--
-- Run it as the postgres superuser on the toolgate database, with the new
-- password from .env:
--   psql -v audit_password="$AUDIT_DB_PASSWORD" -d toolgate -f db/upgrade-step12.sql

CREATE ROLE toolgate_audit LOGIN PASSWORD :'audit_password';
CREATE SCHEMA audit AUTHORIZATION toolgate_audit;
GRANT USAGE ON SCHEMA audit TO toolgate_gateway;
GRANT CONNECT ON DATABASE toolgate TO toolgate_audit;
