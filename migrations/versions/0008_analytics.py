"""Private snapshots, rest confirmations and transactional invalidation."""

from alembic import op

revision = "0008_analytics"
down_revision = "0007_wellness_logs"

SOURCES = ("training_logs", "wellness_logs", "rest_days", "profiles")


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.rest_days (
        athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
        day date, shared_team_id uuid REFERENCES loadlens.teams ON DELETE SET NULL,
        confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(athlete_id,day))""")
    op.execute("""CREATE TABLE loadlens.analytics_snapshots (
        athlete_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
        day date, calculation_version varchar, payload jsonb NOT NULL,
        calculated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(athlete_id,day,calculation_version))""")
    for name in ("rest_days", "analytics_snapshots"):
        op.execute(f"ALTER TABLE loadlens.{name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{name} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{name} TO loadlens_migrator
                    USING (true) WITH CHECK (true)""")
        op.execute(f"""CREATE POLICY athlete ON loadlens.{name} TO loadlens_runtime
          USING (athlete_id=loadlens.actor_id() AND EXISTS (
            SELECT FROM loadlens.profiles WHERE id=loadlens.actor_id() AND role='athlete'
            AND status='active' AND deletion_requested_at IS NULL))""")
        op.execute(f"GRANT SELECT,INSERT,DELETE ON loadlens.{name} TO loadlens_runtime")
    op.execute("""GRANT UPDATE(shared_team_id,confirmed_at) ON loadlens.rest_days
                  TO loadlens_runtime""")
    op.execute("""CREATE POLICY valid_share ON loadlens.rest_days AS RESTRICTIVE
        TO loadlens_runtime USING (true) WITH CHECK (shared_team_id IS NULL OR EXISTS (
            SELECT FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
            WHERE m.team_id=rest_days.shared_team_id AND m.athlete_id=loadlens.actor_id()
            AND m.status='active' AND t.archived_at IS NULL))""")
    op.execute("""CREATE VIEW loadlens.analytics_members WITH (security_barrier=true) AS
        SELECT m.team_id,m.athlete_id,m.updated_at,p.timezone
        FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
        JOIN loadlens.profiles p ON p.id=m.athlete_id
        WHERE loadlens.owns_team(t.id) AND t.archived_at IS NULL AND m.status='active'
        AND p.role='athlete' AND p.status='active' AND p.deletion_requested_at IS NULL
        AND (SELECT count(*) FROM loadlens.consents c
            WHERE c.profile_id=p.id AND c.version='v1' AND
            ((p.minor AND c.kind IN ('guardian','assent')) OR
             (NOT p.minor AND c.kind='self'))) = CASE WHEN p.minor THEN 2 ELSE 1 END""")
    op.execute("""CREATE VIEW loadlens.coach_rest_days WITH (security_barrier=true) AS
        SELECT r.day,r.athlete_id,r.shared_team_id FROM loadlens.rest_days r
        JOIN loadlens.analytics_members m ON m.athlete_id=r.athlete_id
        AND m.team_id=r.shared_team_id AND r.confirmed_at>=m.updated_at""")
    op.execute("""GRANT SELECT ON loadlens.analytics_members,loadlens.coach_rest_days
                  TO loadlens_runtime""")
    # EWMA has no finite cutoff. Invalidate from the earlier affected date onwards.
    op.execute("""
        CREATE FUNCTION loadlens.invalidate_analytics() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE uid uuid; first_day date; zone varchar; session_day date;
        BEGIN
            IF TG_TABLE_NAME='profiles' THEN
                uid:=NEW.id;
                DELETE FROM loadlens.rest_days r WHERE r.athlete_id=uid AND EXISTS (
                    SELECT FROM loadlens.training_logs l WHERE l.athlete_id=uid
                    AND (l.session_at AT TIME ZONE NEW.timezone)::date=r.day);
            ELSE
                uid:=coalesce(NEW.athlete_id,OLD.athlete_id);
                IF TG_TABLE_NAME='training_logs' THEN
                    SELECT timezone INTO zone FROM loadlens.profiles WHERE id=uid;
                    session_day:=(NEW.session_at AT TIME ZONE zone)::date;
                    first_day:=least(session_day,(OLD.session_at AT TIME ZONE zone)::date);
                    DELETE FROM loadlens.rest_days WHERE athlete_id=uid AND day=session_day;
                ELSIF TG_TABLE_NAME='wellness_logs' THEN
                    first_day:=least(NEW.wellness_date,OLD.wellness_date);
                ELSE
                    first_day:=least(NEW.day,OLD.day);
                END IF;
            END IF;
            DELETE FROM loadlens.analytics_snapshots WHERE athlete_id=uid
                AND (first_day IS NULL OR day>=first_day);
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.invalidate_analytics() FROM PUBLIC")
    for name in SOURCES:
        event = "UPDATE OF timezone" if name == "profiles" else "INSERT OR UPDATE OR DELETE"
        op.execute(f"""CREATE TRIGGER invalidate_analytics AFTER {event} ON loadlens.{name}
            FOR EACH ROW EXECUTE FUNCTION loadlens.invalidate_analytics()""")


def downgrade() -> None:
    for name in SOURCES:
        op.execute(f"DROP TRIGGER invalidate_analytics ON loadlens.{name}")
    op.execute("DROP FUNCTION loadlens.invalidate_analytics()")
    op.execute("DROP VIEW loadlens.coach_rest_days,loadlens.analytics_members")
    op.execute("DROP TABLE loadlens.analytics_snapshots,loadlens.rest_days")
