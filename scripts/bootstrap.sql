-- Once per fresh cluster, as a provisioning administrator. Set distinct passwords
-- separately with psql's \password. Neither role starts with a password.
BEGIN;
CREATE ROLE loadlens_migrator LOGIN NOINHERIT;
CREATE ROLE loadlens_runtime LOGIN NOINHERIT;

GRANT loadlens_migrator TO CURRENT_USER;
CREATE SCHEMA loadlens AUTHORIZATION loadlens_migrator;
REVOKE ALL ON SCHEMA loadlens FROM PUBLIC;
GRANT USAGE ON SCHEMA loadlens TO loadlens_runtime;
REVOKE loadlens_migrator FROM CURRENT_USER;
COMMIT;
