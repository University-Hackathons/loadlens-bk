"""Restricted assignment completion view, offline rollups and export audit."""

from alembic import op

revision = "0016_reports"
down_revision = "0015_sync"


def upgrade() -> None:
    op.execute("""CREATE VIEW loadlens.report_assignments WITH (security_barrier=true) AS
        SELECT p.team_id,a.athlete_id,p.session_at,
            p.session_at+make_interval(mins=>coalesce(a.duration_minutes,p.duration_minutes))
              AS ends_at,
            EXISTS (SELECT FROM loadlens.training_logs l WHERE l.planned_session_id=p.id
              AND l.athlete_id=a.athlete_id AND l.team_id=p.team_id) AS logged
        FROM loadlens.athlete_session_assignments a
        JOIN loadlens.planned_sessions p ON p.id=a.planned_session_id
        JOIN loadlens.teams t ON t.id=p.team_id
        JOIN loadlens.team_memberships m ON m.athlete_id=a.athlete_id AND m.team_id=p.team_id
        WHERE t.archived_at IS NULL AND m.status='active' AND m.updated_at<=a.assigned_at
        AND p.status IN ('scheduled','completed') AND
          (a.athlete_id=loadlens.actor_id() OR EXISTS (
            SELECT FROM loadlens.analytics_members am
            WHERE am.team_id=p.team_id AND am.athlete_id=a.athlete_id))""")
    op.execute("GRANT SELECT ON loadlens.report_assignments TO loadlens_runtime")
    op.execute("""CREATE TABLE loadlens.report_exports(
        id uuid PRIMARY KEY,actor_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        team_id uuid,start date NOT NULL,until date NOT NULL CHECK(until>start),
        period varchar NOT NULL CHECK(period IN ('week','range','season')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("""CREATE INDEX ix_report_export_actor ON loadlens.report_exports
        (actor_id,created_at)""")
    op.execute("""CREATE TABLE loadlens.weekly_reports(
        actor_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
        scope_id uuid,week_start date,team_id uuid REFERENCES loadlens.teams ON DELETE CASCADE,
        sessions integer NOT NULL,total_load integer,
        assigned integer NOT NULL,logged integer NOT NULL,
        PRIMARY KEY(actor_id,scope_id,week_start),
        CHECK(scope_id=coalesce(team_id,actor_id)))""")
    for name in ("weekly_reports", "report_exports"):
        op.execute(f"ALTER TABLE loadlens.{name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{name} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{name} TO loadlens_migrator
            USING(true) WITH CHECK(true)""")
    op.execute("""CREATE POLICY audit ON loadlens.report_exports FOR INSERT TO loadlens_runtime
        WITH CHECK(actor_id=loadlens.actor_id() AND
            (team_id IS NULL OR loadlens.owns_team(team_id)))""")
    op.execute("GRANT INSERT ON loadlens.report_exports TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP TABLE loadlens.weekly_reports,loadlens.report_exports")
    op.execute("DROP VIEW loadlens.report_assignments")
