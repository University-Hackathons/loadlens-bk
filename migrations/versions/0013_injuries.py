"""Private pain reports, revocable coach access and minimal notification events."""

from alembic import op

revision = "0013_injuries"
down_revision = "0012_planner"
TABLES = (
    "injury_reports",
    "injury_private_descriptions",
    "injury_report_updates",
    "injury_access",
    "injury_notification_events",
)


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.injury_reports (
        id uuid PRIMARY KEY,
        athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        team_id uuid REFERENCES loadlens.teams ON DELETE SET NULL,
        coach_id uuid, share_id uuid, shared_at timestamptz,
        report_date date NOT NULL, onset_date date NOT NULL CHECK(onset_date<=report_date),
        body_area varchar NOT NULL CHECK(length(body_area) BETWEEN 1 AND 40),
        pain_severity integer NOT NULL CHECK(pain_severity BETWEEN 0 AND 10),
        status varchar NOT NULL CHECK(status IN ('active','monitoring','improving','closed')),
        consent_version varchar NOT NULL CHECK(consent_version='injury-v1'),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        expires_at timestamptz NOT NULL,
        CHECK ((share_id IS NULL AND shared_at IS NULL AND coach_id IS NULL) OR
               (status<>'closed' AND team_id IS NOT NULL AND share_id IS NOT NULL
                AND shared_at IS NOT NULL AND coach_id IS NOT NULL))
    )""")
    op.execute("""CREATE TABLE loadlens.injury_private_descriptions (
        report_id uuid PRIMARY KEY REFERENCES loadlens.injury_reports ON DELETE CASCADE,
        description varchar NOT NULL CHECK(length(description) BETWEEN 1 AND 1000))""")
    op.execute("""CREATE TABLE loadlens.injury_report_updates (
        id uuid PRIMARY KEY, report_id uuid NOT NULL REFERENCES loadlens.injury_reports
            ON DELETE CASCADE, share_id uuid,
        actor_id uuid REFERENCES loadlens.profiles ON DELETE SET NULL,
        kind varchar NOT NULL CHECK(kind IN
          ('created','updated','shared','revoked','closed','acknowledged','follow_up')),
        action varchar CHECK(action IN ('check_in','discuss_adjustment','contact_professional')),
        note varchar CHECK(note IS NULL OR (kind='follow_up' AND
            length(trim(note)) BETWEEN 1 AND 500)),
        pain_severity integer CHECK(pain_severity BETWEEN 0 AND 10),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        CHECK((kind='follow_up')=(action IS NOT NULL)))""")
    op.execute("""CREATE TABLE loadlens.injury_access (
        id uuid PRIMARY KEY, actor_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        athlete_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        report_id uuid NOT NULL, operation varchar NOT NULL CHECK(operation IN
          ('list','read','created','updated','shared','revoked','closed','acknowledged',
           'follow_up','deleted','readiness','notification')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("""CREATE TABLE loadlens.injury_notification_events (
        id uuid PRIMARY KEY, report_id uuid NOT NULL REFERENCES loadlens.injury_reports
            ON DELETE CASCADE, share_id uuid NOT NULL,
        recipient_id uuid NOT NULL REFERENCES loadlens.profiles ON DELETE CASCADE,
        kind varchar NOT NULL CHECK(kind IN ('shared','updated','acknowledged','follow_up')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    for table in TABLES:
        op.execute(f"ALTER TABLE loadlens.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON loadlens.{table} TO loadlens_migrator
            USING(true) WITH CHECK(true)""")
    for name, table, columns in (
        ("owner", "reports", "athlete_id,report_date,id"),
        ("shared", "reports", "team_id,coach_id,athlete_id"),
        ("expiry", "reports", "expires_at"),
        ("timeline", "report_updates", "report_id,created_at"),
        ("audit_time", "access", "created_at"),
        ("recipient", "notification_events", "recipient_id,created_at"),
    ):
        op.execute(f"CREATE INDEX ix_injury_{name} ON loadlens.injury_{table}({columns})")
    op.execute("""CREATE UNIQUE INDEX uq_injury_ack ON loadlens.injury_report_updates(share_id)
        WHERE kind='acknowledged'""")
    op.execute("""CREATE POLICY personal ON loadlens.injury_reports TO loadlens_runtime
        USING (athlete_id=loadlens.actor_id() AND expires_at>statement_timestamp()
        AND EXISTS (SELECT FROM loadlens.profiles p WHERE p.id=athlete_id AND p.role='athlete'
        AND p.status='active' AND p.deletion_requested_at IS NULL
        AND (SELECT count(*) FROM loadlens.consents c WHERE c.profile_id=p.id AND c.version='v1'
          AND ((p.minor AND c.kind IN ('guardian','assent')) OR
               (NOT p.minor AND c.kind='self')))=CASE WHEN p.minor THEN 2 ELSE 1 END))""")
    op.execute("""CREATE POLICY valid_share ON loadlens.injury_reports AS RESTRICTIVE
        TO loadlens_runtime USING(true) WITH CHECK(share_id IS NULL OR EXISTS (
          SELECT FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
          WHERE m.athlete_id=loadlens.actor_id() AND m.team_id=injury_reports.team_id
          AND m.status='active' AND m.updated_at<=shared_at AND t.archived_at IS NULL
          AND t.owner_id=coach_id))""")
    op.execute("""CREATE POLICY explicit_share ON loadlens.injury_reports FOR SELECT
        TO loadlens_runtime USING (coach_id=loadlens.actor_id() AND status<>'closed'
        AND expires_at>statement_timestamp() AND EXISTS (
          SELECT FROM loadlens.analytics_members m WHERE m.team_id=injury_reports.team_id
          AND m.athlete_id=injury_reports.athlete_id AND m.updated_at<=shared_at))""")
    op.execute("""CREATE POLICY private_text ON loadlens.injury_private_descriptions
        TO loadlens_runtime USING (EXISTS (SELECT FROM loadlens.injury_reports r
            WHERE r.id=report_id AND r.athlete_id=loadlens.actor_id()))""")
    op.execute("""CREATE POLICY timeline ON loadlens.injury_report_updates FOR SELECT
        TO loadlens_runtime USING (EXISTS (SELECT FROM loadlens.injury_reports r
          WHERE r.id=report_id AND (r.athlete_id=loadlens.actor_id() OR
          (r.share_id=injury_report_updates.share_id AND actor_id=loadlens.actor_id()))))""")
    op.execute("""CREATE POLICY append_update ON loadlens.injury_report_updates FOR INSERT
        TO loadlens_runtime WITH CHECK (actor_id=loadlens.actor_id() AND EXISTS (
          SELECT FROM loadlens.injury_reports r WHERE r.id=report_id AND
          ((r.athlete_id=actor_id AND kind NOT IN ('acknowledged','follow_up')) OR
           (r.coach_id=actor_id AND kind IN ('acknowledged','follow_up')
            AND injury_report_updates.pain_severity IS NULL
            AND r.share_id=injury_report_updates.share_id))))""")
    op.execute("""CREATE POLICY audit ON loadlens.injury_access FOR INSERT TO loadlens_runtime
        WITH CHECK(actor_id=loadlens.actor_id() AND EXISTS (SELECT FROM loadlens.injury_reports r
            WHERE r.id=report_id AND r.athlete_id=injury_access.athlete_id))""")
    op.execute("""CREATE POLICY inbox ON loadlens.injury_notification_events FOR SELECT
        TO loadlens_runtime USING(recipient_id=loadlens.actor_id() AND EXISTS (
          SELECT FROM loadlens.injury_reports r WHERE r.id=report_id
          AND r.share_id=injury_notification_events.share_id))""")
    op.execute("""CREATE POLICY emit ON loadlens.injury_notification_events FOR INSERT
        TO loadlens_runtime WITH CHECK(EXISTS (SELECT FROM loadlens.injury_reports r
          WHERE r.id=report_id AND r.share_id=injury_notification_events.share_id
          AND ((r.athlete_id=loadlens.actor_id() AND recipient_id=r.coach_id
                AND kind IN ('shared','updated')) OR
               (r.coach_id=loadlens.actor_id() AND recipient_id=r.athlete_id
                AND kind IN ('acknowledged','follow_up')))))""")
    op.execute("""GRANT SELECT,INSERT,DELETE,UPDATE(body_area,onset_date,pain_severity,status,
        team_id,coach_id,share_id,shared_at,updated_at) ON loadlens.injury_reports
        TO loadlens_runtime""")
    op.execute("""GRANT SELECT,INSERT,UPDATE(description),DELETE
        ON loadlens.injury_private_descriptions TO loadlens_runtime""")
    op.execute("""GRANT SELECT,INSERT ON loadlens.injury_report_updates,
        loadlens.injury_notification_events TO loadlens_runtime""")
    op.execute("GRANT INSERT ON loadlens.injury_access TO loadlens_runtime")
    op.execute("""CREATE FUNCTION loadlens.revoke_injury_share() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_TABLE_NAME='team_memberships' THEN
                UPDATE loadlens.injury_reports SET coach_id=NULL,share_id=NULL,shared_at=NULL
                WHERE team_id=OLD.team_id AND athlete_id=OLD.athlete_id AND share_id IS NOT NULL;
            ELSE
                UPDATE loadlens.injury_reports SET coach_id=NULL,share_id=NULL,shared_at=NULL
                WHERE team_id=OLD.id AND share_id IS NOT NULL;
            END IF;
            RETURN OLD;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.revoke_injury_share() FROM PUBLIC")
    op.execute("""CREATE TRIGGER revoke_injury_membership AFTER UPDATE OF status
        ON loadlens.team_memberships FOR EACH ROW WHEN (NEW.status<>'active')
        EXECUTE FUNCTION loadlens.revoke_injury_share()""")
    op.execute("""CREATE TRIGGER revoke_injury_team BEFORE DELETE
        ON loadlens.teams FOR EACH ROW EXECUTE FUNCTION loadlens.revoke_injury_share()""")
    op.execute("""CREATE TRIGGER revoke_injury_archive AFTER UPDATE OF archived_at,owner_id
        ON loadlens.teams FOR EACH ROW WHEN (NEW.archived_at IS NOT NULL OR
        OLD.owner_id<>NEW.owner_id) EXECUTE FUNCTION loadlens.revoke_injury_share()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER revoke_injury_membership ON loadlens.team_memberships")
    op.execute("DROP TRIGGER revoke_injury_archive ON loadlens.teams")
    op.execute("DROP TRIGGER revoke_injury_team ON loadlens.teams")
    op.execute("DROP FUNCTION loadlens.revoke_injury_share()")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE loadlens.{table}")
