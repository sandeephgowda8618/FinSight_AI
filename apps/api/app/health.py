"""Public process and dependency checks for the current API instance."""

from collections import OrderedDict
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import math
import os
from threading import Lock
from time import monotonic
from typing import Generic, Literal, TypeVar
from urllib.parse import urlsplit

import psycopg
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.database import connect
from app.throttle import load_throttle_config

router = APIRouter(prefix="/api/v1/health", tags=["Platform"])


class Live(BaseModel):
    status: Literal["live"] = "live"


class Ready(BaseModel):
    status: Literal["ready", "degraded"]
    postgresql: Literal["available"] = "available"
    ollama: Literal["available", "unavailable", "not_configured"]


Payload = TypeVar("Payload", Live, Ready)


class ProbeSuccess(BaseModel, Generic[Payload]):
    request_id: str
    data: Payload


class ProbeError(BaseModel):
    code: Literal["RATE_LIMITED", "DEPENDENCY_UNAVAILABLE"]
    message: str


class ProbeFailure(BaseModel):
    request_id: str
    error: ProbeError


# Bounded per-worker windows. A readiness burst cannot consume the live quota.
_windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()
_lock = Lock()


def _retry_after(request: Request) -> int:
    key = (request.client.host if request.client else "unknown", request.url.path)
    with _lock:
        now = monotonic()
        deadline, count = _windows.pop(key, (now + 60, 0))
        if now >= deadline:
            deadline, count = now + 60, 0
        _windows[key] = deadline, count + 1
        if len(_windows) > 4096:
            _windows.popitem(last=False)
        return math.ceil(deadline - now) if count >= 60 else 0


def _ollama_status() -> Literal["available", "unavailable", "not_configured"]:
    origin = os.getenv("OLLAMA_BASE_URL", "").strip()
    if not origin:
        return "not_configured"
    try:
        url = urlsplit(origin)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
        ):
            return "unavailable"
        transport = HTTPSConnection if url.scheme == "https" else HTTPConnection
        connection = transport(url.hostname, url.port, timeout=1)
        try:
            connection.request("GET", "/api/version")
            with connection.getresponse() as result:
                if result.status == 200:
                    body = json.loads(result.read(4097))
                    if (
                        isinstance(body, dict)
                        and isinstance(body.get("version"), str)
                        and body["version"]
                    ):
                        return "available"
        finally:
            connection.close()
    except (ValueError, OSError, HTTPException, RecursionError):
        return "unavailable"
    return "unavailable"


def _ready() -> bool:
    if not os.getenv("DATABASE_URL"):
        return False
    try:
        load_throttle_config()
        with connect() as conn:
            conn.execute("SET LOCAL statement_timeout = '1000ms'")
            # Resolve every required relation and check read access without fetching records.
            conn.execute("""
                SELECT 1 FROM users UNION ALL
                SELECT 1 FROM portfolio_transactions UNION ALL
                SELECT 1 FROM risk_runs UNION ALL
                SELECT 1 FROM risk_stress_results UNION ALL
                SELECT 1 FROM conversations UNION ALL
                SELECT 1 FROM research_collections UNION ALL
                SELECT 1 FROM tool_invocations UNION ALL
                SELECT 1 FROM messages UNION ALL
                SELECT 1 FROM notifications UNION ALL
                SELECT 1 FROM notification_preferences UNION ALL
                SELECT 1 FROM report_data_snapshots UNION ALL
                SELECT 1 FROM workflow_steps UNION ALL
                SELECT 1 FROM workflow_runs UNION ALL
                SELECT 1 FROM workflow_schedules UNION ALL
                SELECT 1 FROM alert_events UNION ALL
                SELECT 1 FROM screen_runs UNION ALL
                SELECT 1 FROM signals UNION ALL
                SELECT 1 FROM backtest_runs UNION ALL
                SELECT 1 FROM reports UNION ALL
                SELECT 1 FROM research_documents UNION ALL
                SELECT 1 FROM document_versions UNION ALL
                SELECT 1 FROM document_chunks UNION ALL
                SELECT 1 FROM portfolios UNION ALL
                SELECT 1 FROM portfolio_snapshots UNION ALL
                SELECT 1 FROM portfolio_positions UNION ALL
                SELECT 1 FROM instruments UNION ALL
                SELECT 1 FROM exchanges UNION ALL
                SELECT 1 FROM source_registry UNION ALL
                SELECT 1 FROM data_snapshots UNION ALL
                SELECT 1 FROM ingestion_batches UNION ALL
                SELECT 1 FROM raw_data_records UNION ALL
                SELECT 1 FROM data_quality_issues UNION ALL
                SELECT 1 FROM price_bars UNION ALL
                SELECT 1 FROM watchlists UNION ALL
                SELECT 1 FROM watchlist_items UNION ALL
                SELECT 1 FROM dashboard_layouts UNION ALL
                SELECT 1 FROM dashboard_widgets UNION ALL
                SELECT 1 FROM user_preferences UNION ALL
                SELECT 1 FROM roles UNION ALL
                SELECT 1 FROM auth_sessions UNION ALL
                SELECT 1 FROM permissions UNION ALL
                SELECT 1 FROM role_permissions UNION ALL
                SELECT 1 FROM audit_events UNION ALL
                SELECT 1 FROM auth_login_throttle UNION ALL
                SELECT 1 FROM mfa_factors UNION ALL
                SELECT 1 FROM mfa_login_challenges UNION ALL
                SELECT 1 FROM mfa_totp_replay_guard UNION ALL
                SELECT 1 FROM workspaces UNION ALL
                SELECT 1 FROM workspace_members UNION ALL
                SELECT 1 FROM ai_providers UNION ALL
                SELECT 1 FROM ai_models UNION ALL
                SELECT 1 FROM ai_config_versions UNION ALL
                SELECT 1 FROM execution_runs UNION ALL
                SELECT 1 FROM execution_steps UNION ALL
                SELECT 1 FROM execution_events UNION ALL
                SELECT 1 FROM document_index_jobs UNION ALL
                SELECT 1 FROM document_embedding_stage UNION ALL
                SELECT 1 FROM background_jobs UNION ALL
                SELECT 1 FROM job_attempts UNION ALL
                SELECT 1 FROM password_reset_tokens UNION ALL
                SELECT 1 FROM api_credentials UNION ALL
                SELECT 1 FROM data_export_requests UNION ALL
                SELECT 1 FROM account_deletion_requests UNION ALL
                SELECT 1 FROM service_health_checks UNION ALL
                SELECT 1 FROM user_connections
                LIMIT 0
            """)
    except (psycopg.Error, ValueError):
        return False
    return True


def _failure(
    request_id: str, status: int, error: ProbeError, **headers: str
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        headers={"Cache-Control": "no-store", **headers},
        content=ProbeFailure(request_id=request_id, error=error).model_dump(),
    )


def _start(request: Request, response: Response) -> str | JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    request_id = request.state.request_id
    wait = _retry_after(request)
    if wait:
        return _failure(
            request_id,
            429,
            ProbeError(code="RATE_LIMITED", message="Probe limit exceeded."),
            **{"Retry-After": str(wait)},
        )
    return request_id


@router.get(
    "/live",
    operation_id="get_health_live",
    response_model=ProbeSuccess[Live],
    responses={429: {"model": ProbeFailure}},
)
async def live(
    request: Request, response: Response
) -> ProbeSuccess[Live] | JSONResponse:
    request_id = _start(request, response)
    if isinstance(request_id, JSONResponse):
        return request_id
    return ProbeSuccess[Live](request_id=request_id, data=Live())


@router.get(
    "/ready",
    operation_id="get_health_ready",
    response_model=ProbeSuccess[Ready],
    responses={429: {"model": ProbeFailure}, 503: {"model": ProbeFailure}},
)
def ready(request: Request, response: Response) -> ProbeSuccess[Ready] | JSONResponse:
    request_id = _start(request, response)
    if isinstance(request_id, JSONResponse):
        return request_id
    if not _ready():
        return _failure(
            request_id,
            503,
            ProbeError(
                code="DEPENDENCY_UNAVAILABLE", message="Required service unavailable."
            ),
        )
    ollama = _ollama_status()
    status = "degraded" if ollama == "unavailable" else "ready"
    return ProbeSuccess[Ready](
        request_id=request_id, data=Ready(status=status, ollama=ollama)
    )
