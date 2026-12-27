from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Connection, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings

# Check the server's effective identity, even when using a pooler. Reject pre-existing
# request context and roles that could switch to a more privileged identity.
_RUNTIME_CHECK = text("""
    SELECT current_user = 'loadlens_runtime' AND session_user = current_user
       AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
       AND NOT EXISTS (SELECT FROM pg_catalog.pg_auth_members WHERE member = r.oid)
       AND NOT has_schema_privilege('loadlens', 'CREATE')
       AND NOT EXISTS (
           SELECT FROM pg_catalog.pg_class AS c
           WHERE relnamespace = 'loadlens'::regnamespace
           AND (relowner = r.oid OR (
               relkind IN ('r', 'p')
               AND NOT (relrowsecurity AND relforcerowsecurity)
               AND has_table_privilege(c.oid, 'SELECT,INSERT,UPDATE,DELETE')
           ))
       )
       AND to_regclass('loadlens.profiles') IS NOT NULL
       AND to_regclass('loadlens.admin_users') IS NOT NULL
       AND to_regclass('loadlens.analytics_snapshots') IS NOT NULL
       AND to_regclass('loadlens.readiness_snapshots') IS NOT NULL
       AND to_regclass('loadlens.coach_risk_actions') IS NOT NULL
       AND to_regclass('loadlens.heat_assessments') IS NOT NULL
       AND to_regclass('loadlens.injury_reports') IS NOT NULL
       AND to_regclass('loadlens.injury_report_updates') IS NOT NULL
       AND to_regclass('loadlens.injury_private_descriptions') IS NOT NULL
       AND to_regclass('loadlens.injury_access') IS NOT NULL
       AND to_regclass('loadlens.injury_notification_events') IS NOT NULL
       AND to_regclass('loadlens.notifications') IS NOT NULL
       AND to_regclass('loadlens.notification_preferences') IS NOT NULL
       AND to_regclass('loadlens.push_subscriptions') IS NOT NULL
       AND to_regclass('loadlens.rest_days') IS NOT NULL
       AND to_regclass('loadlens.analytics_members') IS NOT NULL
       AND to_regclass('loadlens.consents') IS NOT NULL
       AND to_regclass('loadlens.report_assignments') IS NOT NULL
       AND to_regclass('loadlens.report_exports') IS NOT NULL
       AND to_regclass('loadlens.sync_receipts') IS NOT NULL
       AND to_regclass('loadlens.training_logs') IS NOT NULL
       AND to_regclass('loadlens.planned_sessions') IS NOT NULL
       AND to_regclass('loadlens.athlete_session_assignments') IS NOT NULL
       AND to_regclass('loadlens.pending_plan_loads') IS NOT NULL
       AND to_regclass('loadlens.coach_training_logs') IS NOT NULL
       AND to_regclass('loadlens.wellness_logs') IS NOT NULL
       AND to_regclass('loadlens.wellness_submissions') IS NOT NULL
       AND to_regclass('loadlens.coach_wellness_logs') IS NOT NULL
       AND to_regprocedure('loadlens.live_session(uuid)') IS NOT NULL
       AND to_regprocedure('loadlens.join_team(text)') IS NOT NULL
       AND to_regprocedure('loadlens.team_coach_name(uuid)') IS NOT NULL
       AND loadlens.actor_id() IS NULL
    FROM pg_catalog.pg_roles AS r WHERE rolname = current_user
""")


def _check_runtime(connection: Connection) -> None:
    # Supavisor can reject libpq startup options. Scope settings to this transaction.
    connection.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
    connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
    if connection.scalar(_RUNTIME_CHECK) is not True:
        raise SQLAlchemyError("Database runtime security check failed")


class Database:
    def __init__(self, settings: Settings) -> None:
        self.engine = create_engine(
            settings.connection_url(),
            # Membership capacity counts must see the commit that released the team lock.
            isolation_level="READ COMMITTED",
            pool_pre_ping=True,
            pool_size=settings.db_pool_size,
            pool_recycle=600,
            pool_use_lifo=True,
            max_overflow=0,
            pool_timeout=3,
            connect_args={
                "connect_timeout": 3,
            },
            hide_parameters=True,
        )
        event.listen(self.engine, "begin", _check_runtime)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False, autobegin=False)

    def ready(self) -> bool:
        try:
            # The begin hook already executes a live query with the runtime role.
            with self.engine.begin():
                return True
        except SQLAlchemyError:
            return False

    @contextmanager
    def session(self, verified_actor_id: UUID) -> Iterator[Session]:
        with self._sessions.begin() as session:
            session.execute(
                text("SELECT set_config('loadlens.actor_id', :actor_id, true)"),
                {"actor_id": str(verified_actor_id)},
            )
            yield session
