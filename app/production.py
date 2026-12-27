"""Render entry points. Keep raw startup and job exceptions out of provider logs."""

import logging
import os
import sys

import uvicorn

from app.core.config import Settings
from app.core.logging import configure_logging

logger = logging.getLogger("loadlens")


def web() -> None:
    from app.main import create_app

    if any(
        os.environ.get(key)
        for key in (
            "MIGRATION_DATABASE_URL",
            "SUPABASE_DELETION_SECRET",
            "SUPABASE_SERVICE_ROLE_KEY",
            "FCM_CREDENTIALS_FILE",
            "LOADLENS_DEMO",
        )
    ):
        raise ValueError("Remove privileged configuration from web service")
    settings = Settings(_env_file=None)
    port = int(os.environ.get("PORT", "8000"))
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=port,
        workers=1,
        log_config=None,
        access_log=False,
        server_header=False,
        proxy_headers=False,
        timeout_graceful_shutdown=25,
    )


def main(command: str) -> int:
    configure_logging()
    try:
        if os.environ.get("APP_ENV") != "production":
            raise ValueError("Production configuration required")
        if command == "web":
            web()
            return 0
        if command not in {"schedule", "deliver", "retention"}:
            raise ValueError("Unknown job")
        logger.info("job_started", extra={"job": command})
        if command == "retention":
            from app.jobs.injury_retention import main as purge

            purge()
        else:
            from app.jobs.notifications import run_job

            run_job(command)
        logger.info("job_completed", extra={"job": command})
        return 0
    except Exception as exc:
        logger.error(
            "process_failed",
            extra={
                "job": command if command in {"web", "schedule", "deliver", "retention"} else None,
                "error_type": type(exc).__name__,
            },
        )
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
