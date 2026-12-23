BEGIN;
CREATE TABLE workflow_steps (
    workflow_step_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_version_id UUID NOT NULL REFERENCES workflow_versions(workflow_version_id) ON DELETE CASCADE,
    step_key VARCHAR(100) NOT NULL,
    step_order INTEGER NOT NULL CHECK (step_order > 0),
    step_type VARCHAR(40) NOT NULL CHECK (step_type IN ('llm','tool','retrieval','condition','approval','transform','report')),
    step_config JSONB NOT NULL,
    timeout_seconds INTEGER CHECK (timeout_seconds IS NULL OR timeout_seconds > 0),
    retry_limit SMALLINT NOT NULL DEFAULT 0 CHECK (retry_limit BETWEEN 0 AND 20),
    UNIQUE (workflow_version_id, step_key),
    UNIQUE (workflow_version_id, step_order)
);

CREATE INDEX ix_workflow_history ON workflow_runs(workflow_definition_id,created_at DESC);
INSERT INTO permissions(permission_key,description) VALUES
('workflows.write','Create personal research workflows'),('workflows.read','Review own workflow history'),
('workflows.run','Run personal research workflows') ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('workflows.read','workflows.write','workflows.run') ON CONFLICT DO NOTHING;
COMMIT;
