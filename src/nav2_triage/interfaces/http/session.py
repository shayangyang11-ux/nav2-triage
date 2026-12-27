"""One-time local bootstrap, cookie authentication and same-origin write protection."""

import secrets
from uuid import uuid4

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nav2_triage.application.workbench.contracts import Contract

PREFIX = "/api/v1"
SESSION = PREFIX + "/session"
MAX_BODY = 16384
MAX_UPLOAD = 1024 * 1024 * 1024


class Ticket(Contract):
    csrf_token: str


def problem(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "request_id": request.state.request_id},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _matches(value: str, expected: str) -> bool:
    return value.isascii() and secrets.compare_digest(value, expected)


class LocalSession:
    def __init__(self, port: int, code: str) -> None:
        self.host = f"127.0.0.1:{port}"
        self.origin = "http://" + self.host
        self.cookie = f"nt_session_{port}"
        self._code = code
        self._token = secrets.token_urlsafe(32)
        self._csrf = secrets.token_urlsafe(32)

    def exchange(self, request: Request, response: Response) -> Ticket | JSONResponse:
        if not self._code or not _matches(
            request.headers.get("authorization", ""), "Bearer " + self._code
        ):
            return problem(request, 401, "invalid_code", "Enter the unused startup code")
        self._code = ""
        response.set_cookie(self.cookie, self._token, httponly=True, samesite="strict", path=PREFIX)
        return self.ticket()

    def ticket(self) -> Ticket:
        return Ticket(csrf_token=self._csrf)

    def check(self, request: Request) -> JSONResponse | None:
        headers = request.headers
        if headers.getlist("host") != [self.host]:
            return problem(request, 403, "invalid_host", "Use the configured loopback address")
        origin = headers.getlist("origin")
        if (origin or request.method != "GET") and origin != [self.origin]:
            return problem(request, 403, "invalid_origin", "Same-origin request required")
        if request.method == "POST" and request.url.path == SESSION:
            return None
        if request.method == "GET" and (
            request.url.path == "/" or request.url.path.startswith("/assets/")
        ):
            return None
        if not _matches(request.cookies.get(self.cookie, ""), self._token):
            return problem(request, 401, "unauthorized", "Start a local session")
        if request.method != "GET" and not _matches(headers.get("x-csrf-token", ""), self._csrf):
            return problem(request, 403, "csrf", "Send the session CSRF token")
        return None


class LocalBoundary:
    def __init__(self, app: ASGIApp, session: LocalSession) -> None:
        self.app = app
        self.session = session

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request.state.request_id = uuid4().hex
        error = self.session.check(request)
        if error is not None:
            await error(scope, receive, send)
            return
        if request.method == "POST":
            upload = request.url.path == PREFIX + "/imports"
            size = request.headers.get("content-length", "0")
            if (
                "transfer-encoding" in request.headers
                or not size.isascii()
                or not size.isdecimal()
                or len(size) > 10
                or int(size)
                > (
                    MAX_UPLOAD
                    if upload
                    else 65536
                    if request.url.path.endswith("/revisions")
                    else MAX_BODY
                )
                or (upload and not int(size))
            ):
                await problem(request, 413, "body_limit", "Missing or oversized request length")(
                    scope, receive, send
                )
                return
            if int(size) and not (
                upload
                or request.url.path == PREFIX + "/cases"
                or request.url.path.endswith(
                    (
                        "/runs",
                        "/revisions",
                        "/reviews",
                        "/reopen",
                        "/context",
                        "/experiments",
                        "/engineering/decision",
                    )
                )
            ):
                await problem(request, 422, "unexpected_body", "This command does not take a body")(
                    scope, receive, send
                )
                return

        async def outgoing(message: Message) -> None:
            if message["type"] == "http.response.start":
                # Windows registry mappings can classify .js as plain text.
                if (
                    request.url.path.startswith("/assets/")
                    and request.url.path.endswith(".js")
                    and message["status"] == 200
                ):
                    MutableHeaders(scope=message)["content-type"] = "text/javascript; charset=utf-8"
                message["headers"].extend(
                    [
                        (b"cache-control", b"no-store"),
                        (b"x-content-type-options", b"nosniff"),
                        (
                            b"content-security-policy",
                            b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                        ),
                        (b"x-request-id", request.state.request_id.encode()),
                    ]
                )
            await send(message)

        await self.app(scope, receive, outgoing)
