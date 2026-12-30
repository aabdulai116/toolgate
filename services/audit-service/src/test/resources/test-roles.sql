-- The audit migration grants the gateway's role rights on the table, so the
-- role has to exist, as it does in the real database (db/roles.sql).
CREATE ROLE toolgate_gateway NOLOGIN;
