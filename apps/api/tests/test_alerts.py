from uuid import uuid4

from app.alerts import process_due_screen
from app.database import connect
from app.demo_market import ingest


def test_private_schedule_manual_dedup_and_revocation(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (peer, _), (user, actor) = accounts
    w = user.post(
        "/api/v1/workspaces", json={"name": "Alerts", "slug": uuid4().hex}
    ).json()["workspace_id"]
    assert user.post(
        "/api/v1/workspaces/" + w + "/members",
        json={
            "email": peer.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success

    def url(path):
        return "/api/v1/" + path + "?workspace_id=" + w

    rule = dict(
        name="Close",
        logic="all",
        conditions=[dict(metric="close", op="gte", value=100)],
    )
    saved = user.post(url("screens"), json=rule).json()
    config = {**saved, "minutes": 15}
    assert peer.post(url("alerts"), json=config).status_code == 404
    assert user.post(url("alerts"), json={**config, "minutes": 1}).status_code == 422
    wf = user.post(url("alerts"), json=config).json()["workflow_id"]
    assert user.post(url("alerts"), json=config).status_code == 409
    change = url("workflows/" + wf + "/schedules")
    settings = dict(enabled=True, minutes=60)
    assert peer.post(change, json=settings).status_code == 404
    assert user.post(change, json=settings).is_success

    def due():
        with connect() as conn:
            conn.execute(
                "UPDATE workflow_schedules SET next_run_at=now()-interval '1 minute' WHERE workflow_definition_id=%s",
                (wf,),
            )

    assert not process_due_screen()
    due()
    with connect() as competitor:
        competitor.execute(
            "SELECT 1 FROM workflow_schedules WHERE workflow_definition_id=%s FOR UPDATE",
            (wf,),
        )
        assert not process_due_screen()
    assert process_due_screen()
    assert not process_due_screen()
    alerts = user.get(url("alerts")).json()
    assert alerts[0]["last_run_at"] and alerts[0]["minutes"] == 60
    assert peer.get(url("alerts")).json() == []
    assert user.post(
        url("screen-runs"), json={**saved, "reference": str(uuid4())}
    ).is_success
    inbox = url("notifications")
    rows = user.get(inbox).json()
    assert len(rows) == 1 and "DEMOA" in rows[0]["body"]
    assert len(user.get(url("screen-runs")).json()) == 2
    read = url("notifications/" + rows[0]["notification_id"] + "/read")
    assert peer.get(inbox).json() == [] and peer.post(read).status_code == 404
    first = user.post(read).json()["read_at"]
    assert user.post(read).json()["read_at"] == first
    assert user.post(change, json={**settings, "enabled": False}).is_success
    due()
    assert not process_due_screen()
    assert user.post(change, json=settings).is_success
    assert user.patch(
        url("screens/" + saved["screen_id"]),
        json={**rule, "version": 1, "name": "Changed"},
    ).is_success
    due()
    assert process_due_screen()
    assert user.get(url("alerts")).json()[0]["stale"]
    assert user.post(change, json=settings).status_code == 409
    assert len(user.get(url("screen-runs")).json()) == 2
    wf = user.post(url("alerts"), json={**config, "version": 2}).json()["workflow_id"]
    due()
    with connect() as conn:
        conn.execute(
            "UPDATE users SET account_status='disabled' WHERE user_id=%s", (actor,)
        )
    assert process_due_screen()
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT schedule_status FROM workflow_schedules WHERE workflow_definition_id=%s",
                (wf,),
            ).fetchone()[0]
            == "paused"
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM notifications WHERE user_id=%s", (actor,)
            ).fetchone()[0]
            == 1
        )


def test_preferences_preserve_prior_delivery(accounts):
    (peer, _), (owner, uid) = accounts
    w = owner.post(
        "/api/v1/workspaces", json=dict(name="Inbox", slug=uuid4().hex)
    ).json()["workspace_id"]
    prefs = "/api/v1/users/me/notification-preferences"
    inbox = "/api/v1/notifications?workspace_id=" + w
    defaults = dict(screen_match=True, paper_signal=True)
    assert owner.get(prefs).json() == defaults
    assert owner.put(prefs, json={**defaults, "email": False}).status_code == 422

    def send(kind):
        with connect() as conn:
            return str(
                conn.execute(
                    """INSERT INTO notifications(user_id,workspace_id,notification_type,title,delivery_status)
            VALUES(%s,%s,%s,'Test','sent') RETURNING notification_id""",
                    (uid, w, kind),
                ).fetchone()[0]
            )

    prior = send("screen_match")
    choice = {**defaults, "screen_match": False}
    assert owner.put(prefs, json=choice).json() == choice
    assert owner.get(prefs).json() == choice and peer.get(prefs).json() == defaults
    hidden = send("screen_match")
    visible = send("paper_signal")
    assert {n["notification_id"] for n in owner.get(inbox).json()} == {prior, visible}
    assert (
        owner.post(
            "/api/v1/notifications/" + hidden + "/read?workspace_id=" + w
        ).status_code
        == 404
    )
    assert owner.put(prefs, json=defaults).is_success
    assert hidden not in owner.get(inbox).text
    assert send("screen_match") in owner.get(inbox).text
