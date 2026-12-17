"""Store venue assessment evidence separately from readiness."""

from alembic import op

revision = "0011_heat"
down_revision = "0010_coach_risk"


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.heat_assessments (
        id uuid PRIMARY KEY,
        venue_id uuid NOT NULL REFERENCES loadlens.training_venues ON DELETE CASCADE,
        assessed_at timestamptz NOT NULL,
        payload jsonb NOT NULL
    )""")
    op.execute("""CREATE INDEX ix_heat_venue_history
        ON loadlens.heat_assessments(venue_id,assessed_at,id)""")
    op.execute("ALTER TABLE loadlens.heat_assessments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE loadlens.heat_assessments FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY operator ON loadlens.heat_assessments TO loadlens_migrator
        USING (true) WITH CHECK (true)""")
    op.execute("""CREATE POLICY owner_history ON loadlens.heat_assessments TO loadlens_runtime
        USING (EXISTS (SELECT FROM loadlens.training_venues v
        JOIN loadlens.teams t ON t.id=v.team_id
        WHERE v.id=heat_assessments.venue_id AND t.archived_at IS NULL
        AND loadlens.owns_team(t.id)))""")
    op.execute("GRANT SELECT, INSERT ON loadlens.heat_assessments TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP TABLE loadlens.heat_assessments")
