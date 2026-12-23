BEGIN;
CREATE TABLE notifications (
    notification_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    notification_type VARCHAR(80) NOT NULL,
    title VARCHAR(240) NOT NULL,
    body TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    read_at TIMESTAMPTZ,
    delivery_status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (delivery_status IN ('queued','sent','failed','suppressed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE alert_rules (
    alert_rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    alert_name VARCHAR(180) NOT NULL,
    alert_type VARCHAR(40) NOT NULL CHECK (alert_type IN ('price','percentage_change','indicator','screen','signal','workflow','data_quality','system')),
    rule_definition JSONB NOT NULL,
    instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    watchlist_id UUID REFERENCES watchlists(watchlist_id) ON DELETE CASCADE,
    is_enabled BOOLEAN NOT NULL DEFAULT true,
    cooldown_seconds INTEGER NOT NULL DEFAULT 0 CHECK (cooldown_seconds >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE alert_events (
    alert_event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    alert_rule_id UUID NOT NULL REFERENCES alert_rules(alert_rule_id) ON DELETE CASCADE,
    instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    deduplication_key VARCHAR(240) NOT NULL UNIQUE,
    triggering_observation JSONB NOT NULL,
    trigger_condition JSONB NOT NULL,
    event_status VARCHAR(20) NOT NULL DEFAULT 'triggered'
        CHECK (event_status IN ('triggered','acknowledged','resolved','suppressed','delivery_failed')),
    triggered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at TIMESTAMPTZ,
    acknowledged_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE TABLE workflow_definitions (
    workflow_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    workflow_name VARCHAR(180) NOT NULL,
    description TEXT,
    workflow_status VARCHAR(20) NOT NULL DEFAULT 'draft'
        CHECK (workflow_status IN ('draft','enabled','disabled','archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, workflow_name)
);

CREATE TABLE workflow_versions (
    workflow_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_definition_id UUID NOT NULL REFERENCES workflow_definitions(workflow_definition_id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    instructions TEXT,
    ai_model_id UUID REFERENCES ai_models(ai_model_id) ON DELETE SET NULL,
    ai_config_version_id UUID REFERENCES ai_config_versions(ai_config_version_id) ON DELETE SET NULL,
    input_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
    execution_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
    retry_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
    timeout_seconds INTEGER NOT NULL DEFAULT 300 CHECK (timeout_seconds > 0),
    is_published BOOLEAN NOT NULL DEFAULT false,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workflow_definition_id, version_number)
);

CREATE TABLE workflow_schedules (
    workflow_schedule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_definition_id UUID NOT NULL REFERENCES workflow_definitions(workflow_definition_id) ON DELETE CASCADE,
    workflow_version_id UUID NOT NULL REFERENCES workflow_versions(workflow_version_id) ON DELETE RESTRICT,
    schedule_expression VARCHAR(120) NOT NULL,
    timezone_name VARCHAR(80) NOT NULL,
    schedule_status VARCHAR(20) NOT NULL DEFAULT 'enabled' CHECK (schedule_status IN ('enabled','paused','disabled')),
    next_run_at TIMESTAMPTZ,
    last_run_at TIMESTAMPTZ,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE workflow_runs (
    workflow_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_definition_id UUID NOT NULL REFERENCES workflow_definitions(workflow_definition_id) ON DELETE RESTRICT,
    workflow_version_id UUID NOT NULL REFERENCES workflow_versions(workflow_version_id) ON DELETE RESTRICT,
    execution_run_id UUID NOT NULL UNIQUE REFERENCES execution_runs(execution_run_id) ON DELETE RESTRICT,
    workflow_schedule_id UUID REFERENCES workflow_schedules(workflow_schedule_id) ON DELETE SET NULL,
    input_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_result JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX uq_screen_alert_version ON alert_rules(workspace_id,owner_user_id,(rule_definition->>'screen_id'),(rule_definition->>'version')) WHERE alert_type='screen';
CREATE INDEX ix_due_screen_schedule ON workflow_schedules(next_run_at) WHERE schedule_status='enabled';
CREATE INDEX ix_notification_inbox ON notifications(workspace_id,user_id,created_at DESC);
INSERT INTO permissions(permission_key,description) VALUES
('alerts.manage','Manage own screen alerts'),('workflows.schedule','Schedule private screens'),
('notifications.read','Review personal notifications') ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('alerts.manage','workflows.schedule','notifications.read')
ON CONFLICT DO NOTHING;
COMMIT;
