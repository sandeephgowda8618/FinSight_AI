"""Single-use onboarding and recovery. Plaintext codes cross only the delivery boundary."""

from email.message import EmailMessage
import os
from pathlib import Path
import secrets
import smtplib
import ssl
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr

from app.auth import hash_password, token_digest
from app.database import connect
from app.platform_api import audit
from app.throttle import (
    is_blocked,
    load_throttle_config,
    make_throttle_key,
    record_failure,
)


class Address(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr


class Invitation(Address):
    display_name: str = Field(min_length=1, max_length=160, pattern=r"\S")


class Reset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=32, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=1024)


def _ensure_delivery() -> None:
    if os.getenv("LOCAL_MAILBOX") and os.getenv("APP_ENV", "development") in {
        "development",
        "test",
    }:
        return
    if not os.getenv("SMTP_HOST") or not os.getenv("SMTP_FROM"):
        raise HTTPException(503, "Email delivery is not configured")


def _deliver(email: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Set your FinSight AI password"
    message["To"] = email
    message["From"] = os.getenv("SMTP_FROM", "noreply@example.invalid")
    message.set_content(
        f"Enter this single-use code in FinSight AI within 20 minutes.\n{code}\n"
    )
    local = os.getenv("LOCAL_MAILBOX")
    if local and os.getenv("APP_ENV", "development") in {"development", "test"}:
        directory = Path(local).expanduser().resolve()
        if directory.is_relative_to(Path(__file__).resolve().parents[3]):
            raise ValueError("Mailbox must be outside the checkout")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.stat().st_mode & 0o077 or directory.stat().st_uid != os.getuid():
            raise ValueError("Mailbox must be private")
        with os.fdopen(
            os.open(
                directory / f"{uuid4()}.eml",
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            ),
            "wb",
        ) as file:
            file.write(message.as_bytes())
        return
    if not os.getenv("SMTP_FROM") or not os.getenv("SMTP_HOST"):
        raise ValueError("Mail delivery unavailable")
    with smtplib.SMTP_SSL(
        os.environ["SMTP_HOST"],
        int(os.getenv("SMTP_PORT", "465")),
        context=ssl.create_default_context(),
        timeout=5,
    ) as smtp:
        if os.getenv("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(message)


def _issue(request: Request, email: str, user_id: UUID, code: str, digest: str) -> None:
    try:
        _deliver(email, code)
    except (OSError, smtplib.SMTPException, KeyError, ValueError):
        with connect() as conn:
            conn.execute(
                "UPDATE password_reset_tokens SET consumed_at=now() WHERE token_hash=%s",
                (digest,),
            )
            audit(conn, request, None, "password.delivery", "user", user_id, "failure")


def _schedule(conn, request, tasks, email, user_id):
    code = secrets.token_urlsafe(32)
    digest = token_digest(code)
    conn.execute(
        "UPDATE password_reset_tokens SET consumed_at=now() WHERE user_id=%s AND consumed_at IS NULL",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO password_reset_tokens(user_id,token_hash,expires_at)
                    VALUES (%s,%s,now()+interval '20 minutes')""",
        (user_id, digest),
    )
    tasks.add_task(_issue, request, email, user_id, code, digest)


def build_recovery(current_user, check_origin, step_up):
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    @router.post("/admin/invitations", status_code=202)
    def invite(
        body: Invitation,
        request: Request,
        tasks: BackgroundTasks,
        user=Depends(current_user),
    ):
        if "platform.admin" not in user["permissions"]:
            with connect() as conn:
                audit(
                    conn,
                    request,
                    user["user_id"],
                    "user.invite",
                    "user",
                    None,
                    "denied",
                )
            raise HTTPException(403, "Permission denied")
        step_up(request, user)
        _ensure_delivery()
        email = str(body.email).lower()
        with connect() as conn:
            row = conn.execute(
                """INSERT INTO users(email,display_name,account_status)
                VALUES (%s,%s,'invited') ON CONFLICT ((lower(email))) DO UPDATE SET
                display_name=excluded.display_name WHERE users.account_status='invited'
                AND users.deleted_at IS NULL RETURNING user_id""",
                (email, body.display_name),
            ).fetchone()
            if not row:
                raise HTTPException(409, "Account already exists")
            _schedule(conn, request, tasks, email, row[0])
            audit(conn, request, user["user_id"], "user.invite", "user", row[0])
        return {"status": "accepted"}

    @router.post("/auth/recovery-requests", status_code=202)
    def recover(body: Address, request: Request, tasks: BackgroundTasks):
        _ensure_delivery()
        email = str(body.email).lower()
        config = load_throttle_config()
        accepted = {"status": "accepted"}
        with connect() as conn:
            for scope, value in [
                ("ip", request.client.host if request.client else "unknown"),
                ("account", email),
            ]:
                key = make_throttle_key(config.secret, scope, "recovery:" + value)
                if is_blocked(conn, scope_type=scope, key_hash=key):
                    return accepted
                record_failure(conn, scope_type=scope, key_hash=key, config=config)
            row = conn.execute(
                """SELECT user_id FROM users WHERE lower(email)=%s
                AND account_status='active' AND deleted_at IS NULL FOR UPDATE""",
                (email,),
            ).fetchone()
            if row:
                _schedule(conn, request, tasks, email, row[0])
            audit(
                conn, request, None, "password.request", "user", row[0] if row else None
            )
        return accepted

    @router.post("/auth/password-resets", status_code=204)
    def reset(body: Reset, request: Request):
        digest = token_digest(body.code.get_secret_value())
        with connect() as conn:
            row = conn.execute(
                """SELECT u.user_id,u.account_status FROM users u JOIN password_reset_tokens t
                USING(user_id) WHERE t.token_hash=%s AND t.expires_at>now() AND t.consumed_at IS NULL
                AND u.deleted_at IS NULL AND u.account_status IN ('active','invited') FOR UPDATE OF u""",
                (digest,),
            ).fetchone()
            if (
                row
                and conn.execute(
                    """UPDATE password_reset_tokens SET consumed_at=now()
                    WHERE token_hash=%s AND consumed_at IS NULL AND expires_at>clock_timestamp()
                    RETURNING user_id""",
                    (digest,),
                ).fetchone()
            ):
                conn.execute(
                    """UPDATE users SET password_hash=%s, account_status='active',
                    email_verified_at=COALESCE(email_verified_at,now()), updated_at=now()
                    WHERE user_id=%s""",
                    (hash_password(body.new_password.get_secret_value()), row[0]),
                )
                audit(
                    conn,
                    request,
                    row[0],
                    "user.accept" if row[1] == "invited" else "password.reset",
                    "user",
                    row[0],
                )
                return
            audit(conn, request, None, "password.reset", "user", None, "failure")
        raise HTTPException(400, "Code is invalid or expired")

    return router
