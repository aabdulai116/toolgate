-- The four roles the services log in as. None is a superuser.

-- The gateway writes audit rows and reads the agent rules (see toolgate.sql).
CREATE ROLE toolgate_gateway LOGIN PASSWORD :'gateway_password';

-- admin-api owns the agent rules: it makes their tables (through Flyway) and
-- changes them. It gets nothing else (see toolgate.sql).
CREATE ROLE toolgate_admin LOGIN PASSWORD :'admin_password';

-- audit-service owns the audit log: it makes the table (through Flyway),
-- saves the events from the Redis stream, and answers searches.
CREATE ROLE toolgate_audit LOGIN PASSWORD :'audit_password';

-- sql-server runs questions from agents, so it gets the least: read only,
-- with time limits set on the role itself. sql-server sets them too; these
-- still hold if that code is ever wrong.
CREATE ROLE sql_reader LOGIN PASSWORD :'reader_password' CONNECTION LIMIT 20;
ALTER ROLE sql_reader SET default_transaction_read_only = on;
ALTER ROLE sql_reader SET statement_timeout = '2s';
ALTER ROLE sql_reader SET idle_in_transaction_session_timeout = '5s';

-- By default every role may connect to every database. Only the superuser
-- needs this one.
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
