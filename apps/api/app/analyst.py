"""Owner-only evidence collections and explicitly requested research calculations."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.demo_market import reconcile
from app.performance import load_prices
from app.platform_api import audit
from app.workspace_access import authorize


class Collection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180, pattern=r"^[^\x00-\x1f]+$")
    description: str = Field(default="", max_length=500, pattern=r"^[^\x00]*$")
    documents: list[UUID] = Field(max_length=100)


class Edit(Collection):
    updated_at: datetime


class Calculation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_message_id: UUID | None = None
    conversation_id: UUID
    reference: UUID
    symbol: Literal["DEMOA", "DEMOB"]
    start: date
    end: date


CATALOG = """SELECT t.tool_registry_id,t.tool_key AS code,t.display_name AS name FROM tool_registry t
LEFT JOIN workspace_tool_policies p ON p.tool_registry_id=t.tool_registry_id AND p.workspace_id=%s
WHERE t.enabled AND NOT t.high_impact AND t.permission_scope='market.read' AND t.tool_key IN ('price-return','close-range')
AND (p.workspace_id IS NULL OR (p.enabled AND p.permission_mode='read_only'))"""


def save(conn, w, u, body, request, cid=None):
    authorize(conn, w, u, "documents.manage")
    if len(set(body.documents)) != len(body.documents):
        raise HTTPException(422, "Duplicate document")
    permitted = conn.execute(
        """SELECT research_document_id FROM research_documents WHERE workspace_id=%s AND owner_user_id=%s
      AND lifecycle_status='indexed' AND research_document_id=ANY(%s) FOR SHARE""",
        (w, u, body.documents),
    ).fetchall()
    if len(permitted) != len(body.documents):
        raise HTTPException(404, "Document unavailable")
    if cid:
        if not conn.execute(
            """UPDATE research_collections SET collection_name=%s,description=%s,updated_at=clock_timestamp()
            WHERE research_collection_id=%s AND workspace_id=%s AND owner_user_id=%s AND updated_at=%s RETURNING 1""",
            (body.name, body.description, cid, w, u, body.updated_at),
        ).fetchone():
            raise HTTPException(409, "Collection unavailable or modified")
        conn.execute(
            "DELETE FROM research_collection_documents WHERE research_collection_id=%s AND NOT (research_document_id=ANY(%s))",
            (cid, body.documents),
        )
    else:
        created = conn.execute(
            """INSERT INTO research_collections(workspace_id,owner_user_id,collection_name,description)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING research_collection_id""",
            (w, u, body.name, body.description),
        ).fetchone()
        if not created:
            raise HTTPException(409, "Name in use")
        cid = created[0]
    conn.cursor().executemany(
        """INSERT INTO research_collection_documents(research_collection_id,research_document_id,added_by_user_id)
        VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
        [(cid, d, u) for d in body.documents],
    )
    audit(conn, request, u, "collection.save", "collection", cid, workspace=w)
    return dict(collection_id=cid)


def calculate(conn, body, code):
    sid, prices, _, _ = load_prices(conn)
    if (
        not reconcile(conn, sid)
        or body.start >= body.end
        or body.start not in prices
        or body.end not in prices
    ):
        raise HTTPException(422, "Choose two verified demo closes")
    values = [
        prices[d][body.symbol] for d in sorted(prices) if body.start <= d <= body.end
    ]
    if code == "price-return":
        method = "100 × (last close / first close − 1)"
        value = Decimal(100) * (values[-1] / values[0] - 1)
        unit = "%"
    else:
        method = "Highest close − lowest close"
        value = max(values) - min(values)
        unit = "USD"
    return dict(
        code=code,
        method=method,
        version=1,
        snapshot_id=str(sid),
        symbol=body.symbol,
        start=str(body.start),
        end=str(body.end),
        observations=len(values),
        first=str(values[0]),
        last=str(values[-1]),
        low=str(min(values)),
        high=str(max(values)),
        unit=unit,
        value=str(value),
        assumptions="Synthetic raw USD closes · UTC · No dividends or fees",
    )


def analyst_routes(router, current_user, thread):
    def session(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            u = user["user_id"]
            authorize(conn, workspace_id, u, "documents.read")
            yield conn, workspace_id, u

    @router.get("/research/collections")
    def collections(ctx=Depends(session)):
        conn, w, u = ctx
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT r.research_collection_id AS collection_id,r.collection_name AS name,r.description,r.updated_at,
          ARRAY(SELECT d.research_document_id FROM research_collection_documents cd JOIN research_documents d USING(research_document_id)
            WHERE cd.research_collection_id=r.research_collection_id AND d.owner_user_id=r.owner_user_id AND d.workspace_id=r.workspace_id
            AND d.lifecycle_status='indexed' ORDER BY d.research_document_id) AS documents
          FROM research_collections r WHERE workspace_id=%s AND owner_user_id=%s ORDER BY updated_at DESC""",
                (w, u),
            )
            .fetchall()
        )

    @router.post("/research/collections")
    def create(body: Collection, request: Request, ctx=Depends(session)):
        return save(*ctx, body, request)

    @router.patch("/research/collections/{collection_id}")
    def edit(collection_id: UUID, body: Edit, request: Request, ctx=Depends(session)):
        from psycopg.errors import UniqueViolation

        try:
            return save(*ctx, body, request, collection_id)
        except UniqueViolation:
            raise HTTPException(409, "Name in use") from None

    def available(ctx=Depends(session)):
        conn, w, u = ctx
        for permission in (
            "market.read",
            "analysis.tools.read",
            "analysis.tools.execute",
            "conversations.write",
        ):
            authorize(conn, w, u, permission)
        return conn.cursor(row_factory=dict_row).execute(CATALOG, (w,)).fetchall()

    @router.get("/analysis/tools")
    def tools(rows=Depends(available)):
        return rows

    @router.post("/analysis/tools/{tool_code}/execute")
    def execute(
        tool_code: str,
        body: Calculation,
        request: Request,
        ctx=Depends(session),
        rows=Depends(available),
    ):
        conn, w, u = ctx
        tool = next((r for r in rows if r["code"] == tool_code), None)
        if not tool:
            raise HTTPException(404, "Tool unavailable")
        c = body.conversation_id
        thread(conn, w, u, c, "conversations.write")
        payload = dict(**body.model_dump(mode="json"), code=tool_code)
        prior = conn.execute(
            """SELECT input_payload,output_summary FROM tool_invocations
           WHERE requested_by_user_id=%s AND input_payload->>'reference'=%s""",
            (u, str(body.reference)),
        ).fetchone()
        if prior:
            if prior[0] != payload:
                raise HTTPException(409, "Reference reused")
            return prior[1]
        refs = []
        if body.evidence_message_id:
            from app.conversations import sources

            authorize(conn, w, u, "conversations.read")
            authorize(conn, w, u, "documents.search")
            evidence = conn.execute(
                """SELECT structured_content FROM messages
                WHERE message_id=%s AND conversation_id=%s AND role='assistant'
                AND message_status='completed' AND NOT (structured_content ? 'calculation')""",
                (body.evidence_message_id, c),
            ).fetchone()
            if not evidence:
                raise HTTPException(404, "Evidence unavailable")
            refs = sources(conn, w, u, evidence[0].get("citations", []))
            if not refs or any(r.get("unavailable") for r in refs):
                raise HTTPException(409, "Refresh evidence before attaching")
        result = calculate(conn, body, tool_code)
        result["template"] = (
            "evidence-comparison-v1" if refs else "market-calculation-v1"
        )
        if refs:
            result["evidence_message_id"] = str(body.evidence_message_id)
        title = f"{tool['name']} · {body.symbol} · {body.start} to {body.end}"
        parent = conn.execute(
            """INSERT INTO messages(conversation_id,role,content,structured_content,completed_at)
            VALUES(%s,'user',%s,'{"mode":"calculation"}',now()) RETURNING message_id""",
            (c, title),
        ).fetchone()[0]
        mid = conn.execute(
            """INSERT INTO messages(conversation_id,role,parent_message_id,structured_content,created_at,completed_at)
            VALUES(%s,'assistant',%s,%s,clock_timestamp(),clock_timestamp()) RETURNING message_id""",
            (
                c,
                parent,
                Jsonb(dict(mode="calculation", calculation=result, citations=refs)),
            ),
        ).fetchone()[0]
        if not conn.execute(
            """INSERT INTO tool_invocations(tool_registry_id,message_id,requested_by_user_id,input_payload,output_summary,status,started_at,finished_at)
            VALUES(%s,%s,%s,%s,%s,'completed',now(),clock_timestamp()) ON CONFLICT DO NOTHING RETURNING 1""",
            (tool["tool_registry_id"], mid, u, Jsonb(payload), Jsonb(result)),
        ).fetchone():
            raise HTTPException(409, "Reference reused")
        conn.execute(
            "UPDATE conversations SET updated_at=now() WHERE conversation_id=%s", (c,)
        )
        audit(conn, request, u, "analysis.calculate", "message", mid, workspace=w)
        return result
