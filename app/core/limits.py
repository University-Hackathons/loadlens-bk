"""Bound HTTP request memory and verified-account traffic within each API worker."""

from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic
from uuid import UUID

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_response


class AccountBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.windows: OrderedDict[UUID, tuple[float, int]] = OrderedDict()
        self.lock = Lock()

    def check(self, subject: UUID) -> None:
        with self.lock:
            now = monotonic()
            while self.windows and next(iter(self.windows.values()))[0] <= now:
                self.windows.popitem(last=False)
            end, used = self.windows.get(subject, (now + 60, 0))
            if used >= self.limit or (not used and len(self.windows) >= 100_000):
                raise HTTPException(429, headers={"Retry-After": str(ceil(end - now))})
            self.windows[subject] = (end, used + 1)


class BodyLimit:
    def __init__(self, app: ASGIApp, maximum: int):
        self.app = app
        self.maximum = maximum

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isdecimal() or len(length) > 19:
                await error_response(request, 400)(scope, receive, send)
                return
            if int(length) > self.maximum:
                await error_response(request, 413)(scope, receive, send)
                return
        size = 0

        async def bounded() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > self.maximum:
                raise HTTPException(413)
            return message

        await self.app(scope, bounded, send)
