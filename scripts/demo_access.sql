-- Once, as the local database administrator. Never part of production migrations.
BEGIN;
DO $$
BEGIN
  IF current_database() NOT IN ('loadlens_demo','loadlens_demo_test')
     OR NOT coalesce(inet_server_addr() IN ('127.0.0.1','::1'),true) THEN
    RAISE EXCEPTION 'Dedicated local demo database required';
  END IF;
END $$;
CREATE SCHEMA loadlens_demo;
REVOKE ALL ON SCHEMA loadlens_demo FROM PUBLIC;
GRANT USAGE ON SCHEMA loadlens_demo TO loadlens_migrator;
CREATE VIEW loadlens_demo.identities WITH (security_barrier=true) AS
  SELECT split_part(email,'@',1) AS handle,id FROM auth.users
  WHERE email ~ '^(coach0[12]|athlete(0[1-9]|1[0-9]|20))@loadlens[.]invalid$'
    AND email_confirmed_at IS NOT NULL AND deleted_at IS NULL AND banned_until IS NULL;
CREATE TABLE loadlens_demo.manifest (
  version text PRIMARY KEY CHECK(version='synthetic-v1'),
  anchor date NOT NULL, identities uuid[] NOT NULL CHECK(cardinality(identities)=22)
);
GRANT SELECT ON loadlens_demo.identities TO loadlens_migrator;
GRANT SELECT,INSERT,DELETE ON loadlens_demo.manifest TO loadlens_migrator;
COMMIT;
