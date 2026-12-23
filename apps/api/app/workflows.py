"""Fixed, observation-only workflow for private watchlists."""

from uuid import UUID

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.sql import SQL
from psycopg.types.json import Jsonb
from pydantic import ConfigDict, Field, BaseModel

from app.alerts import Alert, LINKS, check_permissions, save_version
from app.platform_api import audit
from app.workspace_access import authorize


class Workflow(Alert):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180)
    watchlist_id: UUID


class Sources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    watchlist_id: UUID
    screen_id: UUID
    version: int = Field(ge=1)


class Revision(Sources):
    expected_version_id: UUID


def validate_sources(conn, w, u, body):
    from app.screens import Screen

    scope = members(conn, w, u, body.watchlist_id)
    row = conn.execute(
        """SELECT screen_name,rule_definition FROM saved_screens
        WHERE workspace_id=%s AND owner_user_id=%s AND saved_screen_id=%s AND version_number=%s FOR SHARE""",
        (w, u, body.screen_id, body.version),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Current screen unavailable")
    return scope, Screen(name=row[0], **row[1])


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID


def members(conn, w, u, list_id):
    authorize(conn, w, u, "watchlists.read")
    row = conn.execute(
        """SELECT watchlist_name FROM watchlists WHERE workspace_id=%s AND owner_user_id=%s
        AND watchlist_id=%s FOR SHARE""",
        (w, u, list_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Watchlist unavailable")
    symbols = [
        x[0]
        for x in conn.execute(
            """SELECT symbol FROM watchlist_items JOIN instruments USING(instrument_id)
        JOIN exchanges USING(exchange_id) WHERE watchlist_id=%s AND exchange_code='FSDEMO' ORDER BY symbol""",
            (list_id,),
        )
    ]
    if not symbols:
        raise HTTPException(422, "Choose a non-empty demo watchlist")
    return dict(watchlist_id=str(list_id), watchlist_name=row[0], symbols=symbols)


def run_workflow(conn, w, u, wid, vid, rule, reference, qid=None):
    from app.screens import Run, execute_screen

    authorize(conn, w, u, "workflows.run")
    prior = conn.execute(
        """SELECT workflow_run_id,r.output_summary->>'status' FROM workflow_runs r JOIN execution_runs e USING(execution_run_id)
      WHERE r.workflow_definition_id=%s AND e.workspace_id=%s AND e.initiated_by_user_id=%s AND e.idempotency_key=%s""",
        (wid, w, u, f"workflow:{wid}:{reference}"),
    ).fetchone()
    if prior:
        return prior
    body = Run(
        screen_id=rule["screen_id"], version=rule["version"], reference=reference
    )
    try:
        with conn.transaction():
            scope = members(conn, w, u, rule["watchlist_id"])
            result = execute_screen(body, (conn, w, u), workflow_id=wid, scope=scope)
            rid = result["run_id"]
            eid, snapshot, params, status = conn.execute(
                """SELECT execution_run_id,data_snapshot_id,run_parameters,status FROM screen_runs WHERE screen_run_id=%s""",
                (rid,),
            ).fetchone()
            matches = [
                dict(symbol=symbol, metrics=metrics, flags=flags["flags"])
                for symbol, metrics, flags in conn.execute(
                    """SELECT symbol,metrics,matched_conditions
            FROM screen_results JOIN instruments USING(instrument_id) WHERE screen_run_id=%s ORDER BY result_rank""",
                    (rid,),
                )
            ]
            output = dict(
                run_id=str(rid),
                snapshot_id=str(snapshot),
                day=params["day"],
                status=status,
                matches=matches,
                excluded=params["excluded"],
                **scope,
            )
    except HTTPException as error:
        if error.status_code == 403:
            raise
        output = dict(
            status="failed",
            reason={
                409: "Screen version changed",
                404: "Watchlist or screen unavailable",
            }.get(error.status_code, "No eligible instruments or demo data"),
        )
        eid = conn.execute(
            """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,status,idempotency_key,input_parameters,output_summary,error_code,started_at,finished_at)
        VALUES(%s,%s,'screen','failed',%s,%s,%s,'workflow_input',now(),clock_timestamp()) RETURNING execution_run_id""",
            (w, u, f"workflow:{wid}:{reference}", Jsonb(rule), Jsonb(output)),
        ).fetchone()[0]
        if qid:
            conn.execute(
                "UPDATE workflow_schedules SET schedule_status='paused',next_run_at=NULL,last_run_at=now() WHERE workflow_schedule_id=%s",
                (qid,),
            )
    workflow_run_id = conn.execute(
        """INSERT INTO workflow_runs(workflow_definition_id,workflow_version_id,execution_run_id,workflow_schedule_id,input_payload,output_summary)
        VALUES(%s,%s,%s,%s,%s,%s) RETURNING workflow_run_id""",
        (wid, vid, eid, qid, Jsonb(rule), Jsonb(output)),
    ).fetchone()[0]
    return workflow_run_id, output["status"]


def workflow_routes(router, session, create):
    @router.post("/workflows/preview")
    def preview(body: Sources, ctx=Depends(session)):
        from app.screens import screen_sample

        conn, w, u = ctx
        for permission in ("workflows.run", "screens.read", "screens.run"):
            authorize(conn, w, u, permission)
        scope, screen = validate_sources(conn, w, u, body)
        snapshot, _, _, day, matches, excluded = screen_sample(conn, screen, scope)
        return dict(
            **scope,
            rule=screen.model_dump(mode="json"),
            version=body.version,
            snapshot_id=snapshot,
            day=day,
            matches=matches,
            excluded=excluded,
        )

    @router.get("/workflows/{workflow_id}/versions")
    def versions(workflow_id: UUID, ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "workflows.read")
        rows = (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT v.workflow_version_id,v.version_number,v.created_at,
            t.step_config AS rule, l.watchlist_name AS watchlist,
            (l.watchlist_id IS NOT NULL AND s.version_number::text=t.step_config->>'version' AND
             EXISTS(SELECT 1 FROM watchlist_items i WHERE i.watchlist_id=l.watchlist_id)) AS available
            FROM workflow_versions v JOIN workflow_definitions d USING(workflow_definition_id)
            JOIN workflow_steps t ON t.workflow_version_id=v.workflow_version_id AND t.step_key='screen'
            LEFT JOIN watchlists l ON l.watchlist_id::text=t.step_config->>'watchlist_id' AND l.workspace_id=d.workspace_id AND l.owner_user_id=d.owner_user_id
            LEFT JOIN saved_screens s ON s.saved_screen_id::text=t.step_config->>'screen_id' AND s.workspace_id=d.workspace_id AND s.owner_user_id=d.owner_user_id
            WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.workflow_definition_id=%s AND v.is_published
            ORDER BY v.version_number DESC""",
                (w, u, workflow_id),
            )
            .fetchall()
        )
        if not rows:
            raise HTTPException(404, "Workflow unavailable")
        return rows

    @router.post("/workflows/{workflow_id}/versions", status_code=201)
    def revise(
        workflow_id: UUID, body: Revision, request: Request, ctx=Depends(session)
    ):
        conn, w, u = ctx
        check_permissions(conn, w, u)
        for permission in ("workflows.write", "workflows.read", "workflows.run"):
            authorize(conn, w, u, permission)
        row = conn.execute(
            """SELECT q.workflow_schedule_id,v.workflow_version_id,v.version_number,
            a.alert_rule_id,a.is_enabled,d.workflow_name"""
            + LINKS
            + """WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.workflow_definition_id=%s
            AND a.alert_type='workflow' FOR UPDATE OF q""",
            (w, u, workflow_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Workflow unavailable")
        qid, previous, number, aid, enabled, name = row
        if previous != body.expected_version_id:
            raise HTTPException(409, "Workflow changed. Refresh before publishing.")
        scope, screen = validate_sources(conn, w, u, body)
        rule = dict(
            **screen.model_dump(mode="json"),
            screen_id=str(body.screen_id),
            version=body.version,
            watchlist_id=scope["watchlist_id"],
            workflow_id=str(workflow_id),
            workflow_name=name,
        )
        conn.execute(
            "UPDATE alert_rules SET is_enabled=false,updated_at=now() WHERE alert_rule_id=%s",
            (aid,),
        )
        new_alert = conn.execute(
            """INSERT INTO alert_rules(workspace_id,owner_user_id,alert_name,alert_type,rule_definition,is_enabled)
            VALUES(%s,%s,%s,'workflow',%s,%s) RETURNING alert_rule_id""",
            (w, u, screen.name, Jsonb(rule), enabled),
        ).fetchone()[0]
        vid = save_version(conn, workflow_id, new_alert, u, rule, number + 1, True)
        conn.execute(
            "UPDATE workflow_schedules SET workflow_version_id=%s WHERE workflow_schedule_id=%s",
            (vid, qid),
        )
        conn.execute(
            "UPDATE workflow_definitions SET updated_at=now() WHERE workflow_definition_id=%s",
            (workflow_id,),
        )
        audit(
            conn, request, u, "workflow.publish", "workflow_version", vid, workspace=w
        )
        return dict(workflow_version_id=vid, version_number=number + 1)

    @router.post("/workflows", status_code=201)
    def publish(body: Workflow, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        for permission in ("workflows.write", "workflows.read", "workflows.run"):
            authorize(conn, w, u, permission)
        members(conn, w, u, body.watchlist_id)
        return create(body, request, ctx)

    @router.get("/workflows")
    def workflows(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "workflows.read")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                SQL("""SELECT d.workflow_definition_id AS workflow_id,d.workflow_name AS name,
        v.workflow_version_id,v.version_number,a.rule_definition AS rule,a.is_enabled AS enabled,q.schedule_expression::int AS minutes,q.next_run_at,
        q.schedule_status,q.last_run_at,s.version_number::text<>a.rule_definition->>'version' AS stale,
        (SELECT watchlist_name FROM watchlists l WHERE l.watchlist_id::text=a.rule_definition->>'watchlist_id'
         AND l.owner_user_id=d.owner_user_id AND l.workspace_id=d.workspace_id) AS watchlist""")
                + SQL(LINKS)
                + SQL(
                    """WHERE d.workspace_id=%s AND d.owner_user_id=%s AND a.alert_type='workflow' ORDER BY d.created_at DESC"""
                ),
                (w, u),
            )
            .fetchall()
        )

    @router.post("/workflows/{workflow_id}/runs")
    def start(workflow_id: UUID, body: Start, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        check_permissions(conn, w, u)
        authorize(conn, w, u, "workflows.read")
        row = conn.execute(
            """SELECT v.workflow_version_id,a.rule_definition,a.is_enabled"""
            + LINKS
            + """WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.workflow_definition_id=%s AND a.alert_type='workflow'
         AND d.workflow_status='enabled' AND v.is_published FOR UPDATE OF q""",
            (w, u, workflow_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Workflow unavailable")
        if not row[2]:
            raise HTTPException(409, "Workflow disabled")
        rid, status = run_workflow(
            conn, w, u, workflow_id, row[0], row[1], body.reference
        )
        audit(
            conn,
            request,
            u,
            "workflow.run",
            "workflow_run",
            rid,
            outcome="failure" if status == "failed" else "success",
            workspace=w,
        )
        return {"workflow_run_id": rid, "status": status}

    @router.get("/workflows/{workflow_id}/runs")
    def history(workflow_id: UUID, ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "workflows.read")
        if not conn.execute(
            """SELECT 1 FROM workflow_definitions WHERE workflow_definition_id=%s AND workspace_id=%s AND owner_user_id=%s""",
            (workflow_id, w, u),
        ).fetchone():
            raise HTTPException(404, "Workflow unavailable")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT r.workflow_run_id,r.workflow_version_id,r.created_at,r.input_payload AS rule,r.output_summary AS result,
        r.workflow_schedule_id IS NOT NULL AS scheduled,e.execution_run_id,e.status,v.version_number,e.started_at,e.finished_at,
        round(extract(epoch FROM (e.finished_at-e.started_at))*1000,2) AS duration_ms
        FROM workflow_runs r JOIN execution_runs e USING(execution_run_id) JOIN workflow_versions v USING(workflow_version_id)
        WHERE r.workflow_definition_id=%s AND e.workspace_id=%s AND e.initiated_by_user_id=%s ORDER BY r.created_at DESC LIMIT 50""",
                (workflow_id, w, u),
            )
            .fetchall()
        )
