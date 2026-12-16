-- Disposable PostgreSQL only. Stand-in for the provider-owned schema.
CREATE SCHEMA auth;
CREATE TABLE auth.users(id uuid PRIMARY KEY, email text, email_confirmed_at timestamptz,
    banned_until timestamptz, deleted_at timestamptz);
CREATE TABLE auth.sessions(id uuid PRIMARY KEY, user_id uuid REFERENCES auth.users ON DELETE CASCADE,
    created_at timestamptz DEFAULT now(), not_after timestamptz);
GRANT SELECT, INSERT, UPDATE, DELETE ON auth.users, auth.sessions TO loadlens_migrator;
