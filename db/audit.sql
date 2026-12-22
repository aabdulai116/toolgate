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

-- Only the gateway may connect, and nobody but the owner may create tables.
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO toolgate_gateway', current_database());
END
$$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
