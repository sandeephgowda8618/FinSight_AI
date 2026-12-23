"""Screen-based alerts, private in-app inbox and bounded scheduled scans."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.sql import SQL
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.platform_api import audit
from app.workspace_access import authorize


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    minutes: Literal[0, 15, 60, 1440]


class Alert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    screen_id: UUID
    version: int = Field(ge=1)
    minutes: Literal[0, 15, 60, 1440]


def notify_matches(conn, w, u, body, rid, snapshot, workflow_id):
    # One event per rule, instrument and immutable snapshot, including manual reruns.
    conn.execute(
        """WITH fired AS (
        INSERT INTO alert_events(alert_rule_id,instrument_id,data_snapshot_id,deduplication_key,triggering_observation,trigger_condition)
        SELECT a.alert_rule_id,r.instrument_id,%s,concat_ws(':',a.alert_rule_id,r.instrument_id,%s::uuid),
        jsonb_build_object('run_id',r.screen_run_id,'symbol',i.symbol,'metrics',r.metrics,'conditions',r.matched_conditions,'observed_at',r.observed_at),
        a.rule_definition
        FROM alert_rules a CROSS JOIN screen_results r JOIN instruments i ON i.instrument_id=r.instrument_id
        WHERE a.workspace_id=%s AND a.owner_user_id=%s AND a.is_enabled AND a.alert_type=%s AND (a.rule_definition->>'workflow_id') IS NOT DISTINCT FROM %s::text
        AND a.rule_definition->>'screen_id'=%s AND a.rule_definition->>'version'=%s AND r.screen_run_id=%s
        ON CONFLICT(deduplication_key) DO NOTHING RETURNING alert_event_id,triggering_observation,trigger_condition)
        INSERT INTO notifications(user_id,workspace_id,notification_type,title,body,payload,delivery_status)
        SELECT %s,%s,'screen_match',trigger_condition->>'name',concat(triggering_observation->>'symbol',' matched version ',trigger_condition->>'version'),
        jsonb_build_object('event_id',alert_event_id,'observation',triggering_observation,'rule',trigger_condition,'snapshot_id',%s::uuid),'sent' FROM fired""",
        (
            snapshot,
            snapshot,
            w,
            u,
            "workflow" if workflow_id else "screen",
            str(workflow_id) if workflow_id else None,
            str(body.screen_id),
            str(body.version),
            rid,
            u,
            w,
            snapshot,
        ),
    )


LINKS = """ FROM workflow_schedules q JOIN workflow_versions v ON v.workflow_version_id=q.workflow_version_id
    JOIN workflow_definitions d ON d.workflow_definition_id=q.workflow_definition_id AND v.workflow_definition_id=d.workflow_definition_id
    JOIN alert_rules a ON a.alert_rule_id::text=v.execution_policy->>'screen_alert'
    AND a.workspace_id=d.workspace_id AND a.owner_user_id=d.owner_user_id AND a.alert_type IN ('screen','workflow')
    JOIN saved_screens s ON s.saved_screen_id::text=a.rule_definition->>'screen_id'
    AND s.workspace_id=a.workspace_id AND s.owner_user_id=a.owner_user_id """


def check_permissions(conn, w, u):
    for permission in (
        "alerts.manage",
        "workflows.schedule",
        "screens.read",
        "screens.run",
        "signals.run",
        "notifications.read",
    ):
        authorize(conn, w, u, permission)


def configure(conn, qid, enabled, minutes):
    scheduled = enabled and minutes > 0
    conn.execute(
        """UPDATE workflow_schedules SET schedule_expression=%s,schedule_status=%s,
        next_run_at=CASE WHEN %s THEN now()+make_interval(mins=>%s) END WHERE workflow_schedule_id=%s""",
        (str(minutes), "enabled" if scheduled else "paused", scheduled, minutes, qid),
    )


def save_version(conn, wid, aid, u, rule, number, custom):
    vid = conn.execute(
        """INSERT INTO workflow_versions(workflow_definition_id,version_number,execution_policy,is_published,created_by_user_id)
        VALUES(%s,%s,%s,true,%s) RETURNING workflow_version_id""",
        (wid, number, Jsonb({"screen_alert": str(aid)}), u),
    ).fetchone()[0]
    if custom:
        for i, (key, kind) in enumerate(
            [("watchlist", "tool"), ("screen", "condition"), ("digest", "report")],
            1,
        ):
            conn.execute(
                """INSERT INTO workflow_steps(workflow_version_id,step_key,step_order,step_type,step_config)
            VALUES(%s,%s,%s,%s,%s)""",
                (vid, key, i, kind, Jsonb(rule)),
            )
    return vid


def alert_routes(router, session):
    from app.workflows import Workflow, workflow_routes

    @router.post("/alerts", status_code=201)
    def create(body: Alert, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        check_permissions(conn, w, u)
        row = conn.execute(
            """SELECT screen_name,rule_definition FROM saved_screens WHERE saved_screen_id=%s
        AND workspace_id=%s AND owner_user_id=%s AND version_number=%s FOR SHARE""",
            (body.screen_id, w, u, body.version),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Current screen unavailable")
        rule = dict(
            screen_id=str(body.screen_id), version=body.version, name=row[0], **row[1]
        )
        custom = isinstance(body, Workflow)
        wid = uuid4()
        if custom:
            rule.update(
                watchlist_id=str(body.watchlist_id),
                workflow_id=str(wid),
                workflow_name=body.name,
            )
        alert = conn.execute(
            """INSERT INTO alert_rules(workspace_id,owner_user_id,alert_name,alert_type,rule_definition)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING alert_rule_id""",
            (w, u, row[0], "workflow" if custom else "screen", Jsonb(rule)),
        ).fetchone()
        if not alert:
            raise HTTPException(409, "Alert already exists")
        aid = alert[0]
        wid = conn.execute(
            """INSERT INTO workflow_definitions(workflow_definition_id,workspace_id,owner_user_id,workflow_name,workflow_status)
            VALUES(%s,%s,%s,%s,'enabled') ON CONFLICT DO NOTHING RETURNING workflow_definition_id""",
            (wid, w, u, body.name if custom else f"Screen alert {aid}"),
        ).fetchone()
        if not wid:
            raise HTTPException(409, "Workflow name in use")
        wid = wid[0]
        vid = save_version(conn, wid, aid, u, rule, 1, custom)
        qid = conn.execute(
            """INSERT INTO workflow_schedules(workflow_definition_id,workflow_version_id,schedule_expression,timezone_name,created_by_user_id)
            VALUES(%s,%s,'0','UTC',%s) RETURNING workflow_schedule_id""",
            (wid, vid, u),
        ).fetchone()[0]
        configure(conn, qid, True, body.minutes)
        audit(conn, request, u, "alert.create", "alert", aid, workspace=w)
        return dict(alert_id=aid, workflow_id=wid)

    workflow_routes(router, session, create)

    @router.post("/workflows/{workflow_id}/schedules")
    def update(
        workflow_id: UUID, body: Schedule, request: Request, ctx=Depends(session)
    ):
        conn, w, u = ctx
        check_permissions(conn, w, u)
        row = conn.execute(
            """SELECT q.workflow_schedule_id,a.alert_rule_id,s.version_number::text=a.rule_definition->>'version',a.rule_definition"""
            + LINKS
            + """WHERE d.workflow_definition_id=%s AND d.workspace_id=%s AND d.owner_user_id=%s FOR UPDATE OF q""",
            (workflow_id, w, u),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Schedule unavailable")
        if body.enabled and not row[2]:
            raise HTTPException(409, "Create an alert for the latest version")
        if body.enabled and "watchlist_id" in row[3]:
            from app.workflows import members

            authorize(conn, w, u, "workflows.run")
            members(conn, w, u, row[3]["watchlist_id"])
        configure(conn, row[0], body.enabled, body.minutes)
        conn.execute(
            "UPDATE alert_rules SET is_enabled=%s,updated_at=now() WHERE alert_rule_id=%s",
            (body.enabled, row[1]),
        )
        audit(conn, request, u, "alert.configure", "alert", row[1], workspace=w)
        return dict(enabled=body.enabled, minutes=body.minutes)

    @router.get("/alerts")
    def alerts(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "alerts.manage")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                SQL("""SELECT a.alert_rule_id AS alert_id,d.workflow_definition_id AS workflow_id,
        a.rule_definition AS rule,a.is_enabled AS enabled,(s.version_number::text<>a.rule_definition->>'version' OR (a.alert_type='workflow' AND NOT EXISTS(SELECT 1 FROM watchlists l WHERE l.watchlist_id::text=a.rule_definition->>'watchlist_id' AND l.workspace_id=d.workspace_id AND l.owner_user_id=d.owner_user_id))) AS stale,
        q.schedule_expression::int AS minutes,q.schedule_status,q.next_run_at,q.last_run_at""")
                + SQL(LINKS)
                + SQL(
                    "WHERE d.workspace_id=%s AND d.owner_user_id=%s ORDER BY a.created_at DESC"
                ),
                (w, u),
            )
            .fetchall()
        )

    @router.get("/notifications")
    def inbox(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "notifications.read")
        cur = conn.cursor(row_factory=dict_row)
        rows = cur.execute(
            """SELECT notification_id,title,body,created_at,read_at,payload FROM notifications WHERE workspace_id=%s
        AND user_id=%s AND delivery_status='sent' AND notification_type IN ('screen_match','paper_signal') ORDER BY (read_at IS NULL) DESC,created_at DESC,notification_id LIMIT 100""",
            (w, u),
        ).fetchall()
        return rows

    @router.post("/notifications/{notification_id}/read")
    def read(notification_id: UUID, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "notifications.read")
        row = conn.execute(
            """UPDATE notifications SET read_at=coalesce(read_at,now()) WHERE workspace_id=%s AND user_id=%s
        AND delivery_status='sent' AND notification_type IN ('screen_match','paper_signal') AND notification_id=%s RETURNING read_at,payload->>'event_id'""",
            (w, u, notification_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Notification unavailable")
        conn.execute(
            """UPDATE alert_events SET event_status='acknowledged',acknowledged_at=%s,acknowledged_by_user_id=%s
        WHERE alert_event_id=%s AND event_status='triggered'""",
            (row[0], u, row[1]),
        )
        return dict(read_at=row[0])


def process_due_screen():
    """Lock one due schedule through execution. A failed scan pauses for review."""
    from app.screens import Run, execute_screen

    with connect() as conn:
        row = conn.execute(
            """SELECT q.workflow_schedule_id,q.schedule_expression,d.workspace_id,d.owner_user_id,
        d.workflow_definition_id,v.workflow_version_id,a.rule_definition"""
            + LINKS
            + """WHERE q.schedule_status='enabled' AND q.next_run_at<=now() AND a.is_enabled
        AND d.workflow_status='enabled' AND v.is_published ORDER BY q.next_run_at LIMIT 1 FOR UPDATE OF q SKIP LOCKED"""
        ).fetchone()
        if not row:
            return False
        qid, interval, w, u, wid, vid, rule = row
        action = "screen.scheduled"
        try:
            with conn.transaction():
                if not conn.execute(
                    "SELECT 1 FROM users WHERE user_id=%s AND account_status='active' FOR SHARE",
                    (u,),
                ).fetchone():
                    raise HTTPException(403, "Inactive owner")
                authorize(conn, w, u, "market.read")
                check_permissions(conn, w, u)
                if "watchlist_id" in rule:
                    from app.workflows import run_workflow

                    _, status = run_workflow(conn, w, u, wid, vid, rule, uuid4(), qid)
                    if status == "failed":
                        action = "screen.schedule_paused"
                else:
                    body = Run(
                        screen_id=rule["screen_id"],
                        version=rule["version"],
                        reference=uuid4(),
                    )
                    result = execute_screen(body, (conn, w, u))
                    conn.execute(
                        """INSERT INTO workflow_runs(workflow_definition_id,workflow_version_id,execution_run_id,workflow_schedule_id,input_payload,output_summary)
                    SELECT %s,%s,execution_run_id,%s,%s,%s FROM screen_runs WHERE screen_run_id=%s""",
                        (
                            wid,
                            vid,
                            qid,
                            Jsonb(rule),
                            Jsonb({"run_id": str(result["run_id"])}),
                            result["run_id"],
                        ),
                    )
                conn.execute(
                    """UPDATE workflow_schedules SET last_run_at=now(),next_run_at=now()+make_interval(mins=>%s)
                WHERE workflow_schedule_id=%s AND schedule_status='enabled'""",
                    (int(interval), qid),
                )
        except HTTPException:
            action = "screen.schedule_paused"
            configure(conn, qid, False, int(interval))
        conn.execute(
            """INSERT INTO audit_events(workspace_id,actor_user_id,action_key,resource_type,resource_id,outcome)
        VALUES(%s,%s,%s,'schedule',%s,%s)""",
            (
                w,
                u,
                action,
                qid,
                "success" if action == "screen.scheduled" else "failure",
            ),
        )
        return True
