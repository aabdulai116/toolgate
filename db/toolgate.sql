-- The toolgate database: the audit log, and the agent rules that admin-api manages.

-- The audit log: one row for every tool call and every refused request.
-- Tool inputs are never stored, because they can hold private data. Only
-- their size in bytes is kept.

CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    time timestamptz NOT NULL DEFAULT now(),
    agent text,
    method text NOT NULL,
    tool text,
    outcome text NOT NULL CHECK (outcome IN ('allowed', 'blocked', 'error')),
    reason text,
    duration_ms double precision NOT NULL,
    input_bytes integer
);

-- The gateway may add rows and read them, but not change or delete them.
GRANT INSERT, SELECT ON audit_log TO toolgate_gateway;

-- The agent rules live in their own schema, owned by admin-api's role. admin-api
-- makes the tables itself with Flyway (services/admin-api/src/main/resources/db/migration),
-- so here we only make the empty schema and set who may read what goes in it.
CREATE SCHEMA admin AUTHORIZATION toolgate_admin;
GRANT USAGE ON SCHEMA admin TO toolgate_gateway;
-- Every table admin-api makes in that schema will be readable, not writable,
-- by the gateway. It reads the rules from there every 10 seconds.
ALTER DEFAULT PRIVILEGES FOR ROLE toolgate_admin IN SCHEMA admin GRANT SELECT ON TABLES TO toolgate_gateway;

-- Only our two roles may connect, and nobody but the owner may create tables
-- outside the admin schema.
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO toolgate_gateway, toolgate_admin', current_database());
END
$$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
