"""Athlete-owned training history and restricted team summaries."""

from alembic import op

revision = "0005_training_logs"
down_revision = "0004_team_coach"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE loadlens.training_logs (
            id uuid PRIMARY KEY,
            athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
            team_id uuid REFERENCES loadlens.teams ON DELETE SET NULL,
            planned_session_id uuid,
            session_at timestamptz NOT NULL CHECK (session_at <= clock_timestamp()),
            activity varchar NOT NULL CHECK (activity IN
                ('practice','strength','conditioning','competition','recovery','other')),
            duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 1 AND 720),
            rpe integer NOT NULL CHECK (rpe BETWEEN 0 AND 10),
            session_load integer GENERATED ALWAYS AS (duration_minutes * rpe) STORED NOT NULL,
            notes varchar CHECK (length(notes) <= 1000),
            idempotency_id uuid NOT NULL,
            submission_hash varchar NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_training_submission UNIQUE (athlete_id,idempotency_id)
        )
    """)
    for name, column in (("history", "athlete_id"), ("team", "team_id")):
        op.execute(f"""CREATE INDEX ix_training_{name}
            ON loadlens.training_logs ({column},session_at,id)""")
    op.execute("""
        CREATE TABLE loadlens.deleted_training_submissions (
            athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
            idempotency_id uuid, PRIMARY KEY (athlete_id,idempotency_id)
        )
    """)
    for table in ("training_logs", "deleted_training_submissions"):
        op.execute(f"ALTER TABLE loadlens.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{table} TO loadlens_migrator
            USING (true) WITH CHECK (true)""")
        op.execute(f"""CREATE POLICY athlete ON loadlens.{table} TO loadlens_runtime
            USING (athlete_id=loadlens.actor_id() AND EXISTS (
                SELECT FROM loadlens.profiles WHERE id=loadlens.actor_id() AND role='athlete'
                AND status='active' AND deletion_requested_at IS NULL))""")
    op.execute("""CREATE POLICY valid_team ON loadlens.training_logs AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (
            team_id IS NULL OR EXISTS (
                SELECT FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
                WHERE m.team_id=training_logs.team_id AND m.athlete_id=loadlens.actor_id()
                AND m.status='active' AND t.archived_at IS NULL))""")
    op.execute("""GRANT SELECT, INSERT, DELETE, UPDATE(team_id,planned_session_id,
        session_at,activity,duration_minutes,rpe,notes,updated_at)
        ON loadlens.training_logs TO loadlens_runtime""")
    op.execute("""GRANT SELECT, INSERT ON loadlens.deleted_training_submissions
        TO loadlens_runtime""")
    # Membership changes lock this same team row FOR UPDATE before changing membership.
    op.execute("""
        CREATE FUNCTION loadlens.lock_training_team(tid uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM FROM loadlens.teams WHERE id=tid AND archived_at IS NULL FOR SHARE;
            RETURN FOUND AND EXISTS (SELECT FROM loadlens.team_memberships
                WHERE team_id=tid AND athlete_id=loadlens.actor_id() AND status='active');
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION loadlens.lock_training_team(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION loadlens.lock_training_team(uuid) TO loadlens_runtime")
    # The view runs as the migration owner. Explicit predicates and projection are essential.
    op.execute("""
        CREATE VIEW loadlens.coach_training_logs WITH (security_barrier=true) AS
        SELECT l.id,l.team_id,l.athlete_id,l.session_at,l.activity,l.duration_minutes,l.rpe,
               l.session_load,l.created_at,l.updated_at
        FROM loadlens.training_logs l
        JOIN loadlens.teams t ON t.id=l.team_id
        JOIN loadlens.team_memberships m ON m.team_id=t.id AND m.athlete_id=l.athlete_id
        JOIN loadlens.profiles p ON p.id=l.athlete_id
        WHERE loadlens.owns_team(t.id) AND t.archived_at IS NULL AND m.status='active'
            AND p.role='athlete' AND p.status='active' AND p.deletion_requested_at IS NULL
            AND (SELECT count(*) FROM loadlens.consents c
                WHERE c.profile_id=p.id AND c.version='v1' AND
                ((p.minor AND c.kind IN ('guardian','assent')) OR
                 (NOT p.minor AND c.kind='self'))) = CASE WHEN p.minor THEN 2 ELSE 1 END
    """)
    op.execute("GRANT SELECT ON loadlens.coach_training_logs TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP VIEW loadlens.coach_training_logs")
    op.execute("DROP FUNCTION loadlens.lock_training_team(uuid)")
    op.execute("DROP TABLE loadlens.deleted_training_submissions, loadlens.training_logs")
