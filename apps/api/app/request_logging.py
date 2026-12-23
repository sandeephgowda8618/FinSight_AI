"""One allowlisted JSON event per API request, separate from durable audit records."""

from datetime import UTC, datetime
import os
import json
import logging
from time import perf_counter
from uuid import UUID, uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_logger = logging.getLogger("finsight.requests")
_logger.setLevel(logging.INFO)
_logger.propagate = False
if not _logger.handlers:
    _logger.addHandler(logging.StreamHandler())

_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}


def write_event(event: dict) -> None:
    _logger.log(
        logging.getLevelNamesMapping()[event["level"]],
        json.dumps(event, separators=(",", ":")),
    )


def _record(
    scope: Scope, started: float, status: int, request_id: str, correlation: UUID
) -> None:
    if status >= 500:
        level, outcome = logging.ERROR, "failure"
    elif status >= 400:
        level, outcome = logging.WARNING, "rejected"
    else:
        level, outcome = logging.INFO, "success"

    # Never serialize the scope, raw URL, headers, bodies or exception messages.
    event = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": logging.getLevelName(level),
        "service": "finsight-api",
        "event": "http.request",
        "request_id": request_id,
        "correlation_id": str(correlation),
        "method": scope["method"] if scope["method"] in _METHODS else "OTHER",
        "route": getattr(scope.get("route"), "path", "unmatched"),
        "status": status,
        "outcome": outcome,
        "duration_ms": round((perf_counter() - started) * 1000, 3),
    }
    run_id = scope.get("state", {}).get("run_id")
    if isinstance(run_id, UUID):
        event["run_id"] = str(run_id)
    write_event(event)


class RequestLoggingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        request_id = f"req_{uuid4().hex}"
        state = scope.setdefault("state", {})
        supplied = Headers(scope=scope).get("X-Correlation-ID", "").strip()
        try:
            correlation = UUID(supplied) if supplied else uuid4()
        except ValueError:
            correlation = uuid4()
            state["invalid_correlation"] = True

        state.update(request_id=request_id, auth_correlation_id=correlation)
        status = 500
        sent = False

        async def send_with_ids(message: Message) -> None:
            nonlocal status, sent
            if message["type"] == "http.response.start":
                sent = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Correlation-ID"] = str(correlation)
            await send(message)

        try:
            path = scope["path"]
            if (
                os.getenv("APP_ENV", "").lower() == "production"
                and scope["scheme"] != "https"
            ):
                response = JSONResponse({"detail": "HTTPS required"}, status_code=400)
                await response(scope, receive, send_with_ids)
            elif state.get("invalid_correlation") and (
                path in {"/auth/login", "/auth/logout"}
                or path.startswith(("/auth/sessions", "/auth/mfa"))
            ):
                response = JSONResponse(
                    {"detail": "Invalid X-Correlation-ID"}, status_code=400
                )
                await response(scope, receive, send_with_ids)
            else:
                await self.app(scope, receive, send_with_ids)
        except Exception:
            status = 500
            if sent:
                raise
            # Do not pass private exception text to the server's traceback logger.
            response = JSONResponse(
                {"detail": "Internal server error"}, status_code=500
            )
            await response(scope, receive, send_with_ids)
        finally:
            _record(scope, started, status, request_id, correlation)
