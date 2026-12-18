"""Add squad plans without rewriting individual assignments or linked logs."""

from alembic import op

revision = "0012_planner"
down_revision = "0011_heat"


def upgrade() -> None:
    op.execute("""ALTER TABLE loadlens.planned_sessions
        ALTER COLUMN athlete_id DROP NOT NULL,
        ADD team_id uuid REFERENCES loadlens.teams ON DELETE CASCADE,
        ADD venue_id uuid REFERENCES loadlens.training_venues ON DELETE SET NULL,
        ADD timezone varchar NOT NULL DEFAULT 'Asia/Colombo',
        ADD activity varchar NOT NULL DEFAULT 'practice' CHECK (activity IN
            ('practice','strength','conditioning','competition','recovery','other')),
        ADD duration_minutes integer CHECK(duration_minutes BETWEEN 1 AND 720),
        ADD expected_rpe integer CHECK(expected_rpe BETWEEN 0 AND 10),
        ADD status varchar NOT NULL DEFAULT 'scheduled'
            CHECK(status IN ('draft','scheduled','completed','cancelled')),
        ADD CHECK ((athlete_id IS NOT NULL AND team_id IS NULL) OR
            (athlete_id IS NULL AND team_id IS NOT NULL AND duration_minutes IS NOT NULL
            AND expected_rpe IS NOT NULL))""")
    op.execute(
        """CREATE INDEX ix_plan_calendar ON loadlens.planned_sessions(team_id,session_at,id)"""
    )
    op.execute("""CREATE TABLE loadlens.athlete_session_assignments (
        planned_session_id uuid REFERENCES loadlens.planned_sessions ON DELETE CASCADE,
        athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
        duration_minutes integer CHECK(duration_minutes BETWEEN 1 AND 720),
        expected_rpe integer CHECK(expected_rpe BETWEEN 0 AND 10),
        assigned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(planned_session_id,athlete_id))""")
    op.execute("""CREATE INDEX ix_assignment_athlete ON loadlens.athlete_session_assignments
                  (athlete_id,planned_session_id)""")
    op.execute("""ALTER TABLE loadlens.coach_risk_actions ADD planned_session_id uuid
                  REFERENCES loadlens.planned_sessions ON DELETE CASCADE""")
    op.execute("""CREATE INDEX ix_plan_actions ON loadlens.coach_risk_actions
                  (planned_session_id,recorded_at) WHERE planned_session_id IS NOT NULL""")
    table = "loadlens.athlete_session_assignments"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY operator ON {table} TO loadlens_migrator
                   USING (true) WITH CHECK (true)""")
    # Avoid mutually recursive policies. The caller can only test their own assignment.
    op.execute("""CREATE FUNCTION loadlens.assigned_plan(pid uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        SELECT EXISTS (SELECT FROM loadlens.athlete_session_assignments a
            JOIN loadlens.planned_sessions p ON p.id=a.planned_session_id
            JOIN loadlens.teams t ON t.id=p.team_id
            JOIN loadlens.team_memberships m ON m.team_id=t.id AND m.athlete_id=a.athlete_id
            WHERE p.id=pid AND a.athlete_id=loadlens.actor_id()
            AND p.status IN ('scheduled','completed') AND t.archived_at IS NULL
            AND m.status='active' AND m.updated_at<=a.assigned_at)
        $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.assigned_plan(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION loadlens.assigned_plan(uuid) TO loadlens_runtime")
    op.execute("""CREATE POLICY assigned ON loadlens.planned_sessions FOR SELECT
        TO loadlens_runtime USING (loadlens.assigned_plan(id))""")
    op.execute("""CREATE POLICY manage_plan ON loadlens.planned_sessions TO loadlens_runtime
        USING (loadlens.owns_team(team_id) AND EXISTS (SELECT FROM loadlens.teams t
               WHERE t.id=team_id AND t.archived_at IS NULL))
        WITH CHECK (loadlens.owns_team(team_id) AND EXISTS (SELECT FROM loadlens.teams t
               WHERE t.id=team_id AND t.archived_at IS NULL)
               AND (venue_id IS NULL OR EXISTS (SELECT FROM loadlens.training_venues v
               WHERE v.id=venue_id AND v.team_id=planned_sessions.team_id)))""")
    op.execute("""GRANT INSERT, UPDATE(title,session_at,venue_id,timezone,activity,
        duration_minutes,expected_rpe,status) ON loadlens.planned_sessions TO loadlens_runtime""")
    op.execute(f"""CREATE POLICY mine ON {table} FOR SELECT TO loadlens_runtime
        USING (athlete_id=loadlens.actor_id() AND loadlens.assigned_plan(planned_session_id))""")
    op.execute(f"""CREATE POLICY coach ON {table} TO loadlens_runtime
        USING (EXISTS (SELECT FROM loadlens.planned_sessions p
            JOIN loadlens.analytics_members m ON m.team_id=p.team_id
            WHERE p.id=planned_session_id AND m.athlete_id=athlete_session_assignments.athlete_id
            AND m.updated_at<=assigned_at))
        WITH CHECK (EXISTS (SELECT FROM loadlens.planned_sessions p
            JOIN loadlens.analytics_members m ON m.team_id=p.team_id
            WHERE p.id=planned_session_id AND m.athlete_id=athlete_session_assignments.athlete_id
            AND p.status IN ('draft','scheduled')))""")
    op.execute(f"GRANT SELECT, INSERT, DELETE ON {table} TO loadlens_runtime")
    # Retire prescriptions when membership ends. Submitted logs have their own lifecycle.
    op.execute("""CREATE FUNCTION loadlens.retire_assignments() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            DELETE FROM loadlens.athlete_session_assignments a USING loadlens.planned_sessions p
            WHERE a.planned_session_id=p.id AND p.team_id=OLD.team_id
              AND a.athlete_id=OLD.athlete_id;
            RETURN NEW;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.retire_assignments() FROM PUBLIC")
    op.execute("""CREATE TRIGGER retire_assignments AFTER UPDATE OF status
        ON loadlens.team_memberships FOR EACH ROW
        WHEN (OLD.status='active' AND NEW.status<>'active')
        EXECUTE FUNCTION loadlens.retire_assignments()""")
    op.execute("""CREATE POLICY plan_adjustment ON loadlens.coach_risk_actions AS RESTRICTIVE
        FOR INSERT TO loadlens_runtime WITH CHECK (planned_session_id IS NULL OR
        (kind='adjustment' AND EXISTS (SELECT FROM loadlens.athlete_session_assignments a
            JOIN loadlens.planned_sessions p ON p.id=a.planned_session_id
            WHERE p.id=coach_risk_actions.planned_session_id AND p.status<>'cancelled'
            AND p.team_id=coach_risk_actions.team_id
            AND a.athlete_id=coach_risk_actions.athlete_id)))
        """)
    # Athletes must still be able to edit actual effort after a cancellation.
    op.execute("""CREATE FUNCTION loadlens.existing_plan_link(lid uuid,pid uuid,tid uuid)
        RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        SELECT EXISTS (SELECT FROM loadlens.training_logs l WHERE l.id=lid
            AND l.athlete_id=loadlens.actor_id() AND l.planned_session_id=pid
            AND l.team_id IS NOT DISTINCT FROM tid)
        $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.existing_plan_link(uuid,uuid,uuid) FROM PUBLIC")
    op.execute("""GRANT EXECUTE ON FUNCTION loadlens.existing_plan_link(uuid,uuid,uuid)
                  TO loadlens_runtime""")
    op.execute("""DROP POLICY valid_plan ON loadlens.training_logs""")
    op.execute("""CREATE POLICY valid_plan ON loadlens.training_logs AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (planned_session_id IS NULL
            OR loadlens.existing_plan_link(id,planned_session_id,team_id) OR EXISTS (
            SELECT FROM loadlens.planned_sessions p WHERE p.id=training_logs.planned_session_id
            AND (p.athlete_id=loadlens.actor_id() OR
                (p.team_id=training_logs.team_id AND loadlens.assigned_plan(p.id)))))""")
    op.execute("""CREATE INDEX ix_logged_plan
        ON loadlens.training_logs(planned_session_id,athlete_id)
        WHERE planned_session_id IS NOT NULL""")
    op.execute("""CREATE VIEW loadlens.pending_plan_loads WITH (security_barrier=true) AS
        SELECT p.id,p.team_id,p.session_at,a.athlete_id,
               coalesce(a.duration_minutes,p.duration_minutes) AS minutes,
               coalesce(a.expected_rpe,p.expected_rpe) AS rpe
        FROM loadlens.planned_sessions p JOIN loadlens.athlete_session_assignments a
        ON p.id=a.planned_session_id JOIN loadlens.analytics_members m
        ON m.team_id=p.team_id AND m.athlete_id=a.athlete_id AND m.updated_at<=a.assigned_at
        WHERE p.status='scheduled' AND NOT EXISTS (SELECT FROM loadlens.training_logs l
            WHERE l.planned_session_id=p.id AND l.athlete_id=a.athlete_id AND l.team_id=p.team_id)
        """)
    op.execute("GRANT SELECT ON loadlens.pending_plan_loads TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP VIEW loadlens.pending_plan_loads")
    op.execute("DROP INDEX loadlens.ix_logged_plan")
    op.execute("DROP POLICY valid_plan ON loadlens.training_logs")
    op.execute("DROP FUNCTION loadlens.existing_plan_link(uuid,uuid,uuid)")
    op.execute("DROP POLICY plan_adjustment ON loadlens.coach_risk_actions")
    op.execute("DROP TRIGGER retire_assignments ON loadlens.team_memberships")
    op.execute("DROP FUNCTION loadlens.retire_assignments()")
    op.execute("""CREATE POLICY valid_plan ON loadlens.training_logs AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (planned_session_id IS NULL OR EXISTS (
            SELECT FROM loadlens.planned_sessions p WHERE p.id=training_logs.planned_session_id
            AND p.athlete_id=loadlens.actor_id()))""")
    op.execute("ALTER TABLE loadlens.coach_risk_actions DROP COLUMN planned_session_id")
    op.execute("DROP POLICY assigned ON loadlens.planned_sessions")
    op.execute("DROP POLICY manage_plan ON loadlens.planned_sessions")
    op.execute("DROP POLICY mine ON loadlens.athlete_session_assignments")
    op.execute("DROP FUNCTION loadlens.assigned_plan(uuid)")
    op.execute("DROP TABLE loadlens.athlete_session_assignments")
    op.execute("DELETE FROM loadlens.planned_sessions WHERE team_id IS NOT NULL")
    op.execute("""REVOKE INSERT, UPDATE(title,session_at,venue_id,timezone,activity,
        duration_minutes,expected_rpe,status) ON loadlens.planned_sessions FROM loadlens_runtime""")
    op.execute("""ALTER TABLE loadlens.planned_sessions
        DROP COLUMN team_id, DROP COLUMN venue_id, DROP COLUMN timezone, DROP COLUMN activity,
        DROP COLUMN duration_minutes,DROP COLUMN expected_rpe,DROP COLUMN status,
        ALTER COLUMN athlete_id SET NOT NULL""")
