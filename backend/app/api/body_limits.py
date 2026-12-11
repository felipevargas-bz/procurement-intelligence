from fastapi import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send


class BodyLimits:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if (
            scope["type"] != "http"
            or not scope["path"].startswith("/v1/")
            or scope["path"] == "/v1/auth/login"
            or scope["method"] in {"GET", "HEAD"}
        ):
            await self.app(scope, receive, send)
            return

        maximum = 4 * 1024 * 1024 if scope["path"].endswith("/sources/upload") else 1024 * 1024
        count = 0

        async def bounded_receive():
            nonlocal count
            message = await receive()
            if message["type"] == "http.request":
                count += len(message.get("body", b""))
                if count > maximum:
                    raise HTTPException(413, "Request too large")
            return message

        await self.app(scope, bounded_receive, send)
