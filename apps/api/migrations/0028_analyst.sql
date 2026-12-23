BEGIN;
CREATE TABLE tool_registry (
    tool_registry_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tool_key VARCHAR(120) NOT NULL UNIQUE,
    display_name VARCHAR(160) NOT NULL,
    description TEXT,
    input_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
    permission_scope VARCHAR(100) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT true,
    high_impact BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE workspace_tool_policies (
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    tool_registry_id UUID NOT NULL REFERENCES tool_registry(tool_registry_id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT false,
    permission_mode VARCHAR(24) NOT NULL DEFAULT 'read_only'
        CHECK (permission_mode IN ('read_only','write_approved','disabled')),
    policy_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, tool_registry_id)
);
CREATE TABLE research_collections (
    research_collection_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    collection_name VARCHAR(180) NOT NULL,
    description TEXT,
    collection_type VARCHAR(40) NOT NULL DEFAULT 'research',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, collection_name)
);

CREATE TABLE research_collection_documents (
    research_collection_id UUID NOT NULL REFERENCES research_collections(research_collection_id) ON DELETE CASCADE,
    research_document_id UUID NOT NULL REFERENCES research_documents(research_document_id) ON DELETE CASCADE,
    added_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (research_collection_id, research_document_id)
);
CREATE TABLE tool_invocations (
    tool_invocation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tool_registry_id UUID NOT NULL REFERENCES tool_registry(tool_registry_id) ON DELETE RESTRICT,
    message_id UUID REFERENCES messages(message_id) ON DELETE SET NULL,
    execution_run_id UUID REFERENCES execution_runs(execution_run_id) ON DELETE SET NULL,
    requested_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    input_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(20) NOT NULL CHECK (status IN ('queued','running','completed','failed','blocked','needs_approval')),
    approval_required BOOLEAN NOT NULL DEFAULT false,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    error_code VARCHAR(100)
);
CREATE INDEX ix_collection_document ON research_collection_documents(research_document_id);
CREATE UNIQUE INDEX uq_analyst_reference ON tool_invocations(requested_by_user_id,(input_payload->>'reference')) WHERE input_payload ? 'reference';
INSERT INTO tool_registry(tool_key,display_name,permission_scope) VALUES
 ('price-return','Price return','market.read'),('close-range','Closing price range','market.read');
INSERT INTO permissions(permission_key,description) VALUES
 ('analysis.tools.read','Inspect available research tools'),('analysis.tools.execute','Run deterministic demo calculations')
 ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('analysis.tools.read','analysis.tools.execute') ON CONFLICT DO NOTHING;
COMMIT;
