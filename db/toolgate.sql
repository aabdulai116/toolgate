-- The toolgate database: the audit log that audit-service manages, and the
-- agent rules that admin-api manages.

-- The audit log lives in its own schema, owned by audit-service's role.
-- audit-service makes the table itself with Flyway
-- (services/audit-service/src/main/resources/db/migration). Tool inputs are
-- never stored there, only their size.
CREATE SCHEMA audit AUTHORIZATION toolgate_audit;
GRANT USAGE ON SCHEMA audit TO toolgate_gateway;
-- The gateway's rights on the table itself are granted by audit-service's
-- migration, on that one table only. A default privilege here would also
-- cover Flyway's own history table in the same schema.

-- The agent rules live in their own schema, owned by admin-api's role. admin-api
-- makes the tables itself with Flyway (services/admin-api/src/main/resources/db/migration),
-- so here we only make the empty schema and set who may read what goes in it.
CREATE SCHEMA admin AUTHORIZATION toolgate_admin;
GRANT USAGE ON SCHEMA admin TO toolgate_gateway;
-- Every table admin-api makes in that schema will be readable, not writable,
-- by the gateway. It reads the rules from there every 10 seconds.
ALTER DEFAULT PRIVILEGES FOR ROLE toolgate_admin IN SCHEMA admin GRANT SELECT ON TABLES TO toolgate_gateway;

-- Only our three roles may connect, and nobody but the owner may create tables
-- outside the admin and audit schemas.
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO toolgate_gateway, toolgate_admin, toolgate_audit', current_database());
END
$$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
