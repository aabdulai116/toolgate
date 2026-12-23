-- The agent rules that admin-api manages and the gateway reads.
-- Flyway runs this once per database, inside the admin schema.

CREATE TABLE agents (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name             text NOT NULL UNIQUE
                     CHECK (name ~ '^[a-z][a-z0-9-]{0,63}$'),
    calls_per_minute integer NOT NULL
                     CHECK (calls_per_minute BETWEEN 1 AND 100000),
    created_at       timestamptz NOT NULL DEFAULT now()
);

-- Only a SHA-256 hash of each key is kept, never the key itself.
-- A key is never deleted, only turned off, so the history stays.
CREATE TABLE agent_keys (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    agent_id      bigint NOT NULL REFERENCES agents (id),
    key_sha256    text NOT NULL UNIQUE
                  CHECK (key_sha256 ~ '^[0-9a-f]{64}$'),
    created_at    timestamptz NOT NULL DEFAULT now(),
    turned_off_at timestamptz
);

-- Tool names or patterns like notes_*, matched by the gateway with
-- Python's fnmatchcase. Brackets are left out on purpose: they are
-- rarely needed, and "[!...]" patterns are easy to get wrong.
CREATE TABLE agent_tools (
    agent_id bigint NOT NULL REFERENCES agents (id),
    pattern  text NOT NULL
             CHECK (pattern ~ '^[A-Za-z0-9_.*?-]{1,100}$'),
    PRIMARY KEY (agent_id, pattern)
);

-- One row for every change made through the API.
CREATE TABLE admin_log (
    id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    time   timestamptz NOT NULL DEFAULT now(),
    action text NOT NULL,
    agent  text NOT NULL,
    detail text NOT NULL
);
