BEGIN;
CREATE TABLE dashboard_layouts (
    dashboard_layout_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    layout_name VARCHAR(160) NOT NULL,
    is_default BOOLEAN NOT NULL DEFAULT false,
    layout_version INTEGER NOT NULL DEFAULT 1 CHECK (layout_version > 0),
    layout_preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, layout_name)
);
CREATE UNIQUE INDEX uq_dashboard_default_per_user ON dashboard_layouts(workspace_id, owner_user_id) WHERE is_default;

CREATE TABLE dashboard_widgets (
    dashboard_widget_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_layout_id UUID NOT NULL REFERENCES dashboard_layouts(dashboard_layout_id) ON DELETE CASCADE,
    widget_key VARCHAR(120) NOT NULL,
    title VARCHAR(180),
    position_x INTEGER NOT NULL DEFAULT 0,
    position_y INTEGER NOT NULL DEFAULT 0,
    width_units INTEGER NOT NULL DEFAULT 4 CHECK (width_units > 0),
    height_units INTEGER NOT NULL DEFAULT 3 CHECK (height_units > 0),
    widget_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    display_order INTEGER NOT NULL DEFAULT 0
);


INSERT INTO permissions(permission_key,description) VALUES
 ('dashboard.read','Read personal dashboard layout'),
 ('dashboard.write','Save personal dashboard layout')
ON CONFLICT (permission_key) DO NOTHING;

INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id, permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('dashboard.read','dashboard.write')
ON CONFLICT DO NOTHING;
COMMIT;
