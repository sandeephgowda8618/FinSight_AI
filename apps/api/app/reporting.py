"""Freeze private risk analyses and render only reauthorized report content."""

import csv
from hashlib import sha256
from html import escape
from io import StringIO
import json
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.platform_api import audit
from app.workspace_access import authorize


class RiskReport(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f]+$")
    scenario_count: int = Field(gt=0)


def risk_access(conn, w, u):
    for key in ("market.read", "portfolio-analytics.read", "risk.read"):
        authorize(conn, w, u, key)


def link_snapshot(conn, r, sid):
    conn.execute(
        "INSERT INTO report_data_snapshots(report_id,data_snapshot_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
        (r, sid),
    )


def fields(report):
    yield "report", "id", report["report_id"]
    yield "report", "title", report["title"]
    yield "report", "as_of", report["as_of_at"].isoformat()
    yield "report", "source", report["conversation"]
    for i, s in enumerate(report["sections"], 1):
        label = f"Section {i}"
        yield label, "question", s["question"]
        if s.get("model"):
            yield label, "model", s["model"]
        for k, v in (s.get("calculation") or s.get("metrics") or {}).items():
            yield label, k, v
        for n, c in enumerate(s["citations"], 1):
            source = f"{label} · Source {n}"
            if c.get("unavailable"):
                yield source, "status", "[Source changed or unavailable]"
            else:
                for k, v in c.items():
                    yield source, k, v


def cell(value):
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(
        ("\t", "\r", "\n")
    ):
        return "'" + text
    return text


def render(report, fmt):
    if fmt == "json":
        return json.dumps(
            jsonable_encoder(report), sort_keys=True, ensure_ascii=False, indent=2
        ), "application/json"
    if fmt == "csv":
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(["section", "field", "value"])
        for row in fields(report):
            writer.writerow([cell(x) for x in row])
        return output.getvalue(), "text/csv"
    if fmt == "txt":
        return "\n".join(f"{s} · {k} · {v}" for s, k, v in fields(report)), "text/plain"
    parts = [
        """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <title>FinSight research report</title>
    <style>body{max-width:52rem;margin:3rem auto;padding:0 1rem;color:#193248;font:16px/1.55 system-ui}
    h1,h2{color:#105a54;break-after:avoid}h2{border-top:1px solid #ccc;padding-top:1rem}
    div{display:grid;grid-template-columns:28% 1fr;gap:1rem;padding:.4rem;break-inside:avoid}
    body,span{overflow-wrap:anywhere;white-space:pre-wrap}b{font-size:.9rem}
    @media print{body{margin:0;font-size:11pt}}</style><body><small>FINSIGHT · PRIVATE REPORT</small>""",
        "<h1>" + escape(report["title"]) + "</h1>",
    ]
    prior = None
    for section, key, value in fields(report):
        if section != prior:
            parts.append("<h2>" + escape(section) + "</h2>")
            prior = section
        parts.append(
            "<div><b>"
            + escape(key.replace("_", " "))
            + "</b><span>"
            + escape(str(value))
            + "</span></div>"
        )
    return "".join(parts) + "</body></html>", "text/html"


def download(conn, w, u, request, report, fmt):
    if report["report_type"] == "risk_analysis":
        authorize(conn, w, u, "portfolio-analytics.export")
    content, mime = render(report, fmt)
    data = content.encode()
    rid = report["report_id"]
    export = conn.execute(
        """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,status,
        input_parameters,output_summary,started_at,finished_at) VALUES(%s,%s,'report_export','completed',%s,%s,now(),clock_timestamp())
        RETURNING execution_run_id""",
        (
            w,
            u,
            Jsonb(dict(report_id=str(rid), format=fmt)),
            Jsonb(dict(sha256=sha256(data).hexdigest(), bytes=len(data))),
        ),
    ).fetchone()[0]
    audit(conn, request, u, "report.export", "report", rid, workspace=w)
    return Response(
        data,
        media_type=mime,
        headers={
            "Cache-Control": "no-store",
            "X-Export-Id": str(export),
            "Content-Disposition": f"attachment; filename=research-report.{fmt}",
        },
    )


def extra_routes(router, current_user, load):
    @router.post("/risk-runs/{run_id}/reports", status_code=201)
    def save_risk(
        workspace_id: UUID,
        run_id: UUID,
        body: RiskReport,
        request: Request,
        user=Depends(current_user),
    ):
        w, u = workspace_id, user["user_id"]
        with connect() as conn:
            risk_access(conn, w, u)
            for key in ("documents.read", "reports.write", "reports.read"):
                authorize(conn, w, u, key)
            row = conn.execute(
                """SELECT r.data_snapshot_id,e.output_summary FROM risk_runs r JOIN execution_runs e USING(execution_run_id)
                WHERE r.workspace_id=%s AND r.owner_user_id=%s AND r.risk_run_id=%s AND r.status='completed'""",
                (w, u, run_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Run unavailable")
            sid, base = row
            tests = conn.execute(
                """SELECT result_detail FROM risk_stress_results JOIN stress_scenarios USING(stress_scenario_id)
                WHERE risk_run_id=%s ORDER BY created_at,stress_scenario_id""",
                (run_id,),
            ).fetchall()
            if len(tests) != body.scenario_count:
                raise HTTPException(409, "Reload the saved scenarios")
            sections = []

            def add(question, metrics):
                sections.append(dict(question=question, metrics=metrics, citations=[]))

            add(
                "Synthetic USD closing valuation",
                {k: v for k, v in base.items() if k not in ("series", "positions")},
            )
            for p in base["positions"]:
                add("Holding · " + p["symbol"], p)
            for i, (test,) in enumerate(tests, 1):
                add(
                    f"Scenario {i} · percentage shocks and USD impact",
                    {
                        **test["inputs"],
                        **{
                            k: v
                            for k, v in test.items()
                            if k not in ("positions", "inputs")
                        },
                    },
                )
                for p in test["positions"]:
                    add(f"Scenario {i} · " + p["symbol"], p)
            payload = dict(
                conversation=f"Portfolio risk run {run_id}", sections=sections
            )
            rid = conn.execute(
                """INSERT INTO reports(workspace_id,owner_user_id,report_type,title,report_content,report_status,as_of_at)
                VALUES(%s,%s,'risk_analysis',%s,%s,'ready',now()) RETURNING report_id""",
                (w, u, body.title, Jsonb(payload)),
            ).fetchone()[0]
            link_snapshot(conn, rid, sid)
            audit(conn, request, u, "report.create", "report", rid, workspace=w)
            return dict(report_id=rid, title=body.title)

    @router.get("/reports/{report_id}/exports/{export_id}")
    def receipt(
        workspace_id: UUID, report_id: UUID, export_id: UUID, user=Depends(current_user)
    ):
        w, u = workspace_id, user["user_id"]
        with connect() as conn:
            load(conn, w, u, report_id)
            row = conn.execute(
                """SELECT status,input_parameters->>'format',output_summary,finished_at FROM execution_runs
            WHERE workspace_id=%s AND initiated_by_user_id=%s AND execution_run_id=%s AND execution_type='report_export'
            AND input_parameters->>'report_id'=%s""",
                (w, u, export_id, str(report_id)),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Receipt unavailable")
            return dict(status=row[0], format=row[1], finished_at=row[3], **row[2])

    @router.patch("/reports/{report_id}/archive")
    def archive(
        workspace_id: UUID,
        report_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        w, u = workspace_id, user["user_id"]
        with connect() as conn:
            authorize(conn, w, u, "reports.write")
            load(conn, w, u, report_id)
            if not conn.execute(
                """UPDATE reports SET report_status='archived',updated_at=now()
              WHERE report_id=%s AND workspace_id=%s AND owner_user_id=%s AND report_status='ready' RETURNING 1""",
                (report_id, w, u),
            ).fetchone():
                raise HTTPException(409, "Already archived")
            audit(conn, request, u, "report.archive", "report", report_id, workspace=w)
            return Response(status_code=204)
