"""Private document intake, versions, keyword search and optional local research."""

import os
from hashlib import sha256
from urllib.parse import unquote
from uuid import UUID
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.extract import TYPES, extract, pdf_command
from app.database import connect
from app.platform_api import audit
from app.research import Filters, research_routes, vector_ready
from app.workspace_access import authorize


class Search(Filters):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=160)


def limit():
    try:
        value = int(os.getenv("DOCUMENT_MAX_BYTES", "262144"))
    except ValueError:
        value = 0
    if not 1 <= value <= 1048576:
        raise HTTPException(503, "Document configuration unavailable")
    return value


def chunks(text):
    offset = index = 0
    for page, section in enumerate(text.split("\f"), 1):
        start = 0
        while start < len(section):
            end = min(start + 1200, len(section))
            if end < len(section):
                split = max(
                    section.rfind(" ", start + 600, end),
                    section.rfind("\n", start + 600, end),
                )
                if split >= 0:
                    end = split + 1
            part = section[start:end]
            if part.strip():
                yield (
                    index,
                    part,
                    page,
                    offset + start,
                    offset + end,
                    sha256(part.encode()).hexdigest(),
                )
                index += 1
            start = end
        offset += len(section) + 1


def store(request, workspace, actor, name, raw, maximum, mime, document_id, expected):
    try:
        name = unquote(name, errors="strict")
        text = extract(name, mime, raw, maximum)
        if (
            not text.strip()
            or any(ord(c) < 32 and c not in "\r\n\t\f" for c in text)
            or text.count("\f") >= 1024
        ):
            raise ValueError
        parts = list(chunks(text))
        if not parts or len(parts) > 1024:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Document extraction failed") from None
    digest = sha256(raw).hexdigest()
    with connect() as conn:
        authorize(conn, workspace, actor, "documents.create")
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"document:{workspace}:{actor}",),
        )
        existing = conn.execute(
            """SELECT d.research_document_id,v.version_number,v.is_active
            FROM research_documents d JOIN document_versions v USING(research_document_id)
            WHERE d.workspace_id=%s AND d.owner_user_id=%s AND v.content_hash=%s
            AND d.lifecycle_status<>'deleted' LIMIT 1""",
            (workspace, actor, digest),
        ).fetchone()
        previous = None
        number = 1
        if document_id is not None:
            authorize(conn, workspace, actor, "documents.manage")
            current = conn.execute(
                """SELECT v.document_version_id,v.version_number FROM research_documents d
                JOIN document_versions v USING(research_document_id)
                WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.research_document_id=%s
                AND d.lifecycle_status='indexed' AND v.is_active FOR UPDATE""",
                (workspace, actor, document_id),
            ).fetchone()
            if not current:
                raise HTTPException(404, "Document unavailable")
            if existing and existing[0] == document_id and existing[2]:
                return {"document_id": document_id, "duplicate": True}
            if expected != current[1] or existing:
                raise HTTPException(409, "Version changed or content already used")
            doc = document_id
            previous, number = current[0], current[1] + 1
            conn.execute(
                "UPDATE document_versions SET is_active=false WHERE document_version_id=%s",
                (previous,),
            )
            conn.execute(
                "UPDATE research_documents SET content_hash=%s,updated_at=now() WHERE research_document_id=%s",
                (digest, doc),
            )
        else:
            if existing:
                if not existing[2]:
                    raise HTTPException(
                        409, "Content already exists in version history"
                    )
                return {"document_id": existing[0], "duplicate": True}
            doc = conn.execute(
                """INSERT INTO research_documents(workspace_id,owner_user_id,document_type,title,content_hash,lifecycle_status)
                VALUES (%s,%s,'user_document',%s,%s,'processing') RETURNING research_document_id""",
                (workspace, actor, name, digest),
            ).fetchone()[0]
        version = conn.execute(
            """INSERT INTO document_versions(research_document_id,version_number,supersedes_version_id,mime_type,size_bytes,
            malware_scan_status,content_hash,extracted_text,extraction_status,extracted_at)
            VALUES (%s,%s,%s,%s,%s,'skipped',%s,%s,'succeeded',now()) RETURNING document_version_id""",
            (doc, number, previous, mime, len(raw), digest, text),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO document_chunks(document_version_id,chunk_index,text_content,page_number,
                character_start,character_end,content_hash) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                [(version, *part) for part in parts],
            )
        conn.execute(
            "UPDATE research_documents SET lifecycle_status='indexed',updated_at=now() WHERE research_document_id=%s",
            (doc,),
        )
        audit(
            conn,
            request,
            actor,
            "document.version" if previous else "document.index",
            "document",
            doc,
            workspace=workspace,
        )
        return {"document_id": doc, "duplicate": False}


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)
    publisher: str | None = Field(
        default=None, max_length=200, pattern=r"^[^\x00-\x1f]*$"
    )
    tags: (
        list[
            Annotated[
                str, Field(min_length=1, max_length=40, pattern=r"^[^,\x00-\x1f]+$")
            ]
        ]
        | None
    ) = Field(default=None, max_length=12)
    document_type: (
        Literal[
            "filing",
            "earnings_report",
            "transcript",
            "research_note",
            "news",
            "dataset",
            "user_document",
            "other",
        ]
        | None
    ) = None


META = """SELECT d.research_document_id AS document_id,d.title,d.tags,d.publisher_name AS publisher,d.document_type,d.lifecycle_status,d.created_at,v.version_number,v.size_bytes,v.mime_type,v.created_at AS version_date,v.is_active,
        v.document_version_id,v.malware_scan_status,
        (SELECT jsonb_build_object('job_id',j.background_job_id,'status',j.status,'done',j.payload->'done',
         'total',j.payload->'total','error',j.last_error_redacted) FROM background_jobs j
         WHERE j.job_type='document.embed' AND j.workspace_id=d.workspace_id AND j.requested_by_user_id=d.owner_user_id
         AND j.payload->>'version'=v.document_version_id::text ORDER BY j.created_at DESC LIMIT 1) AS indexing
        FROM research_documents d JOIN document_versions v USING(research_document_id)
        WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.lifecycle_status='indexed' AND v.is_active"""
EXCERPTS = """SELECT d.research_document_id AS document_id,d.title,v.document_version_id,v.version_number,v.mime_type,
        c.document_chunk_id,c.chunk_index,c.text_content,c.page_number,c.character_start,c.character_end
        FROM research_documents d JOIN document_versions v USING(research_document_id)
        JOIN document_chunks c USING(document_version_id)
        WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.lifecycle_status='indexed' AND v.is_active"""


def build_documents(current_user, check_origin):
    router = APIRouter(prefix="/api/v1/documents", dependencies=[Depends(check_origin)])

    def enabled():
        return os.getenv("APP_ENV", "development").lower() in {
            "local",
            "development",
            "test",
        }

    @router.get("/capabilities")
    def capabilities(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            authorize(conn, workspace_id, user["user_id"], "documents.read")
            return {
                "upload_enabled": enabled(),
                "max_bytes": limit(),
                "search": "keyword",
                "semantic": enabled()
                and bool(os.getenv("OLLAMA_EMBED_MODEL"))
                and vector_ready(conn),
                "answers": enabled()
                and bool(
                    conn.execute(
                        "SELECT 1 FROM ai_config_versions WHERE is_active AND config_name='default'"
                    ).fetchone()
                ),
                "formats": [key for key in TYPES if key != ".pdf" or pdf_command()],
            }

    def check_upload(workspace, actor):
        with connect() as conn:
            authorize(conn, workspace, actor, "documents.create")

    @router.post("")
    async def upload(
        workspace_id: UUID,
        request: Request,
        x_document_name: str = Header(max_length=3000),
        document_id: UUID | None = None,
        expected_version: int | None = Query(None, ge=1),
        user=Depends(current_user),
    ):
        if not enabled():
            raise HTTPException(403, "Text upload disabled outside development")
        mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if mime not in TYPES.values():
            raise HTTPException(415, "Unsupported format")
        if (document_id is None) != (expected_version is None):
            raise HTTPException(422, "Choose document and version together")
        await run_in_threadpool(check_upload, workspace_id, user["user_id"])
        maximum = limit()
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > maximum:
                raise HTTPException(413, "File too large")
            raw.extend(part)
        return await run_in_threadpool(
            store,
            request,
            workspace_id,
            user["user_id"],
            x_document_name,
            bytes(raw),
            maximum,
            mime,
            document_id,
            expected_version,
        )

    @router.get("")
    def documents(
        workspace_id: UUID, offset: int = Query(0, ge=0), user=Depends(current_user)
    ):
        actor = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "documents.read")
            cur.execute(
                META
                + " ORDER BY d.created_at DESC,d.research_document_id LIMIT 25 OFFSET %s",
                (workspace_id, actor, offset),
            )
            return cur.fetchall()

    @router.post("/search")
    def search(workspace_id: UUID, body: Search, user=Depends(current_user)):
        actor = user["user_id"]
        if "\x00" in body.query:
            raise HTTPException(422, "Invalid search")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "documents.read")
            authorize(conn, workspace_id, actor, "documents.search")
            filters, args = body.restrictions()
            cur.execute(
                EXCERPTS
                + filters
                + """ AND to_tsvector('simple',c.text_content) @@ plainto_tsquery('simple',%s)
                ORDER BY ts_rank(to_tsvector('simple',c.text_content),plainto_tsquery('simple',%s)) DESC,
                d.created_at DESC,c.document_chunk_id LIMIT 25""",
                (workspace_id, actor, *args, body.query, body.query),
            )
            return cur.fetchall()

    @router.get("/{document_id}")
    def detail(workspace_id: UUID, document_id: UUID, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "documents.read")
            cur.execute(
                META + " AND d.research_document_id=%s",
                (workspace_id, actor, document_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Document unavailable")
            return row

    @router.get("/{document_id}/versions")
    def versions(workspace_id: UUID, document_id: UUID, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "documents.read")
            cur.execute(
                META.removesuffix(" AND v.is_active")
                + " AND d.research_document_id=%s ORDER BY v.version_number DESC",
                (workspace_id, actor, document_id),
            )
            rows = cur.fetchall()
            if not rows:
                raise HTTPException(404, "Document unavailable")
            return rows

    @router.patch("/{document_id}")
    def rename(
        workspace_id: UUID,
        document_id: UUID,
        body: Metadata,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        if not body.title.isprintable():
            raise HTTPException(422, "Invalid title")
        with connect() as conn:
            authorize(conn, workspace_id, actor, "documents.manage")
            if not conn.execute(
                """UPDATE research_documents SET title=%s,publisher_name=nullif(coalesce(%s,publisher_name),''),
            tags=coalesce(%s::text[],tags),document_type=coalesce(%s,document_type),updated_at=now()
            WHERE owner_user_id=%s AND workspace_id=%s AND research_document_id=%s AND lifecycle_status='indexed'
            RETURNING research_document_id""",
                (
                    body.title,
                    body.publisher,
                    list(dict.fromkeys(tag.lower() for tag in body.tags))
                    if body.tags is not None
                    else None,
                    body.document_type,
                    actor,
                    workspace_id,
                    document_id,
                ),
            ).fetchone():
                raise HTTPException(404, "Document unavailable")
            audit(
                conn,
                request,
                actor,
                "document.rename",
                "document",
                document_id,
                workspace=workspace_id,
            )
            return {"document_id": document_id, "title": body.title}

    @router.get("/{document_id}/chunks")
    def preview(
        workspace_id: UUID,
        document_id: UUID,
        version: int | None = Query(None, ge=1),
        offset: int = Query(0, ge=0),
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "documents.read")
            cur.execute(
                EXCERPTS.removesuffix(" AND v.is_active")
                + " AND CASE WHEN %s::integer IS NULL THEN v.is_active ELSE v.version_number=%s END"
                + " AND d.research_document_id=%s ORDER BY c.chunk_index LIMIT 25 OFFSET %s",
                (workspace_id, actor, version, version, document_id, offset),
            )
            rows = cur.fetchall()
            if not rows and not offset:
                raise HTTPException(404, "Document unavailable")
            return rows

    research_routes(router, current_user, EXCERPTS)
    return router
