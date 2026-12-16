-- Run once as the project administrator after bootstrap.sql. Keep this schema private.
-- The owner must be able to read the provider tables even if Auth enables RLS.
BEGIN;
GRANT USAGE ON SCHEMA auth TO loadlens_migrator;
GRANT REFERENCES(id) ON auth.users TO loadlens_migrator;
CREATE SCHEMA loadlens_identity;
REVOKE ALL ON SCHEMA loadlens_identity FROM PUBLIC;
GRANT USAGE ON SCHEMA loadlens_identity TO loadlens_migrator;

CREATE FUNCTION loadlens_identity.check_session(subject uuid, sid uuid)
RETURNS TABLE(verified boolean, fresh boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
AS $$
    SELECT u.email IS NOT NULL AND u.email_confirmed_at IS NOT NULL,
           s.created_at >= now() - interval '5 minutes'
    FROM auth.users u JOIN auth.sessions s ON u.id = s.user_id
    WHERE u.id = subject AND s.id = sid
      AND u.deleted_at IS NULL AND (u.banned_until IS NULL OR u.banned_until <= now())
      AND (s.not_after IS NULL OR s.not_after > now())
$$;
REVOKE ALL ON FUNCTION loadlens_identity.check_session(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION loadlens_identity.check_session(uuid, uuid) TO loadlens_migrator;
COMMIT;
