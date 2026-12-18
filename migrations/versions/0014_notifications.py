"""Durable inbox, per-device outbox, preferences and scheduled job receipts."""

from alembic import op

revision = "0014_notifications"
down_revision = "0013_injuries"
TABLES = [
    "notification_preferences",
    "push_subscriptions",
    "notifications",
    "notification_delivery",
    "notification_jobs",
]


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.notification_preferences (
    user_id UUID NOT NULL,
    enabled BOOLEAN DEFAULT 'true' NOT NULL,
    push_enabled BOOLEAN DEFAULT 'false' NOT NULL,
    muted VARCHAR[] DEFAULT '{}' NOT NULL,
    wellness_hour INTEGER DEFAULT '8' NOT NULL,
    CONSTRAINT pk_notification_preferences PRIMARY KEY (user_id),
    CONSTRAINT fk_notification_preferences_user_id_profiles
        FOREIGN KEY(user_id)
        REFERENCES loadlens.profiles (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE TABLE loadlens.push_subscriptions (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    session_id UUID NOT NULL,
    token VARCHAR NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_push_subscriptions PRIMARY KEY (id),
    CONSTRAINT fk_push_subscriptions_user_id_profiles
        FOREIGN KEY(user_id)
        REFERENCES loadlens.profiles (id) ON DELETE CASCADE,
    CONSTRAINT uq_push_subscriptions_token UNIQUE (token),
    CONSTRAINT uq_push_subscriptions_user_id UNIQUE (user_id,session_id)
)""")
    op.execute("""CREATE INDEX ix_loadlens_push_subscriptions_user_id
        ON loadlens.push_subscriptions (user_id)""")
    op.execute("""CREATE TABLE loadlens.notifications (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID NOT NULL,
    event_key VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    team_id UUID,
    member_id UUID,
    plan_id UUID,
    event_id UUID,
    local_day DATE,
    session_count INTEGER,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    read_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_notifications PRIMARY KEY (id),
    CONSTRAINT uq_notifications_user_id UNIQUE (user_id, event_key),
    CONSTRAINT fk_notifications_user_id_profiles
        FOREIGN KEY(user_id)
        REFERENCES loadlens.profiles (id) ON DELETE CASCADE,
    CONSTRAINT fk_notifications_team_id_teams
        FOREIGN KEY(team_id)
        REFERENCES loadlens.teams (id) ON DELETE CASCADE,
    CONSTRAINT fk_notifications_member_id_profiles
        FOREIGN KEY(member_id)
        REFERENCES loadlens.profiles (id) ON DELETE CASCADE,
    CONSTRAINT fk_notifications_plan_id_planned_sessions
        FOREIGN KEY(plan_id)
        REFERENCES loadlens.planned_sessions (id) ON DELETE CASCADE,
    CONSTRAINT fk_notifications_event_id_injury_notification_events
        FOREIGN KEY(event_id)
        REFERENCES loadlens.injury_notification_events (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE INDEX ix_inbox ON loadlens.notifications (user_id, created_at, id)""")
    op.execute("""CREATE TABLE loadlens.notification_delivery (
    notification_id UUID NOT NULL,
    subscription_id UUID NOT NULL,
    state VARCHAR DEFAULT 'pending' NOT NULL,
    attempts INTEGER DEFAULT '0' NOT NULL,
    next_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    sent_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_notification_delivery PRIMARY KEY (notification_id, subscription_id),
    CONSTRAINT fk_notification_delivery_notification_id_notifications
        FOREIGN KEY(notification_id)
        REFERENCES loadlens.notifications (id) ON DELETE CASCADE,
    CONSTRAINT fk_notification_delivery_subscription_id_push_subscriptions
        FOREIGN KEY(subscription_id)
        REFERENCES loadlens.push_subscriptions (id) ON DELETE CASCADE
)""")
    op.execute(
        """CREATE INDEX ix_delivery_due ON loadlens.notification_delivery (state, next_at)"""
    )
    op.execute("""CREATE TABLE loadlens.notification_jobs (
    user_id UUID NOT NULL,
    job VARCHAR NOT NULL,
    slot VARCHAR NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_notification_jobs PRIMARY KEY (user_id, job, slot),
    CONSTRAINT fk_notification_jobs_user_id_profiles
        FOREIGN KEY(user_id)
        REFERENCES loadlens.profiles (id) ON DELETE CASCADE
)""")
    op.execute("CREATE INDEX ix_job_expiry ON loadlens.notification_jobs (created_at)")
    op.execute("""ALTER TABLE loadlens.notifications ADD CHECK (
        kind IN ('wellness_reminder','training_reminder','pain_report','session_update',
                 'red_flag','weekly_summary')
        AND (kind<>'pain_report' OR event_id IS NOT NULL)
        AND (kind<>'red_flag' OR member_id IS NOT NULL)
        AND (kind='wellness_reminder' OR team_id IS NOT NULL))""")
    op.execute("""ALTER TABLE loadlens.notification_preferences
        ADD CHECK (wellness_hour BETWEEN 0 AND 23)""")
    op.execute("""ALTER TABLE loadlens.notification_delivery ADD CHECK
        (state IN ('pending','sent','failed','cancelled') AND attempts>=0)""")
    for name in TABLES:
        table = f"loadlens.{name}"
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY operator ON {table} TO loadlens_migrator
            USING(true) WITH CHECK(true)""")
    for name in TABLES[:2]:
        op.execute(f"""CREATE POLICY personal ON loadlens.{name} TO loadlens_runtime
            USING(user_id=loadlens.actor_id())""")
    op.execute("""GRANT SELECT,INSERT,UPDATE ON loadlens.notification_preferences
        TO loadlens_runtime""")
    op.execute("GRANT SELECT,INSERT,DELETE ON loadlens.push_subscriptions TO loadlens_runtime")
    op.execute("""CREATE POLICY personal ON loadlens.notifications TO loadlens_runtime
        USING (user_id=loadlens.actor_id()
          AND (event_id IS NULL OR EXISTS (SELECT FROM loadlens.injury_notification_events e
            WHERE e.id=event_id))
          AND (kind NOT IN ('weekly_summary','red_flag') OR
            (loadlens.owns_team(team_id) AND EXISTS (SELECT FROM loadlens.teams t
              WHERE t.id=notifications.team_id AND t.archived_at IS NULL)))
          AND (kind<>'red_flag' OR EXISTS (SELECT FROM loadlens.analytics_members m
            WHERE m.team_id=notifications.team_id AND m.athlete_id=member_id
            AND m.updated_at<=notifications.created_at))
          AND (kind NOT IN ('session_update','training_reminder') OR EXISTS (
            SELECT FROM loadlens.team_memberships m JOIN loadlens.teams t ON t.id=m.team_id
            WHERE m.team_id=notifications.team_id AND m.athlete_id=loadlens.actor_id()
            AND m.status='active' AND m.updated_at<=notifications.created_at
            AND t.archived_at IS NULL)))""")
    op.execute("GRANT SELECT,UPDATE(read_at) ON loadlens.notifications TO loadlens_runtime")
    # Keep fan-out in the source transaction. Only the operator and trusted triggers enqueue.
    functions = {
        "check_preferences": """
            IF EXISTS (SELECT FROM loadlens.notification_preferences p
                WHERE p.user_id=NEW.user_id AND (NOT p.enabled OR NEW.kind=ANY(p.muted)))
            OR NOT EXISTS (SELECT FROM loadlens.profiles p WHERE p.id=NEW.user_id
                AND p.status='active' AND p.deletion_requested_at IS NULL)
            THEN RETURN NULL; END IF;
            RETURN NEW;""",
        "enqueue_push": """
            INSERT INTO loadlens.notification_delivery(notification_id,subscription_id)
            SELECT NEW.id,s.id FROM loadlens.push_subscriptions s
            JOIN loadlens.notification_preferences p ON p.user_id=s.user_id
            WHERE s.user_id=NEW.user_id AND p.enabled AND p.push_enabled
              AND NOT NEW.kind=ANY(p.muted);
            RETURN NEW;""",
        "opt_out_push": """
            UPDATE loadlens.notification_delivery d SET state='cancelled'
            FROM loadlens.notifications n WHERE n.user_id=NEW.user_id
            AND n.id=d.notification_id AND d.state='pending'
            AND (NOT NEW.enabled OR NOT NEW.push_enabled OR n.kind=ANY(NEW.muted));
            RETURN NEW;""",
        "notify_injury": """
            INSERT INTO loadlens.notifications(user_id,kind,event_key,event_id,team_id)
            SELECT NEW.recipient_id,'pain_report','pain:'||NEW.id,NEW.id,r.team_id
            FROM loadlens.injury_reports r WHERE r.id=NEW.report_id AND r.share_id=NEW.share_id
              AND NEW.kind='shared' AND r.coach_id=NEW.recipient_id
            ON CONFLICT DO NOTHING;
            RETURN NEW;""",
        "notify_assignment": """
            INSERT INTO loadlens.notifications(user_id,kind,event_key,plan_id,team_id)
            SELECT COALESCE(NEW.athlete_id,OLD.athlete_id),'session_update',
                   'plan:'||p.id||':'||pg_current_xact_id(),p.id,p.team_id
            FROM loadlens.planned_sessions p
            WHERE p.id=COALESCE(NEW.planned_session_id,OLD.planned_session_id)
            AND p.status='scheduled' AND EXISTS (
              SELECT FROM loadlens.team_memberships m WHERE m.team_id=p.team_id
              AND m.athlete_id=COALESCE(NEW.athlete_id,OLD.athlete_id) AND m.status='active')
            ON CONFLICT DO NOTHING;
            RETURN NULL;""",
        "notify_status": """
            INSERT INTO loadlens.notifications(user_id,kind,event_key,plan_id,team_id)
            SELECT a.athlete_id,'session_update','plan:'||NEW.id||':'||pg_current_xact_id(),
                NEW.id,NEW.team_id FROM loadlens.athlete_session_assignments a
            WHERE a.planned_session_id=NEW.id AND OLD.status='scheduled'
              AND NEW.status IN ('cancelled','completed')
            ON CONFLICT DO NOTHING;
            RETURN NEW;""",
    }
    for name, body in functions.items():
        op.execute(f"""CREATE FUNCTION loadlens.{name}() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
            BEGIN {body} END $$""")
        op.execute(f"REVOKE ALL ON FUNCTION loadlens.{name}() FROM PUBLIC")
    for name, timing, table in (
        ("check_preferences", "BEFORE INSERT", "notifications"),
        ("enqueue_push", "AFTER INSERT", "notifications"),
        ("opt_out_push", "AFTER INSERT OR UPDATE", "notification_preferences"),
        ("notify_injury", "AFTER INSERT", "injury_notification_events"),
        ("notify_assignment", "AFTER INSERT OR DELETE", "athlete_session_assignments"),
        ("notify_status", "AFTER UPDATE OF status", "planned_sessions"),
    ):
        op.execute(f"""CREATE TRIGGER {name} {timing} ON loadlens.{table}
            FOR EACH ROW EXECUTE FUNCTION loadlens.{name}()""")


def downgrade() -> None:
    for name, table in (
        ("notify_injury", "injury_notification_events"),
        ("notify_assignment", "athlete_session_assignments"),
        ("notify_status", "planned_sessions"),
    ):
        op.execute(f"DROP TRIGGER {name} ON loadlens.{table}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE loadlens.{table}")
    for name in (
        "check_preferences",
        "enqueue_push",
        "opt_out_push",
        "notify_injury",
        "notify_assignment",
        "notify_status",
    ):
        op.execute(f"DROP FUNCTION loadlens.{name}()")
