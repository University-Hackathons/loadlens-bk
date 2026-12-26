-- Optional standalone PostgreSQL sandbox only. Never run against Supabase.
\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
  IF current_database() NOT IN ('loadlens_demo','loadlens_demo_test')
     OR NOT coalesce(inet_server_addr() IN ('127.0.0.1','::1'),true)
     OR to_regnamespace('auth') IS NOT NULL THEN
    RAISE EXCEPTION 'Expected empty local demo database without Auth';
  END IF;
END $$;
\ir ../tests/auth_schema.sql
INSERT INTO auth.users(id,email,email_confirmed_at)
SELECT ('50a1e551-785a-4e37-8888-'||lpad(i::text,12,'0'))::uuid,
       CASE WHEN i<=2 THEN 'coach'||lpad(i::text,2,'0')
            ELSE 'athlete'||lpad((i-2)::text,2,'0') END||'@loadlens.invalid',now()
FROM generate_series(1,22) AS i;
COMMIT;
