from alembic import context
from alembic.runtime.environment import NameFilterParentNames
from sqlalchemy import create_engine, pool, text

from app.core.config import MigrationSettings
from app.db.base import SCHEMA, Base
from app.modules.accounts import models  # noqa: F401
from app.modules.admin import models as admin_models  # noqa: F401
from app.modules.analytics import models as analytics_models  # noqa: F401
from app.modules.coach_risk import models as coach_models  # noqa: F401
from app.modules.heat import models as heat_models  # noqa: F401
from app.modules.injuries import models as injury_models  # noqa: F401
from app.modules.notifications import models as notification_models  # noqa: F401
from app.modules.planner import models as planner_models  # noqa: F401
from app.modules.readiness import models as readiness_models  # noqa: F401
from app.modules.reports import models as report_models  # noqa: F401
from app.modules.sync import models as sync_models  # noqa: F401
from app.modules.teams import models as team_models  # noqa: F401
from app.modules.training_logs import models as training_models  # noqa: F401
from app.modules.wellness_logs import models as wellness_models  # noqa: F401


def include_name(name: str | None, type_: str, parent_names: NameFilterParentNames) -> bool:
    if type_ == "schema":
        return name == SCHEMA
    return True


def run_migrations() -> None:
    if context.is_offline_mode():
        context.configure(
            dialect_name="postgresql", version_table_schema=SCHEMA, literal_binds=True
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(
        MigrationSettings().connection_url(),
        poolclass=pool.NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": 10},
    )
    with engine.begin() as connection:
        if connection.scalar(text("SELECT current_user")) != "loadlens_migrator":
            raise RuntimeError("Unexpected migration role")
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        if not connection.scalar(text("SELECT pg_try_advisory_xact_lock(121296, 1)")):
            raise RuntimeError("Another LoadLens migration is running")
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_object=lambda obj, name, kind, reflected, compare: (
                not (kind == "table" and getattr(obj, "schema", None) == "auth")
            ),
            include_schemas=True,
            include_name=include_name,
            version_table_schema=SCHEMA,
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
