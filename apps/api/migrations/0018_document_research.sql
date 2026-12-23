BEGIN;
CREATE TABLE knowledge_indexes (
    knowledge_index_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    index_name VARCHAR(180) NOT NULL,
    ai_model_id UUID NOT NULL REFERENCES ai_models(ai_model_id) ON DELETE RESTRICT,
    embedding_dimension INTEGER NOT NULL CHECK (embedding_dimension > 0),
    distance_metric VARCHAR(20) NOT NULL DEFAULT 'cosine' CHECK (distance_metric IN ('cosine','l2','inner_product')),
    chunking_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
    index_version INTEGER NOT NULL DEFAULT 1 CHECK (index_version > 0),
    index_status VARCHAR(20) NOT NULL DEFAULT 'building'
        CHECK (index_status IN ('building','ready','stale','rebuilding','failed','disabled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, index_name, index_version)
);


INSERT INTO permissions(permission_key,description) VALUES
('documents.manage','Manage own titles and versions'),
('documents.reindex','Index own active document for local semantic retrieval')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('documents.manage','documents.reindex')
ON CONFLICT DO NOTHING;
COMMIT;
