from fastapi import HTTPException


def authorize(conn, workspace, actor, permission):
    row = conn.execute(
        """SELECT 1 FROM workspace_members m JOIN workspaces w USING(workspace_id)
        JOIN roles r USING(role_id) JOIN role_permissions rp USING(role_id)
        JOIN permissions p USING(permission_id)
        WHERE m.workspace_id=%s AND m.user_id=%s AND m.member_status='active'
        AND w.workspace_status='active' AND r.scope='workspace' AND p.permission_key=%s
        FOR SHARE OF m,w,rp""",
        (workspace, actor, permission),
    ).fetchone()
    if not row:
        raise HTTPException(403, "Workspace access unavailable")
