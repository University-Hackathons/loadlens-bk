"""Append-only coach reviews scoped to current team membership."""

from alembic import op

revision = "0010_coach_risk"
down_revision = "0009_readiness"


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.coach_risk_actions (
        id uuid PRIMARY KEY,
        team_id uuid NOT NULL REFERENCES loadlens.teams ON DELETE CASCADE,
        coach_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        kind varchar NOT NULL,
        day date, flag_id varchar, note varchar, follow_up_date date,
        CONSTRAINT uq_coach_flag_event UNIQUE(team_id,flag_id,kind),
        CHECK (
            (kind IN ('review','acknowledge') AND day IS NOT NULL AND flag_id IS NOT NULL
             AND flag_id ~ '^[a-f0-9]{64}$' AND note IS NULL AND follow_up_date IS NULL)
            OR (kind IN ('adjustment','follow_up') AND day IS NULL AND flag_id IS NULL
             AND note IS NOT NULL AND length(trim(note)) BETWEEN 1 AND 1000)
        )
    )""")
    op.execute("ALTER TABLE loadlens.coach_risk_actions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE loadlens.coach_risk_actions FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY operator ON loadlens.coach_risk_actions TO loadlens_migrator
                   USING (true) WITH CHECK (true)""")
    op.execute("""CREATE POLICY scoped_review ON loadlens.coach_risk_actions
        TO loadlens_runtime USING (coach_id=loadlens.actor_id() AND EXISTS (
          SELECT FROM loadlens.analytics_members AS m
          WHERE m.team_id=coach_risk_actions.team_id AND m.athlete_id=coach_risk_actions.athlete_id
          AND coach_risk_actions.recorded_at>=m.updated_at
        ))""")
    op.execute("GRANT SELECT, INSERT ON loadlens.coach_risk_actions TO loadlens_runtime")
    op.execute("""CREATE INDEX ix_coach_actions_history
                  ON loadlens.coach_risk_actions(team_id,athlete_id,recorded_at,id)""")
    op.execute("CREATE INDEX ix_rest_team_day ON loadlens.rest_days(shared_team_id,day,athlete_id)")


def downgrade() -> None:
    op.execute("DROP INDEX loadlens.ix_rest_team_day")
    op.execute("DROP TABLE loadlens.coach_risk_actions")
