"""Operator-approved Ollama origins only. No redirects, credentials or prompt logging."""

from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import os
import re
from typing import Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    temperature: float = Field(default=0.2, ge=0, le=2)
    top_p: float = Field(default=0.9, gt=0, le=1)
    max_tokens: int = Field(default=256, ge=1, le=4096)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(max_length=512)
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,159}$")
    parameters: Parameters = Field(default_factory=Parameters)


class Unavailable(Exception):
    """Safe provider failure. Never carry provider text across the boundary."""


class Provider(Protocol):
    def models(self) -> list[str]: ...
    def infer(self, draft: Draft) -> None: ...


def origins() -> list[str]:
    values = [
        os.getenv("OLLAMA_BASE_URL", ""),
        *os.getenv("OLLAMA_ALLOWED_ORIGINS", "").split(","),
    ]
    approved = []
    for value in values:
        value = value.strip().rstrip("/")
        try:
            url = urlsplit(value)
            if (
                url.scheme in {"http", "https"}
                and url.hostname
                and url.username is None
                and not url.path
                and not url.query
                and not url.fragment
                and url.port != 0
            ):
                approved.append(value)
        except ValueError:
            continue
    return list(dict.fromkeys(approved))


class Ollama:
    def __init__(self, origin: str):
        if origin not in origins():
            raise Unavailable()
        self.url = urlsplit(origin)

    def _call(
        self, path: str, payload: dict | None = None, *, timeout: int | None = None
    ) -> dict:
        transport = HTTPSConnection if self.url.scheme == "https" else HTTPConnection
        connection = transport(
            self.url.hostname, self.url.port, timeout=timeout or (10 if payload else 2)
        )
        try:
            connection.request(
                "POST" if payload else "GET",
                path,
                json.dumps(payload) if payload else None,
                {"Content-Type": "application/json"},
            )
            with connection.getresponse() as response:
                if response.status != 200:
                    raise Unavailable()
                raw = response.read(1048577)
                if len(raw) > 1048576:
                    raise Unavailable()
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise Unavailable()
                return body
        except (OSError, HTTPException, ValueError, RecursionError):
            raise Unavailable() from None
        finally:
            connection.close()

    def models(self) -> list[str]:
        items = self._call("/api/tags").get("models")
        if not isinstance(items, list):
            raise Unavailable()
        return sorted(
            {
                item["name"]
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("name"), str)
                and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,159}", item["name"])
            }
        )

    def infer(self, draft: Draft) -> None:
        if draft.model not in self.models():
            raise Unavailable()
        body = self._call(
            "/api/generate",
            {
                "model": draft.model,
                "stream": False,
                "prompt": "Reply with OK.",
                "options": {
                    "temperature": draft.parameters.temperature,
                    "top_p": draft.parameters.top_p,
                    "num_predict": min(8, draft.parameters.max_tokens),
                },
            },
        )
        if body.get("done") is not True or not isinstance(body.get("response"), str):
            raise Unavailable()
