"""Supabase identity binding, profiles, and consent."""

from alembic import op

revision = "0002_accounts"
down_revision = "0001_request_context"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION loadlens.live_session(sid uuid)
        RETURNS TABLE(verified boolean, fresh boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
        AS $$
          SELECT * FROM loadlens_identity.check_session(loadlens.actor_id(), sid)
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION loadlens.live_session(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION loadlens.live_session(uuid) TO loadlens_runtime")
    op.execute("""
        CREATE TABLE loadlens.profiles (
            id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
            display_name varchar NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80),
            language varchar NOT NULL DEFAULT 'en' CHECK (language IN ('en','si','ta')),
            timezone varchar NOT NULL DEFAULT 'Asia/Colombo',
            role varchar NOT NULL DEFAULT 'athlete' CHECK (role IN ('athlete','coach','admin')),
            status varchar NOT NULL CHECK (status IN
                ('active','pending_guardian','pending_coach','disabled')),
            minor boolean NOT NULL,
            deletion_requested_at timestamptz,
            CHECK (NOT minor OR role = 'athlete')
        )
    """)
    op.execute("""
        CREATE TABLE loadlens.consents (
            profile_id uuid REFERENCES loadlens.profiles(id) ON DELETE CASCADE,
            kind varchar CHECK (kind IN ('self','assent','guardian')),
            version varchar NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            evidence_ref varchar,
            PRIMARY KEY(profile_id,kind,version),
            CHECK (kind <> 'guardian' OR evidence_ref IS NOT NULL)
        )
    """)
    for table, column in (("profiles", "id"), ("consents", "profile_id")):
        op.execute(f"ALTER TABLE loadlens.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{table} TO loadlens_migrator
                       USING (true) WITH CHECK (true)""")
        op.execute(f"""CREATE POLICY own_read ON loadlens.{table} FOR SELECT TO loadlens_runtime
                       USING ({column} = loadlens.actor_id())""")
        op.execute(f"GRANT SELECT ON loadlens.{table} TO loadlens_runtime")
    op.execute("""
        CREATE POLICY provision ON loadlens.profiles FOR INSERT TO loadlens_runtime
        WITH CHECK (id = loadlens.actor_id() AND role = 'athlete' AND
            ((minor AND status='pending_guardian') OR
             (NOT minor AND status IN ('active','pending_coach'))))
    """)
    op.execute("""
        CREATE POLICY own_change ON loadlens.profiles FOR UPDATE TO loadlens_runtime
        USING (id = loadlens.actor_id() AND status <> 'disabled' AND deletion_requested_at IS NULL)
        WITH CHECK (id = loadlens.actor_id())
    """)
    op.execute("""
        CREATE POLICY own_consent ON loadlens.consents FOR INSERT TO loadlens_runtime
        WITH CHECK (profile_id = loadlens.actor_id() AND kind IN ('self','assent'))
    """)
    op.execute("""GRANT INSERT(id,display_name,minor,status),
        UPDATE(display_name,language,timezone,deletion_requested_at)
        ON loadlens.profiles TO loadlens_runtime""")
    op.execute("""GRANT INSERT(profile_id,kind,version)
        ON loadlens.consents TO loadlens_runtime""")


def downgrade() -> None:
    op.execute("DROP TABLE loadlens.consents")
    op.execute("DROP TABLE loadlens.profiles")
    op.execute("DROP FUNCTION loadlens.live_session(uuid)")
