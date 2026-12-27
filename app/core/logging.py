import json
import logging
from datetime import UTC, datetime
from logging.config import dictConfig


class JsonFormatter(logging.Formatter):
    """Only emit known fields. Server messages, SQL, request values and traces are untrusted."""

    def format(self, record: logging.LogRecord) -> str:
        fields = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "event": "server",
        }
        if record.name == "loadlens" and record.msg in (
            "application_started",
            "application_stopped",
            "request_completed",
            "job_started",
            "job_completed",
            "process_failed",
        ):
            fields["event"] = record.msg
            for key in (
                "request_id",
                "method",
                "route",
                "status",
                "duration_ms",
                "error_type",
                "job",
            ):
                if key in record.__dict__:
                    fields[key] = record.__dict__[key]
        return json.dumps(fields)


def configure_logging() -> None:
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"json": {"()": JsonFormatter}},
            "handlers": {
                "stdout": {
                    "class": "logging.StreamHandler",
                    "formatter": "json",
                    "stream": "ext://sys.stdout",
                }
            },
            "root": {"level": "INFO", "handlers": ["stdout"]},
            "loggers": {
                "uvicorn": {"handlers": [], "propagate": True},
                "uvicorn.error": {"handlers": [], "propagate": True},
                "uvicorn.access": {"handlers": [], "propagate": False},
            },
        }
    )
