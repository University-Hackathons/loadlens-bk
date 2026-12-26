"""Local synthetic data only. No implicit fallback to application connection settings."""

import argparse
import json
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Environment, postgres_url
from app.jobs.demo.populate import RULES, SCHOOL, populate
from app.jobs.demo.scenarios import HANDLES, SPORTS, ZONE, key, offline, scenario
from app.modules.analytics.engine import DAY

DATABASES = {"loadlens_demo", "loadlens_demo_test"}
type Action = Literal["seed", "reset", "examples"]


class DemoSettings(Environment):
    loadlens_demo: Literal["1"]
    demo_database_url: SecretStr

    def connection_url(self) -> URL:
        url = postgres_url(self.demo_database_url, "loadlens_migrator", production=False)
        if (
            self.app_env == "production"
            or url.host not in {"127.0.0.1", "::1"}
            or url.username != "loadlens_migrator"
            or url.database not in DATABASES
            or url.query
        ):
            raise ValueError("Expected a dedicated local database")
        return url


def run(session: Session, action: Action, anchor: date | None = None) -> dict[str, object]:
    if not session.scalar(
        text("""SELECT current_database() IN ('loadlens_demo','loadlens_demo_test')
        AND inet_server_addr() IN ('127.0.0.1','::1') AND inet_client_addr() IN ('127.0.0.1','::1')
        AND current_user='loadlens_migrator' AND session_user=current_user
        AND to_regclass('loadlens_demo.manifest') IS NOT NULL""")
    ):
        raise ValueError("Local demo database provisioning required")
    session.execute(text("SELECT pg_advisory_xact_lock(4711101)"))
    session.execute(
        text("""LOCK TABLE loadlens.profiles,loadlens.teams,loadlens.institutions
        IN SHARE ROW EXCLUSIVE MODE""")
    )
    manifest = session.execute(text("SELECT * FROM loadlens_demo.manifest")).one_or_none()
    if not manifest and action == "reset":
        return {"synthetic": "already reset"}
    rows = session.execute(text("SELECT handle,id FROM loadlens_demo.identities")).all()
    handles = {row.handle: row.id for row in rows}
    if len(rows) != len(HANDLES) or set(handles) != set(HANDLES):
        raise ValueError("Expected exactly 22 verified synthetic identities")
    ids = [handles[h] for h in HANDLES]
    users = set(session.scalars(text("SELECT id FROM loadlens.profiles")))
    teams = set(session.scalars(text("SELECT id FROM loadlens.teams")))
    schools = set(session.scalars(text("SELECT id FROM loadlens.institutions")))
    today = datetime.now(ZoneInfo(ZONE)).date()
    if manifest:
        owned = set(
            session.scalars(
                text("""SELECT p.id FROM loadlens.profiles p
            JOIN loadlens.consents c ON p.id=c.profile_id WHERE c.kind='self'
            AND c.version='v1' AND c.evidence_ref='synthetic-v1' AND p.role<>'admin'""")
            )
        )
        if (
            manifest.identities != ids
            or users != set(ids)
            or users != owned
            or teams != {key(s) for s in SPORTS}
            or schools != {key(SCHOOL)}
        ):
            raise ValueError("Demo ownership mismatch. No changes made.")
        if action == "reset":
            session.execute(
                text("DELETE FROM loadlens.teams WHERE id=ANY(:ids)"), {"ids": list(teams)}
            )
            session.execute(text("DELETE FROM loadlens.profiles WHERE id=ANY(:ids)"), {"ids": ids})
            session.execute(
                text("DELETE FROM loadlens.institutions WHERE id=:id"), {"id": key(SCHOOL)}
            )
            session.execute(text("DELETE FROM loadlens_demo.manifest WHERE version='synthetic-v1'"))
            return {"synthetic": "reset", "auth_users_deleted": 0}
        if action == "examples":
            return {
                "synthetic": True,
                "anchor": manifest.anchor,
                "preview": scenario(SPORTS[0], manifest.anchor + DAY, ids[2:12]).model_dump(
                    mode="json"
                ),
                "sync": offline(ids[2], manifest.anchor).model_dump(mode="json"),
            }
        if anchor and anchor != manifest.anchor:
            raise ValueError("Reset the existing demo before changing dates")
        return {"synthetic": "already seeded", "anchor": manifest.anchor, "rules": RULES.version}
    if users or teams or schools or action != "seed":
        raise ValueError("Seed requires an empty, dedicated demo database")
    anchor = anchor or today
    if anchor > today or anchor.year < 2000:
        raise ValueError("Use a nonfuture local date from 2000 onwards")
    populate(session, ids, anchor)
    session.execute(
        text("INSERT INTO loadlens_demo.manifest VALUES('synthetic-v1',:day,:ids)"),
        {"day": anchor, "ids": ids},
    )
    return {"synthetic": "seeded", "anchor": anchor, "rules": RULES.version}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    cmds.add_parser("seed").add_argument("--as-of", type=date.fromisoformat)
    cmds.add_parser("reset").add_argument(
        "--confirm-synthetic-reset", required=True, action="store_true"
    )
    cmds.add_parser("examples")
    args = parser.parse_args()
    try:
        url = DemoSettings().connection_url()
    except (ValidationError, ValueError):
        parser.error("Require nonproduction APP_ENV, LOADLENS_DEMO=1 and local DEMO_DATABASE_URL")
    engine = create_engine(
        url,
        hide_parameters=True,
        connect_args={
            "hostaddr": url.host,
            "connect_timeout": 4,
            "options": "-c lock_timeout=5s -c timezone=UTC",
        },
    )
    try:
        with Session(engine) as session, session.begin():
            result = run(session, args.action, getattr(args, "as_of", None))
    except (SQLAlchemyError, ValidationError):
        parser.error("Demo operation failed. Check local database setup and schema version.")
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        engine.dispose()
    print(json.dumps(result, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
