"""Private versioned paper strategies and restricted observation schedules."""

from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.alerts import Schedule, configure
from app.backtests import Settings, simulate, validate_windows
from app.database import connect
from app.performance import load_prices
from app.platform_api import audit
from app.workspace_access import authorize


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    run_id: UUID
    name: str = Field(min_length=1, max_length=100)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    parent: UUID


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: UUID


def settings(inputs):
    return {
        k: v for k, v in inputs.items() if k not in ("reference", "strategy_version_id")
    }


def definition(conn, w, u, version):
    for perm in ("strategies.read", "strategies.run", "market.read", "backtests.read"):
        authorize(conn, w, u, perm)
    row = conn.execute(
        """SELECT strategy_definition FROM strategies JOIN strategy_versions USING(strategy_id)
        WHERE workspace_id=%s AND owner_user_id=%s AND strategy_version_id=%s
        AND strategy_status='validated' AND validation_status='valid' AND strategy_definition->>'engine'='paper-v2'""",
        (w, u, version),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Version unavailable")
    return row[0]


def evaluate(conn, w, u, version, current=False):
    saved = definition(conn, w, u, version)
    snapshot, prices, times, ids = load_prices(
        conn, None if current else UUID(saved["snapshot_id"])
    )
    body = Settings(reference=uuid4(), **saved["settings"])
    if current and body.end != max(prices):
        raise HTTPException(422, "Use a strategy ending at the latest demo close")
    point = simulate(prices, body)["points"][-1]
    return (
        saved,
        snapshot,
        ids[body.symbol],
        dict(**point, symbol=body.symbol, observed_at=times[body.end].isoformat()),
    )


def publish(ctx, body, request, strategy=None):
    conn, w, u = ctx
    for perm in ("strategies.write", "strategies.read", "backtests.read"):
        authorize(conn, w, u, perm)
    row = conn.execute(
        """SELECT input_parameters,data_snapshot_id FROM backtest_runs b JOIN execution_runs USING(execution_run_id)
        WHERE b.workspace_id=%s AND owner_user_id=%s AND backtest_run_id=%s AND b.status='completed'
        AND execution_assumptions->>'engine'='demo-sma-v2'""",
        (w, u, body.run_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Run a new simulation first")
    raw = settings(row[0])
    spec = Settings(reference=uuid4(), **raw)
    _, prices, _, ids = load_prices(conn, row[1])
    simulate(prices, spec)
    if spec.validation:
        validate_windows(prices, spec)
    if strategy is None:
        created = conn.execute(
            """INSERT INTO strategies(workspace_id,owner_user_id,strategy_name,strategy_status)
            VALUES(%s,%s,%s,'validated') ON CONFLICT DO NOTHING RETURNING strategy_id""",
            (w, u, body.name),
        ).fetchone()
        if not created:
            raise HTTPException(409, "Name in use")
        strategy = created[0]
        parent, number = None, 1
    else:
        if not conn.execute(
            """SELECT 1 FROM strategies WHERE workspace_id=%s AND owner_user_id=%s AND strategy_id=%s FOR UPDATE""",
            (w, u, strategy),
        ).fetchone():
            raise HTTPException(404, "Strategy unavailable")
        prev = conn.execute(
            """SELECT strategy_version_id,version_number FROM strategy_versions WHERE strategy_id=%s
            AND strategy_definition->>'engine'='paper-v2' ORDER BY version_number DESC LIMIT 1""",
            (strategy,),
        ).fetchone()
        if not prev or prev[0] != body.parent:
            raise HTTPException(409, "Refresh before publishing")
        parent, number = prev[0], prev[1] + 1
    saved = dict(
        engine="paper-v2",
        snapshot_id=str(row[1]),
        source_run=str(body.run_id),
        settings=raw,
        symbol=spec.symbol,
        window=spec.window,
        strategy_id=str(strategy),
    )
    version = conn.execute(
        """INSERT INTO strategy_versions(strategy_id,parent_version_id,version_number,strategy_definition,entry_rules,exit_rules,position_sizing_rules,validation_status,created_by_user_id)
        VALUES(%s,%s,%s,%s,'{"close":"above SMA"}',%s,%s,'valid',%s) RETURNING strategy_version_id""",
        (
            strategy,
            parent,
            number,
            Jsonb(saved),
            Jsonb(
                dict(
                    close="at or below SMA",
                    stop_pct=spec.stop_pct,
                    max_days=spec.max_days,
                )
            ),
            Jsonb(dict(allocation_pct=spec.allocation_pct)),
            u,
        ),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO strategy_universe_instruments VALUES(%s,%s)",
        (version, ids[spec.symbol]),
    )
    audit(
        conn, request, u, "strategy.publish", "strategy_version", version, workspace=w
    )
    return dict(strategy_id=strategy, version_id=version, number=number)


def monitor_access(conn, w, u):
    for perm in (
        "alerts.manage",
        "workflows.schedule",
        "signals.run",
        "notifications.read",
        "signals.read",
    ):
        authorize(conn, w, u, perm)


def strategy_routes(router, session):
    @router.get("/strategies")
    def listing(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "strategies.read")
        authorize(conn, w, u, "signals.read")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT * FROM (SELECT row_number() OVER (ORDER BY v.created_at DESC) AS recency,s.strategy_id,s.strategy_name AS name,v.strategy_version_id AS version_id,
            v.version_number AS number,v.strategy_definition AS definition,v.parent_version_id,
            q.schedule_status,q.next_run_at,q.last_run_at,q.schedule_expression AS minutes,
            (SELECT output_summary FROM workflow_runs r WHERE r.workflow_schedule_id=q.workflow_schedule_id ORDER BY r.created_at DESC LIMIT 1) AS latest_scan
            FROM strategies s JOIN strategy_versions v USING(strategy_id)
            LEFT JOIN workflow_versions a ON a.execution_policy->>'strategy_version_id'=v.strategy_version_id::text
            LEFT JOIN workflow_schedules q USING(workflow_version_id)
            WHERE s.workspace_id=%s AND s.owner_user_id=%s AND v.strategy_definition->>'engine'='paper-v2'
            ) recent WHERE recency<=100 OR schedule_status='enabled' ORDER BY recency""",
                (w, u),
            )
            .fetchall()
        )

    @router.post("/strategies")
    def create(body: Publish, request: Request, ctx=Depends(session)):
        return publish(ctx, body, request)

    @router.post("/strategies/{strategy_id}/versions")
    def revise(
        strategy_id: UUID, body: Revision, request: Request, ctx=Depends(session)
    ):
        return publish(ctx, body, request, strategy_id)

    @router.post("/strategies/{strategy_id}/readiness-checks")
    def ready(strategy_id: UUID, body: Check, ctx=Depends(session)):
        saved, snapshot, _, point = evaluate(*ctx, body.version_id)
        if saved["strategy_id"] != str(strategy_id):
            raise HTTPException(404, "Version unavailable")
        return dict(snapshot_id=snapshot, point=point, ready=True)

    @router.post("/strategies/{version_id}/schedule")
    def schedule(
        version_id: UUID, body: Schedule, request: Request, ctx=Depends(session)
    ):
        conn, w, u = ctx
        authorize(conn, w, u, "workflows.schedule")
        owned = conn.execute(
            """SELECT strategy_name FROM strategies s JOIN strategy_versions v USING(strategy_id)
            WHERE s.workspace_id=%s AND s.owner_user_id=%s AND strategy_version_id=%s AND strategy_definition->>'engine'='paper-v2'
            FOR UPDATE OF v""",
            (w, u, version_id),
        ).fetchone()
        if not owned:
            raise HTTPException(404, "Version unavailable")
        if body.enabled:
            monitor_access(*ctx)
            evaluate(*ctx, version_id, True)
        row = conn.execute(
            """SELECT workflow_schedule_id FROM workflow_schedules JOIN workflow_versions USING(workflow_version_id)
            WHERE execution_policy->>'strategy_version_id'=%s FOR UPDATE OF workflow_schedules""",
            (str(version_id),),
        ).fetchone()
        if not row:
            wid = conn.execute(
                """INSERT INTO workflow_definitions(workspace_id,owner_user_id,workflow_name,workflow_status)
                VALUES(%s,%s,%s,'enabled') RETURNING workflow_definition_id""",
                (w, u, f"Paper scan {uuid4()}"),
            ).fetchone()[0]
            aid = conn.execute(
                """INSERT INTO alert_rules(workspace_id,owner_user_id,alert_name,alert_type,rule_definition)
                VALUES(%s,%s,%s,'signal',%s) RETURNING alert_rule_id""",
                (w, u, owned[0], Jsonb(dict(version=str(version_id)))),
            ).fetchone()[0]
            policy = dict(strategy_version_id=str(version_id), alert_id=str(aid))
            vid = conn.execute(
                """INSERT INTO workflow_versions(workflow_definition_id,version_number,execution_policy,is_published,created_by_user_id)
                VALUES(%s,1,%s,true,%s) RETURNING workflow_version_id""",
                (wid, Jsonb(policy), u),
            ).fetchone()[0]
            row = conn.execute(
                """INSERT INTO workflow_schedules(workflow_definition_id,workflow_version_id,schedule_expression,timezone_name,created_by_user_id)
                VALUES(%s,%s,'0','UTC',%s) RETURNING workflow_schedule_id""",
                (wid, vid, u),
            ).fetchone()
        configure(conn, row[0], body.enabled, body.minutes)
        conn.execute(
            "UPDATE workflow_schedules SET last_run_at=NULL WHERE workflow_schedule_id=%s",
            (row[0],),
        )
        audit(conn, request, u, "strategy.schedule", "schedule", row[0], workspace=w)
        return dict(schedule_id=row[0])


def observe(conn, w, u, version, current=False):
    from app.screens import signal

    saved, snapshot, iid, point = evaluate(conn, w, u, version, current)
    authorize(conn, w, u, "signals.run")
    explanation = (
        f"{point['symbol']} · {point['reason']} · {saved['window']}-day average"
    )
    sid = signal(
        conn,
        w,
        u,
        iid,
        snapshot,
        saved,
        point,
        explanation,
        version=version,
        direction=point["target"],
    )
    return dict(
        signal_id=str(sid),
        snapshot_id=str(snapshot),
        instrument_id=str(iid),
        observation=point,
    )


def process_due_strategy():
    with connect() as conn:
        row = conn.execute("""SELECT q.workflow_schedule_id,q.schedule_expression,d.workspace_id,d.owner_user_id,
          d.workflow_definition_id,v.workflow_version_id,v.execution_policy,a.alert_name,q.last_run_at
          FROM workflow_schedules q JOIN workflow_versions v USING(workflow_version_id)
          JOIN workflow_definitions d ON d.workflow_definition_id=q.workflow_definition_id AND d.workflow_definition_id=v.workflow_definition_id
          JOIN alert_rules a ON a.alert_rule_id::text=v.execution_policy->>'alert_id' AND a.owner_user_id=d.owner_user_id AND a.workspace_id=d.workspace_id
          WHERE v.execution_policy ? 'strategy_version_id' AND a.alert_type='signal' AND a.is_enabled AND v.is_published
          AND d.workflow_status='enabled' AND q.schedule_status='enabled' AND q.next_run_at<=now()
          ORDER BY q.next_run_at LIMIT 1 FOR UPDATE OF q SKIP LOCKED""").fetchone()
        if not row:
            return False
        qid, minutes, w, u, wid, vid, rule, name, last = row
        version = UUID(rule["strategy_version_id"])
        previous = conn.execute(
            """SELECT output_summary FROM workflow_runs WHERE workflow_schedule_id=%s ORDER BY created_at DESC LIMIT 1""",
            (qid,),
        ).fetchone()
        failures = previous[0].get("failures", 0) if previous and last else 0
        status, delay = "completed", int(minutes)
        try:
            with conn.transaction():
                if not conn.execute(
                    "SELECT 1 FROM users WHERE user_id=%s AND account_status='active' FOR SHARE",
                    (u,),
                ).fetchone():
                    raise HTTPException(403)
                monitor_access(conn, w, u)
                result = observe(conn, w, u, version, True)
                event = conn.execute(
                    """INSERT INTO alert_events(alert_rule_id,instrument_id,data_snapshot_id,deduplication_key,triggering_observation,trigger_condition)
                    VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING alert_event_id""",
                    (
                        rule["alert_id"],
                        result["instrument_id"],
                        result["snapshot_id"],
                        "paper:" + result["signal_id"],
                        Jsonb(result["observation"]),
                        Jsonb(rule),
                    ),
                ).fetchone()
                if event:
                    point = result["observation"]
                    payload = dict(**result, event_id=str(event[0]), rule=rule)
                    conn.execute(
                        """INSERT INTO notifications(user_id,workspace_id,notification_type,title,body,payload,delivery_status)
                        VALUES(%s,%s,'paper_signal',%s,%s,%s,'sent')""",
                        (
                            u,
                            w,
                            name,
                            f"{point['symbol']} · {point['target']} · {point['reason']}",
                            Jsonb(payload),
                        ),
                    )
        except HTTPException as exc:
            status = "failed"
            failures += 1
            retry = exc.status_code == 422 and failures < 3
            result = dict(
                failures=failures,
                retry=retry,
                error="data_unavailable" if exc.status_code == 422 else "access_denied",
            )
            delay = 5 if retry else 0
        eid = conn.execute(
            """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,status,input_parameters,output_summary,started_at,finished_at)
          VALUES(%s,%s,'paper_signal',%s,%s,%s,now(),clock_timestamp()) RETURNING execution_run_id""",
            (w, u, status, Jsonb(rule), Jsonb(result)),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO workflow_runs(workflow_definition_id,workflow_version_id,execution_run_id,workflow_schedule_id,input_payload,output_summary)
          VALUES(%s,%s,%s,%s,%s,%s)""",
            (wid, vid, eid, qid, Jsonb(rule), Jsonb(result)),
        )
        conn.execute(
            """UPDATE workflow_schedules SET last_run_at=now(),next_run_at=CASE WHEN %s>0 THEN now()+make_interval(mins=>%s) END,
          schedule_status=%s WHERE workflow_schedule_id=%s""",
            (delay, delay, "enabled" if delay else "paused", qid),
        )
        conn.execute(
            """INSERT INTO audit_events(workspace_id,actor_user_id,action_key,resource_type,resource_id,outcome)
          VALUES(%s,%s,'strategy.scan','schedule',%s,%s)""",
            (w, u, qid, "success" if status == "completed" else "failure"),
        )
        return True
