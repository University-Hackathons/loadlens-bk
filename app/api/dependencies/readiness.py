from typing import Annotated

from fastapi import Depends, Request

from app.modules.readiness import service


def get_engine(request: Request) -> service.Readiness:
    return service.Readiness(
        service.policy(request.app.state.settings),
        getattr(request.app.state, "readiness_provider", service.no_context),
    )


Engine = Annotated[service.Readiness, Depends(get_engine)]
