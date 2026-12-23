"""Private research threads, verified excerpt streams and reproducible source reports."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

from app.database import connect
from app import reporting
from app.documents import EXCERPTS
from app.platform_api import audit
from app.research import Question, chat_model, retrieve, select_quote
from app.workspace_access import authorize


class Title(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f]+$")


class Prompt(Question):
    mode: Literal["excerpts", "model"] = "excerpts"


class Report(Title):
    conversation_id: UUID


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: UUID
    comment: str | None = Field(default=None, max_length=1000, pattern=r"^[^\x00]*$")
    rating: Literal["helpful", "unhelpful", "report_issue"]


def access(conn, w, u, permission):
    authorize(conn, w, u, permission)
    authorize(conn, w, u, "documents.read")


def thread(conn, w, u, c, permission="conversations.read"):
    access(conn, w, u, permission)
    row = conn.execute(
        """SELECT title FROM conversations WHERE workspace_id=%s AND owner_user_id=%s
       AND conversation_id=%s AND conversation_status='active' FOR UPDATE""",
        (w, u, c),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Conversation unavailable")
    return row[0]


def sources(conn, w, u, refs):
    if not refs:
        return []
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            EXCERPTS + " AND c.document_chunk_id=ANY(%s)",
            (w, u, [UUID(r["chunk"]) for r in refs]),
        )
        valid = {str(r["document_chunk_id"]): r for r in cur}
    result = []
    for ref in refs:
        row = valid.get(ref["chunk"])
        if (
            not row
            or ref["quote"] not in row["text_content"]
            or str(row["document_id"]) != ref["document"]
            or str(row["document_version_id"]) != ref["version_id"]
            or row["page_number"] != ref["page"]
        ):
            result.append({"unavailable": True})
            continue
        result.append(ref)
    return result


def messages(conn, w, u, c):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT m.message_id,m.role,m.content,m.message_status AS status,m.structured_content,
            m.created_at,m.generation_number,m.parent_message_id,f.rating,f.comment
            FROM messages m LEFT JOIN message_feedback f ON f.message_id=m.message_id AND f.user_id=%s
            WHERE m.conversation_id=%s ORDER BY m.created_at,m.message_id""",
            (u, c),
        )
        rows = cur.fetchall()
    for row in rows:
        detail = row.pop("structured_content")
        row["mode"] = detail.get("mode")
        row["collection_id"] = detail.get("collection_id")
        row["tag"] = detail.get("tag")
        if detail.get("calculation"):
            authorize(conn, w, u, "market.read")
            authorize(conn, w, u, "analysis.tools.read")
            row["calculation"] = detail["calculation"]
        row["semantic"] = detail.get("semantic", False)
        row["hybrid"] = detail.get("hybrid", False)
        row["model"] = detail.get("model")
        row["citations"] = sources(conn, w, u, detail.get("citations", []))
    return rows


def line(kind, **values):
    return json.dumps({"event": kind, **values}, default=str) + "\n"


def finish(mid, status):
    with connect() as conn:
        conn.execute(
            """UPDATE messages SET message_status=%s,completed_at=now()
            WHERE message_id=%s AND message_status='streaming'""",
            (status, mid),
        )


def still_running(conn, w, u, c, mid):
    thread(conn, w, u, c, "conversations.write")
    authorize(conn, w, u, "documents.search")
    return bool(
        conn.execute(
            "SELECT 1 FROM messages WHERE message_id=%s AND message_status='streaming'",
            (mid,),
        ).fetchone()
    )


def generate(w, u, c, mid, body, context):
    try:
        yield line("started", message_id=mid)
        filters, args = body.restrictions()
        rows = retrieve(w, u, body, EXCERPTS, True)
        model = chat_model(w, u) if body.mode == "model" and rows else None
        refs = []
        for row in rows[:4]:
            with connect() as conn:
                if not still_running(conn, w, u, c, mid):
                    yield_cancel = True
                else:
                    yield_cancel = False
                    if not conn.execute(
                        EXCERPTS + filters + " AND c.document_chunk_id=%s",
                        (w, u, *args, row["document_chunk_id"]),
                    ).fetchone():
                        continue
            if yield_cancel:
                yield line("cancelled")
                return
            quote = row["text_content"]
            if model:
                request = body.model_copy(
                    update={"query": (context + "\n" + body.query)[-500:]}
                )
                quote = select_quote(w, u, request, EXCERPTS, [row], model)["answer"]
                if not quote:
                    continue
            start = row["character_start"] + row["text_content"].index(quote)
            ref = dict(
                quote_start=start,
                quote_end=start + len(quote),
                chunk=str(row["document_chunk_id"]),
                document=str(row["document_id"]),
                version_id=str(row["document_version_id"]),
                version=row["version_number"],
                title=row["title"],
                page=row["page_number"],
                mime=row["mime_type"],
                quote=quote,
            )
            with connect() as conn:
                active = still_running(conn, w, u, c, mid)
                visible = active and not sources(conn, w, u, [ref])[0].get(
                    "unavailable"
                )
            if not active:
                yield line("cancelled")
                return
            if visible:
                refs.append(ref)
                yield line("citation", citation=ref)
        with connect() as conn:
            active = still_running(conn, w, u, c, mid)
            if active:
                refs = [
                    r for r in sources(conn, w, u, refs) if not r.get("unavailable")
                ]
                detail = {
                    "citations": refs,
                    "model": model[1] if model else None,
                    "mode": body.mode,
                    "semantic": body.semantic,
                    "hybrid": body.hybrid,
                }
                conn.execute(
                    """UPDATE messages SET message_status='completed',completed_at=now(),
                    ai_model_id=%s,ai_config_version_id=%s,structured_content=%s WHERE message_id=%s""",
                    (
                        model[2] if model else None,
                        model[3] if model else None,
                        Jsonb(detail),
                        mid,
                    ),
                )
                run = conn.execute(
                    """INSERT INTO retrieval_runs(conversation_id,message_id,workspace_id,requested_by_user_id,
                    status,candidates_count,returned_count) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING retrieval_run_id""",
                    (
                        c,
                        mid,
                        w,
                        u,
                        "completed" if refs else "empty",
                        len(rows),
                        len(refs),
                    ),
                ).fetchone()[0]
                for rank, ref in enumerate(refs, 1):
                    conn.execute(
                        """INSERT INTO retrieval_run_chunks(retrieval_run_id,document_chunk_id,rank_position,
                        included_in_context,source_page) VALUES (%s,%s,%s,%s,%s)""",
                        (run, ref["chunk"], rank, bool(model), ref["page"]),
                    )
        yield line("completed" if active else "cancelled")
    except Exception:
        finish(mid, "failed")
        yield line("failed")
    finally:
        finish(mid, "cancelled")


def start(request, w, u, c, body, previous=None):
    with connect() as conn:
        thread(conn, w, u, c, "conversations.write")
        authorize(conn, w, u, "documents.search")
        conn.execute(
            """UPDATE messages SET message_status='failed',completed_at=now()
            WHERE conversation_id=%s AND message_status='streaming' AND created_at<now()-interval '6 minutes'""",
            (c,),
        )
        if conn.execute(
            "SELECT 1 FROM messages WHERE conversation_id=%s AND message_status='streaming'",
            (c,),
        ).fetchone():
            raise HTTPException(409, "Generation in progress")
        if previous:
            prior = conn.execute(
                """SELECT q.message_id,q.content,q.structured_content FROM messages a JOIN messages q ON q.message_id=a.parent_message_id
                WHERE a.conversation_id=%s AND a.message_id=%s AND a.role='assistant' AND q.conversation_id=%s""",
                (c, previous, c),
            ).fetchone()
            if not prior:
                raise HTTPException(404, "Answer unavailable")
            parent = prior[0]
            if prior[2].get("mode") == "calculation":
                raise HTTPException(409, "Run the calculation explicitly")
            body = Prompt(query=prior[1], **prior[2])
        else:
            parent = conn.execute(
                """INSERT INTO messages(conversation_id,role,content,structured_content,completed_at)
                VALUES (%s,'user',%s,%s,now()) RETURNING message_id""",
                (c, body.query, Jsonb(body.model_dump(mode="json", exclude={"query"}))),
            ).fetchone()[0]
        if (
            body.collection_id
            and not conn.execute(
                "SELECT 1 FROM research_collections WHERE workspace_id=%s AND owner_user_id=%s AND research_collection_id=%s",
                (w, u, body.collection_id),
            ).fetchone()
        ):
            raise HTTPException(404, "Collection unavailable")
        context = conn.execute(
            """SELECT content FROM messages WHERE conversation_id=%s AND role='user'
            AND structured_content->>'mode' IS DISTINCT FROM 'calculation'
            AND (structured_content->>'collection_id') IS NOT DISTINCT FROM %s::text
            AND created_at<(SELECT created_at FROM messages WHERE message_id=%s) ORDER BY created_at DESC LIMIT 1""",
            (c, str(body.collection_id) if body.collection_id else None, parent),
        ).fetchone()
        mid = conn.execute(
            """INSERT INTO messages(conversation_id,role,parent_message_id,message_status,generation_number,created_at)
            SELECT %s,'assistant',%s,'streaming',coalesce(max(generation_number),0)+1,clock_timestamp()
            FROM messages WHERE parent_message_id=%s RETURNING message_id""",
            (c, parent, parent),
        ).fetchone()[0]
        conn.execute(
            "UPDATE conversations SET updated_at=now() WHERE conversation_id=%s", (c,)
        )
        audit(conn, request, u, "conversation.submit", "conversation", c, workspace=w)
    return StreamingResponse(
        generate(w, u, c, mid, body, context[0] if context else ""),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        background=BackgroundTask(finish, mid, "cancelled"),
    )


def build_conversations(current_user, check_origin):
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    @router.post("/conversations", status_code=201)
    def create(
        workspace_id: UUID, body: Title, request: Request, user=Depends(current_user)
    ):
        u = user["user_id"]
        with connect() as conn:
            access(conn, workspace_id, u, "conversations.create")
            c = conn.execute(
                "INSERT INTO conversations(workspace_id,owner_user_id,title) VALUES (%s,%s,%s) RETURNING conversation_id",
                (workspace_id, u, body.title),
            ).fetchone()[0]
            audit(
                conn,
                request,
                u,
                "conversation.create",
                "conversation",
                c,
                workspace=workspace_id,
            )
            return {"conversation_id": c, "title": body.title}

    @router.get("/conversations")
    def list_threads(workspace_id: UUID, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            access(conn, workspace_id, u, "conversations.read")
            cur.execute(
                """SELECT conversation_id,title,updated_at FROM conversations WHERE workspace_id=%s AND owner_user_id=%s
                AND conversation_status='active' ORDER BY updated_at DESC""",
                (workspace_id, u),
            )
            return cur.fetchall()

    @router.get("/conversations/{conversation_id}")
    def detail(workspace_id: UUID, conversation_id: UUID, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn:
            title = thread(conn, workspace_id, u, conversation_id)
            return {
                "title": title,
                "messages": messages(conn, workspace_id, u, conversation_id),
            }

    @router.patch("/conversations/{conversation_id}")
    def rename(
        workspace_id: UUID,
        conversation_id: UUID,
        body: Title,
        request: Request,
        user=Depends(current_user),
    ):
        u = user["user_id"]
        with connect() as conn:
            thread(conn, workspace_id, u, conversation_id, "conversations.write")
            conn.execute(
                "UPDATE conversations SET title=%s,updated_at=now() WHERE conversation_id=%s",
                (body.title, conversation_id),
            )
            audit(
                conn,
                request,
                u,
                "conversation.rename",
                "conversation",
                conversation_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    def stop(conn, c):
        conn.execute(
            """UPDATE messages SET message_status='cancelled',completed_at=now()
            WHERE conversation_id=%s AND message_status='streaming'""",
            (c,),
        )

    @router.delete("/conversations/{conversation_id}")
    def archive(
        workspace_id: UUID,
        conversation_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        u = user["user_id"]
        with connect() as conn:
            thread(conn, workspace_id, u, conversation_id, "conversations.delete")
            stop(conn, conversation_id)
            conn.execute(
                "UPDATE conversations SET conversation_status='archived',updated_at=now() WHERE conversation_id=%s",
                (conversation_id,),
            )
            audit(
                conn,
                request,
                u,
                "conversation.archive",
                "conversation",
                conversation_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    @router.post("/conversations/{conversation_id}/messages")
    def send(
        workspace_id: UUID,
        conversation_id: UUID,
        body: Prompt,
        request: Request,
        user=Depends(current_user),
    ):
        return start(request, workspace_id, user["user_id"], conversation_id, body)

    @router.post("/conversations/{conversation_id}/messages/{message_id}/regenerate")
    def regenerate(
        workspace_id: UUID,
        conversation_id: UUID,
        message_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        return start(
            request, workspace_id, user["user_id"], conversation_id, None, message_id
        )

    @router.post("/conversations/{conversation_id}/generation/stop")
    def cancel(
        workspace_id: UUID,
        conversation_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        u = user["user_id"]
        with connect() as conn:
            thread(conn, workspace_id, u, conversation_id, "conversations.write")
            stop(conn, conversation_id)
            audit(
                conn,
                request,
                u,
                "conversation.stop",
                "conversation",
                conversation_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    @router.post("/analysis/feedback")
    def feedback(workspace_id: UUID, body: Feedback, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn:
            access(conn, workspace_id, u, "analysis.feedback")
            if not conn.execute(
                """INSERT INTO message_feedback(message_id,user_id,rating,comment)
                SELECT m.message_id,%s,%s,%s FROM messages m JOIN conversations c USING(conversation_id)
                WHERE c.workspace_id=%s AND c.owner_user_id=%s AND c.conversation_status='active'
                AND m.message_id=%s AND m.role='assistant' AND m.message_status='completed'
                ON CONFLICT (message_id,user_id) DO UPDATE SET rating=excluded.rating,comment=excluded.comment RETURNING message_id""",
                (u, body.rating, body.comment, workspace_id, u, body.message_id),
            ).fetchone():
                raise HTTPException(404, "Answer unavailable")
            return Response(status_code=204)

    from app.analyst import analyst_routes

    analyst_routes(router, current_user, thread)
    report_routes(router, current_user)
    return router


def report_routes(router, current_user):
    @router.post("/reports", status_code=201)
    def create_report(
        workspace_id: UUID, body: Report, request: Request, user=Depends(current_user)
    ):
        u = user["user_id"]
        with connect() as conn:
            access(conn, workspace_id, u, "reports.write")
            title = thread(conn, workspace_id, u, body.conversation_id)
            rows = messages(conn, workspace_id, u, body.conversation_id)
            latest = {}
            for row in rows:
                if row["role"] == "user":
                    latest[row["message_id"]] = {
                        "question": row["content"],
                        "citations": [],
                    }
                elif row["status"] == "completed":
                    latest[row["parent_message_id"]].update(
                        citations=[
                            r for r in row["citations"] if not r.get("unavailable")
                        ],
                        model=row["model"],
                        calculation=row.get("calculation"),
                    )
            sections = [
                s for s in latest.values() if s["citations"] or s.get("calculation")
            ]
            if not sections:
                raise HTTPException(422, "No current evidence")
            payload = {"conversation": title, "sections": sections}
            report = conn.execute(
                """INSERT INTO reports(workspace_id,owner_user_id,report_type,title,report_content,report_status,as_of_at)
                VALUES (%s,%s,'company_research',%s,%s,'ready',now()) RETURNING report_id""",
                (workspace_id, u, body.title, Jsonb(payload)),
            ).fetchone()[0]
            for section in sections:
                if section.get("calculation"):
                    reporting.link_snapshot(
                        conn, report, section["calculation"]["snapshot_id"]
                    )
                for ref in section["citations"]:
                    conn.execute(
                        """INSERT INTO report_citations(report_id,document_version_id,document_chunk_id,
                        citation_label,page_number,quoted_text,accessed_at) VALUES (%s,%s,%s,%s,%s,%s,now())""",
                        (
                            report,
                            ref["version_id"],
                            ref["chunk"],
                            ref["title"],
                            ref["page"],
                            ref["quote"],
                        ),
                    )
            audit(
                conn,
                request,
                u,
                "report.create",
                "report",
                report,
                workspace=workspace_id,
            )
            return {"report_id": report, "title": body.title}

    @router.get("/reports")
    def list_reports(workspace_id: UUID, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            access(conn, workspace_id, u, "reports.read")
            cur.execute(
                """SELECT report_id,title,as_of_at,report_type FROM reports WHERE workspace_id=%s
                AND owner_user_id=%s AND report_status='ready' AND report_type IN ('company_research','risk_analysis')
                ORDER BY created_at DESC""",
                (workspace_id, u),
            )
            return cur.fetchall()

    def load(conn, w, u, r):
        access(conn, w, u, "reports.read")
        row = conn.execute(
            """SELECT title,as_of_at,report_content,report_type FROM reports WHERE workspace_id=%s AND owner_user_id=%s
            AND report_id=%s AND report_status='ready' AND report_type IN ('company_research','risk_analysis')""",
            (w, u, r),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Report unavailable")
        data = row[2]
        if row[3] == "risk_analysis":
            reporting.risk_access(conn, w, u)
        for section in data["sections"]:
            if section.get("calculation"):
                authorize(conn, w, u, "market.read")
                authorize(conn, w, u, "analysis.tools.read")
            section["citations"] = sources(conn, w, u, section["citations"])
        return {
            "report_type": row[3],
            "report_id": r,
            "title": row[0],
            "as_of_at": row[1],
            **data,
        }

    @router.get("/reports/{report_id}")
    def detail_report(workspace_id: UUID, report_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            return load(conn, workspace_id, user["user_id"], report_id)

    @router.post("/reports/{report_id}/exports")
    def download(
        workspace_id: UUID,
        report_id: UUID,
        request: Request,
        format: Literal["txt", "html", "csv", "json"] = "txt",
        user=Depends(current_user),
    ):
        u = user["user_id"]
        with connect() as conn:
            authorize(conn, workspace_id, u, "reports.export")
            report = load(conn, workspace_id, u, report_id)
            return reporting.download(conn, workspace_id, u, request, report, format)

    reporting.extra_routes(router, current_user, load)
