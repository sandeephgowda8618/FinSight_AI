"""Personal dashboard layouts scoped to an active workspace."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.database import connect
from app.workspace_access import authorize
from app.platform_api import audit


class Widget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Literal["database", "model", "market", "runs"]
    wide: bool = False


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: UUID
    version: int = Field(ge=0, le=2147483646)
    widgets: list[Widget] = Field(max_length=4)

    @field_validator("widgets")
    @classmethod
    def unique(cls, widgets):
        if len({w.key for w in widgets}) != len(widgets):
            raise ValueError("Duplicate widget")
        return widgets


def build_layouts(current_user, check_origin):
    router = APIRouter(prefix="/api/v1/dashboard", dependencies=[Depends(check_origin)])

    @router.get("/widgets")
    def read(workspace_id: UUID, user=Depends(current_user)) -> Layout:
        actor = user["user_id"]
        with connect() as conn:
            authorize(conn, workspace_id, actor, "dashboard.read")
            rows = conn.execute(
                """SELECT l.layout_version,d.widget_key,d.width_units
                FROM dashboard_layouts l LEFT JOIN dashboard_widgets d USING(dashboard_layout_id)
                WHERE l.workspace_id=%s AND l.owner_user_id=%s AND l.is_default
                ORDER BY d.display_order""",
                (workspace_id, actor),
            ).fetchall()
        if not rows:
            return Layout(
                workspace_id=workspace_id,
                version=0,
                widgets=[
                    Widget(key=k) for k in ("database", "model", "market", "runs")
                ],
            )
        return Layout(
            workspace_id=workspace_id,
            version=rows[0][0],
            widgets=[Widget(key=k, wide=w == 8) for _, k, w in rows if k],
        )

    @router.put("/layout")
    def save(body: Layout, request: Request, user=Depends(current_user)) -> Layout:
        actor = user["user_id"]
        with connect() as conn:
            authorize(conn, body.workspace_id, actor, "dashboard.write")
            if body.version == 0:
                row = conn.execute(
                    """INSERT INTO dashboard_layouts(workspace_id,owner_user_id,layout_name,is_default)
                    VALUES (%s,%s,'Overview',true) ON CONFLICT DO NOTHING RETURNING dashboard_layout_id""",
                    (body.workspace_id, actor),
                ).fetchone()
            else:
                row = conn.execute(
                    """UPDATE dashboard_layouts SET layout_version=layout_version+1,updated_at=now()
                    WHERE workspace_id=%s AND owner_user_id=%s AND is_default AND layout_version=%s
                    RETURNING dashboard_layout_id""",
                    (body.workspace_id, actor, body.version),
                ).fetchone()
            if not row:
                raise HTTPException(409, "Layout changed")
            conn.execute(
                "DELETE FROM dashboard_widgets WHERE dashboard_layout_id=%s", row
            )
            for i, widget in enumerate(body.widgets):
                conn.execute(
                    """INSERT INTO dashboard_widgets(dashboard_layout_id,widget_key,width_units,display_order)
                    VALUES (%s,%s,%s,%s)""",
                    (row[0], widget.key, 8 if widget.wide else 4, i),
                )
            audit(
                conn,
                request,
                actor,
                "dashboard.save",
                "dashboard_layout",
                row[0],
                workspace=body.workspace_id,
            )
        return body.model_copy(update={"version": body.version + 1})

    return router
