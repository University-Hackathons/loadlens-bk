"""Allow athletes to select a training session assigned to them."""

from alembic import op

revision = "0006_training_plans"
down_revision = "0005_training_logs"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE loadlens.planned_sessions (
            id uuid PRIMARY KEY,
            athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
            title varchar NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
            session_at timestamptz NOT NULL
        )
    """)
    op.execute(
        "CREATE INDEX ix_loadlens_planned_sessions_athlete_id "
        "ON loadlens.planned_sessions (athlete_id)"
    )
    op.execute("ALTER TABLE loadlens.planned_sessions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE loadlens.planned_sessions FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY operator ON loadlens.planned_sessions TO loadlens_migrator
                   USING (true) WITH CHECK (true)""")
    op.execute("""CREATE POLICY athlete_read ON loadlens.planned_sessions FOR SELECT
                   TO loadlens_runtime USING (athlete_id = loadlens.actor_id())""")
    op.execute("GRANT SELECT ON loadlens.planned_sessions TO loadlens_runtime")
    op.execute("""ALTER TABLE loadlens.training_logs ADD CONSTRAINT fk_training_plan
        FOREIGN KEY (planned_session_id) REFERENCES loadlens.planned_sessions ON DELETE SET NULL""")
    op.execute("""CREATE POLICY valid_plan ON loadlens.training_logs AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (planned_session_id IS NULL OR EXISTS (
            SELECT FROM loadlens.planned_sessions p WHERE p.id=training_logs.planned_session_id
            AND p.athlete_id=loadlens.actor_id()))""")


def downgrade() -> None:
    op.execute("DROP POLICY valid_plan ON loadlens.training_logs")
    op.execute("ALTER TABLE loadlens.training_logs DROP CONSTRAINT fk_training_plan")
    op.execute("DROP TABLE loadlens.planned_sessions")
