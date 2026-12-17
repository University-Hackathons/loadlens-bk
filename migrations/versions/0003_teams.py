"""Teams, private invitations, training locations and serialized membership changes."""

from alembic import op

revision = "0003_teams"
down_revision = "0002_accounts"

TABLES = ("teams", "team_memberships", "team_invitations", "training_venues", "membership_events")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE loadlens.teams (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
            name varchar NOT NULL, sport varchar NOT NULL, institution varchar NOT NULL,
            description varchar NOT NULL, athlete_limit integer NOT NULL CHECK (athlete_limit>0),
            archived_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE loadlens.team_memberships (
            team_id uuid REFERENCES loadlens.teams ON DELETE CASCADE,
            athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
            status varchar NOT NULL CHECK (status IN ('active','removed','left','archived')),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(team_id,athlete_id)
        )
    """)
    op.execute("""
        CREATE TABLE loadlens.team_invitations (
            id uuid PRIMARY KEY,
            team_id uuid NOT NULL REFERENCES loadlens.teams ON DELETE CASCADE,
            digest varchar NOT NULL CONSTRAINT uq_team_invitations_digest UNIQUE,
            expires_at timestamptz NOT NULL, revoked_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE loadlens.training_venues (
            id uuid PRIMARY KEY,
            team_id uuid NOT NULL REFERENCES loadlens.teams ON DELETE CASCADE,
            name varchar NOT NULL,
            latitude double precision NOT NULL CHECK(latitude BETWEEN -90 AND 90),
            longitude double precision NOT NULL CHECK(longitude BETWEEN -180 AND 180),
            timezone varchar NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE loadlens.membership_events (
            id serial PRIMARY KEY,
            team_id uuid NOT NULL REFERENCES loadlens.teams ON DELETE CASCADE,
            athlete_id uuid REFERENCES loadlens.profiles ON DELETE SET NULL,
            actor_id uuid REFERENCES loadlens.profiles ON DELETE SET NULL,
            status varchar NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    for table, column in zip(
        TABLES, ("owner_id", "athlete_id", "team_id", "team_id", "team_id"), strict=True
    ):
        op.execute(f"CREATE INDEX ix_loadlens_{table}_{column} ON loadlens.{table} ({column})")
        op.execute(f"ALTER TABLE loadlens.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{table} TO loadlens_migrator
            USING (true) WITH CHECK (true)""")

    op.execute("""
        CREATE FUNCTION loadlens.owns_team(tid uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT EXISTS (SELECT FROM loadlens.teams t JOIN loadlens.profiles p ON p.id=t.owner_id
                WHERE t.id=tid AND t.owner_id=loadlens.actor_id() AND p.role='coach'
                AND p.status='active' AND p.deletion_requested_at IS NULL)
        $$
    """)
    op.execute("""
        CREATE POLICY read_team ON loadlens.teams FOR SELECT TO loadlens_runtime USING (
            loadlens.owns_team(id) OR (archived_at IS NULL AND EXISTS (
                SELECT FROM loadlens.team_memberships m WHERE m.team_id=teams.id
                AND m.athlete_id=loadlens.actor_id() AND m.status='active')))
    """)
    op.execute("""
        CREATE POLICY create_team ON loadlens.teams FOR INSERT TO loadlens_runtime
        WITH CHECK (owner_id=loadlens.actor_id() AND EXISTS (
            SELECT FROM loadlens.profiles WHERE id=owner_id AND role='coach'
            AND status='active' AND deletion_requested_at IS NULL))
    """)
    op.execute("""
        CREATE POLICY edit_team ON loadlens.teams FOR UPDATE TO loadlens_runtime
        USING (loadlens.owns_team(id) AND archived_at IS NULL)
        WITH CHECK (owner_id=loadlens.actor_id())
    """)
    op.execute("""GRANT SELECT,INSERT,UPDATE(name,sport,institution,description,archived_at)
        ON loadlens.teams TO loadlens_runtime""")
    op.execute("""CREATE POLICY own_memberships ON loadlens.team_memberships
        FOR SELECT TO loadlens_runtime USING (
            athlete_id=loadlens.actor_id() OR loadlens.owns_team(team_id))""")
    op.execute("GRANT SELECT ON loadlens.team_memberships TO loadlens_runtime")
    for table in ("team_invitations", "training_venues"):
        op.execute(f"""CREATE POLICY manage ON loadlens.{table} TO loadlens_runtime
            USING (loadlens.owns_team(team_id) AND EXISTS (
                SELECT FROM loadlens.teams WHERE id=team_id AND archived_at IS NULL))""")
    op.execute("""CREATE POLICY member_venues ON loadlens.training_venues FOR SELECT
        TO loadlens_runtime USING (EXISTS (
            SELECT FROM loadlens.teams WHERE id=team_id AND archived_at IS NULL))""")
    op.execute("""GRANT SELECT,INSERT,DELETE,UPDATE(name,latitude,longitude,timezone)
        ON loadlens.training_venues TO loadlens_runtime""")
    op.execute("""GRANT SELECT(id,team_id,expires_at,revoked_at), INSERT, UPDATE(revoked_at)
        ON loadlens.team_invitations TO loadlens_runtime""")
    _membership_functions()
    for signature in (
        "owns_team(uuid)",
        "join_team(text)",
        "end_membership(uuid,uuid)",
        "team_roster(uuid)",
        "audit_membership()",
        "archive_team()",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION loadlens.{signature} FROM PUBLIC")
        if not signature.endswith("()"):
            op.execute(f"GRANT EXECUTE ON FUNCTION loadlens.{signature} TO loadlens_runtime")


def _membership_functions() -> None:
    op.execute("""
        CREATE FUNCTION loadlens.join_team(code_hash text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE
            actor uuid := loadlens.actor_id();
            target uuid;
            capacity integer;
            previous varchar;
        BEGIN
            IF NOT EXISTS(SELECT FROM loadlens.profiles WHERE id=actor AND role='athlete'
                AND status='active' AND deletion_requested_at IS NULL) THEN RETURN 'denied'; END IF;
            SELECT t.id,t.athlete_limit INTO target,capacity
            FROM loadlens.teams t JOIN loadlens.team_invitations i ON i.team_id=t.id
            JOIN loadlens.profiles owner ON owner.id=t.owner_id
            WHERE i.digest=code_hash AND t.archived_at IS NULL
                AND owner.role='coach' AND owner.status='active'
                AND owner.deletion_requested_at IS NULL FOR UPDATE OF t;
            -- Separate statements after acquiring the lock see the preceding commit
            -- under READ COMMITTED, including revocation through a different request.
            IF target IS NULL OR NOT EXISTS(SELECT FROM loadlens.team_invitations
                WHERE digest=code_hash AND team_id=target AND revoked_at IS NULL
                AND expires_at>clock_timestamp()) THEN RETURN 'invalid'; END IF;
            SELECT status INTO previous FROM loadlens.team_memberships
                WHERE team_id=target AND athlete_id=actor;
            IF previous='active' THEN RETURN 'duplicate'; END IF;
            IF previous='removed' THEN RETURN 'denied'; END IF;
            IF (SELECT count(*) FROM loadlens.team_memberships
                WHERE team_id=target AND status='active')>=capacity THEN RETURN 'full'; END IF;
            INSERT INTO loadlens.team_memberships(team_id,athlete_id,status)
                VALUES(target,actor,'active') ON CONFLICT(team_id,athlete_id) DO UPDATE
                SET status='active',updated_at=clock_timestamp();
            RETURN target::text;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION loadlens.end_membership(tid uuid, athlete uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF athlete IS DISTINCT FROM loadlens.actor_id() AND NOT loadlens.owns_team(tid)
                THEN RETURN false; END IF;
            PERFORM FROM loadlens.teams WHERE id=tid AND archived_at IS NULL FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            UPDATE loadlens.team_memberships SET updated_at=clock_timestamp(),
                status=CASE WHEN athlete=loadlens.actor_id() THEN 'left' ELSE 'removed' END
                WHERE team_id=tid AND athlete_id=athlete AND status='active';
            RETURN FOUND;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION loadlens.team_roster(tid uuid)
        RETURNS TABLE(athlete_id uuid,display_name varchar,status varchar,updated_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT m.athlete_id,p.display_name,m.status,m.updated_at
            FROM loadlens.team_memberships m JOIN loadlens.profiles p ON p.id=m.athlete_id
            WHERE m.team_id=tid AND (loadlens.owns_team(tid) OR m.athlete_id=loadlens.actor_id())
            ORDER BY p.display_name,m.athlete_id
        $$
    """)
    op.execute("""
        CREATE FUNCTION loadlens.audit_membership() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            INSERT INTO loadlens.membership_events(team_id,athlete_id,actor_id,status)
            VALUES(NEW.team_id,NEW.athlete_id,loadlens.actor_id(),NEW.status);
            RETURN NEW;
        END $$
    """)
    op.execute("""CREATE TRIGGER membership_change AFTER INSERT OR UPDATE OF status
        ON loadlens.team_memberships FOR EACH ROW EXECUTE FUNCTION loadlens.audit_membership()""")
    op.execute("""
        CREATE FUNCTION loadlens.archive_team() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            UPDATE loadlens.team_invitations SET revoked_at=NEW.archived_at
                WHERE team_id=NEW.id AND revoked_at IS NULL;
            UPDATE loadlens.team_memberships SET status='archived',updated_at=NEW.archived_at
                WHERE team_id=NEW.id AND status='active';
            RETURN NEW;
        END $$
    """)
    op.execute("""CREATE TRIGGER archive_team AFTER UPDATE OF archived_at ON loadlens.teams
        FOR EACH ROW WHEN (NEW.archived_at IS NOT NULL) EXECUTE FUNCTION loadlens.archive_team()""")


def downgrade() -> None:
    op.execute("DROP POLICY read_team ON loadlens.teams")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE loadlens.{table}")
    for signature in (
        "owns_team(uuid)",
        "join_team(text)",
        "end_membership(uuid,uuid)",
        "team_roster(uuid)",
        "audit_membership()",
        "archive_team()",
    ):
        op.execute(f"DROP FUNCTION loadlens.{signature}")
