"""Daily wellness checks, retry keys and opt-in team score access."""

from alembic import op

revision = "0007_wellness_logs"
down_revision = "0006_training_plans"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE loadlens.wellness_logs (
            id uuid PRIMARY KEY,
            athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
            wellness_date date NOT NULL,
            sleep_quality integer NOT NULL CHECK (sleep_quality BETWEEN 1 AND 5),
            muscle_soreness integer NOT NULL CHECK (muscle_soreness BETWEEN 1 AND 5),
            fatigue integer NOT NULL CHECK (fatigue BETWEEN 1 AND 5),
            stress integer NOT NULL CHECK (stress BETWEEN 1 AND 5),
            mood integer NOT NULL CHECK (mood BETWEEN 1 AND 5),
            notes varchar CHECK (length(notes)<=1000),
            shared_team_id uuid REFERENCES loadlens.teams ON DELETE SET NULL,
            idempotency_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_wellness_day UNIQUE(athlete_id, wellness_date)
        )
    """)
    op.execute("""CREATE INDEX ix_wellness_shared ON loadlens.wellness_logs
        (shared_team_id, wellness_date, athlete_id)""")
    op.execute("""
        CREATE TABLE loadlens.wellness_submissions (
            athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
            idempotency_id uuid,
            wellness_date date NOT NULL,
            digest varchar NOT NULL,
            PRIMARY KEY (athlete_id, idempotency_id)
        )
    """)
    for table in ("wellness_logs", "wellness_submissions"):
        op.execute(f"ALTER TABLE loadlens.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{table} TO loadlens_migrator
            USING (true) WITH CHECK (true)""")
        op.execute(f"""CREATE POLICY athlete ON loadlens.{table} TO loadlens_runtime
            USING (athlete_id=loadlens.actor_id() AND EXISTS (
                SELECT FROM loadlens.profiles WHERE id=loadlens.actor_id()
                AND role='athlete' AND status='active' AND deletion_requested_at IS NULL))""")
        op.execute(f"GRANT SELECT, INSERT ON loadlens.{table} TO loadlens_runtime")
    op.execute("""GRANT UPDATE(sleep_quality,muscle_soreness,fatigue,stress,mood,
        notes,shared_team_id,idempotency_id,updated_at)
        ON loadlens.wellness_logs TO loadlens_runtime""")
    op.execute("""CREATE POLICY valid_share ON loadlens.wellness_logs AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (
            shared_team_id IS NULL OR EXISTS (
                SELECT FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
                WHERE m.team_id=wellness_logs.shared_team_id AND m.athlete_id=loadlens.actor_id()
                AND m.status='active' AND t.archived_at IS NULL))""")
    # Owner-executed view. Keep the projection explicit to exclude private fields.
    op.execute("""
        CREATE VIEW loadlens.coach_wellness_logs WITH (security_barrier=true) AS
        SELECT w.shared_team_id,w.athlete_id,w.wellness_date,w.sleep_quality,
               w.muscle_soreness,w.fatigue,w.stress,w.mood
        FROM loadlens.wellness_logs w
        JOIN loadlens.teams t ON t.id=w.shared_team_id
        JOIN loadlens.team_memberships m ON m.team_id=t.id AND m.athlete_id=w.athlete_id
        JOIN loadlens.profiles p ON p.id=w.athlete_id
        WHERE loadlens.owns_team(t.id) AND t.archived_at IS NULL AND m.status='active'
            AND m.updated_at <= w.updated_at
            AND p.role='athlete' AND p.status='active' AND p.deletion_requested_at IS NULL
            AND (SELECT count(*) FROM loadlens.consents c
                WHERE c.profile_id=p.id AND c.version='v1' AND
                ((p.minor AND c.kind IN ('guardian','assent')) OR
                 (NOT p.minor AND c.kind='self'))) = CASE WHEN p.minor THEN 2 ELSE 1 END
    """)
    op.execute("GRANT SELECT ON loadlens.coach_wellness_logs TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP VIEW loadlens.coach_wellness_logs")
    op.execute("DROP TABLE loadlens.wellness_submissions, loadlens.wellness_logs")
