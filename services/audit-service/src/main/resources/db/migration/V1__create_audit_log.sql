-- The audit log: one row for every tool call and every refused request.
-- Flyway runs this once per database, inside the audit schema.
-- Tool inputs are never stored, because they can hold private data. Only
-- their size in bytes is kept.

CREATE TABLE audit_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Made by the gateway for each call. UNIQUE is what makes saving the same
    -- event twice harmless: the second insert does nothing.
    call_id     uuid NOT NULL UNIQUE,
    -- When the call happened, set by the gateway.
    time        timestamptz NOT NULL,
    agent       text,
    method      text NOT NULL,
    tool        text,
    outcome     text NOT NULL CHECK (outcome IN ('allowed', 'blocked', 'error')),
    reason      text,
    duration_ms double precision NOT NULL,
    input_bytes integer,
    -- When the row reached Postgres. saved_at minus time is how late the
    -- queue made it.
    saved_at    timestamptz NOT NULL DEFAULT now()
);

-- Searches go newest first and page by (time, id).
CREATE INDEX audit_log_time_id ON audit_log (time DESC, id DESC);

-- The gateway adds rows itself only when Redis can't take an entry, and its
-- tests read them back. It may not change or delete them.
GRANT INSERT, SELECT ON audit_log TO toolgate_gateway;
