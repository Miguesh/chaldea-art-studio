from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from art_studio.config import LOOPBACK, Settings


class LocalAccess:
    def __init__(self, app: ASGIApp, config: Settings):
        self.app = app
        self.ports = {config.app_port, 5173}
        self.limit = config.max_image_bytes + 65536
        self.container = config.app_container

    def permitted(self, value: str, *, origin: bool) -> bool:
        try:
            parsed = urlsplit(value if origin else f"http://{value}")
            return (
                parsed.scheme == "http"
                and parsed.hostname in LOOPBACK
                and parsed.username is None
                and not any((parsed.path, parsed.query, parsed.fragment))
                and (not origin or parsed.port in self.ports)
            )
        except ValueError:
            return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        client = scope.get("client")
        length = headers.get("content-length")
        error: tuple[int, str] | None = None
        if not client or (not self.container and client[0] not in LOOPBACK):
            error = (403, "Use a loopback connection")
        elif not self.permitted(headers.get("host", ""), origin=False):
            error = (400, "Host rejected")
        elif (
            "origin" in headers
            and not self.permitted(headers["origin"], origin=True)
            or headers.get("sec-fetch-site") == "cross-site"
        ):
            error = (403, "Origin rejected")
        elif length is not None and (not length.isdecimal() or len(length) > 12 or int(length) > self.limit):
            error = (413, "Request body exceeds upload limit")
        if error:
            await JSONResponse({"detail": error[1]}, status_code=error[0])(scope, receive, send)
            return

        received = 0

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise HTTPException(413, "Request body exceeds upload limit")
            return message

        async def secured_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["X-Frame-Options"] = "DENY"
                response_headers["Referrer-Policy"] = "no-referrer"
                response_headers["Content-Security-Policy"] = (
                    "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                    "form-action 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
                )
            await send(message)

        await self.app(scope, bounded_receive, secured_send)
