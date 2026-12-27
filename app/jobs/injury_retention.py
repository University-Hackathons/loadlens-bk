"""Daily offline purge of expired reports and content-free access records."""

from sqlalchemy import Engine, create_engine, text

from app.core.config import MigrationSettings


def run(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM loadlens.injury_reports WHERE expires_at<=now()"))
        conn.execute(
            text("""DELETE FROM loadlens.injury_access
            WHERE created_at<=now()-interval '90 days'""")
        )


def main() -> None:
    db = create_engine(
        MigrationSettings().connection_url(),
        hide_parameters=True,
        connect_args={"connect_timeout": 10},
    )
    try:
        run(db)
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
