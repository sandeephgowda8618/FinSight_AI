BEGIN;
CREATE TABLE conversations (
    conversation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    title VARCHAR(300) NOT NULL DEFAULT 'New conversation',
    conversation_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (conversation_status IN ('active','archived','deleted')),
    rag_enabled BOOLEAN NOT NULL DEFAULT true,
    selected_ai_model_id UUID REFERENCES ai_models(ai_model_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);
CREATE TABLE messages (
    message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    parent_message_id UUID REFERENCES messages(message_id) ON DELETE SET NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('system','user','assistant','tool')),
    content TEXT,
    structured_content JSONB NOT NULL DEFAULT '{}'::jsonb,
    message_status VARCHAR(20) NOT NULL DEFAULT 'completed'
        CHECK (message_status IN ('pending','streaming','completed','cancelled','failed')),
    generation_number INTEGER NOT NULL DEFAULT 1 CHECK (generation_number > 0),
    ai_model_id UUID REFERENCES ai_models(ai_model_id) ON DELETE SET NULL,
    ai_config_version_id UUID REFERENCES ai_config_versions(ai_config_version_id) ON DELETE SET NULL,
    prompt_tokens INTEGER CHECK (prompt_tokens IS NULL OR prompt_tokens >= 0),
    completion_tokens INTEGER CHECK (completion_tokens IS NULL OR completion_tokens >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    UNIQUE (parent_message_id, generation_number)
);
CREATE TABLE message_feedback (
    message_feedback_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id UUID NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    rating VARCHAR(20) NOT NULL CHECK (rating IN ('helpful','unhelpful','report_issue')),
    comment TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (message_id, user_id)
);
CREATE TABLE rag_config_versions (
    rag_config_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    config_name VARCHAR(160) NOT NULL,
    chunking_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    retrieval_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    permission_filter_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT false,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, version_number)
);
CREATE UNIQUE INDEX uq_rag_config_active_per_workspace ON rag_config_versions(workspace_id) WHERE is_active;

CREATE TABLE retrieval_runs (
    retrieval_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID REFERENCES conversations(conversation_id) ON DELETE SET NULL,
    message_id UUID REFERENCES messages(message_id) ON DELETE SET NULL,
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    requested_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    rag_config_version_id UUID REFERENCES rag_config_versions(rag_config_version_id) ON DELETE SET NULL,
    knowledge_index_id UUID REFERENCES knowledge_indexes(knowledge_index_id) ON DELETE SET NULL,
    query_text_redacted TEXT,
    query_embedding_model_id UUID REFERENCES ai_models(ai_model_id) ON DELETE SET NULL,
    filter_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(20) NOT NULL DEFAULT 'completed' CHECK (status IN ('running','completed','failed','empty')),
    candidates_count INTEGER NOT NULL DEFAULT 0 CHECK (candidates_count >= 0),
    returned_count INTEGER NOT NULL DEFAULT 0 CHECK (returned_count >= 0),
    permission_filtered_count INTEGER NOT NULL DEFAULT 0 CHECK (permission_filtered_count >= 0),
    elapsed_ms BIGINT CHECK (elapsed_ms IS NULL OR elapsed_ms >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE retrieval_run_chunks (
    retrieval_run_id UUID NOT NULL REFERENCES retrieval_runs(retrieval_run_id) ON DELETE CASCADE,
    document_chunk_id UUID NOT NULL REFERENCES document_chunks(document_chunk_id) ON DELETE RESTRICT,
    rank_position INTEGER NOT NULL CHECK (rank_position > 0),
    similarity_score NUMERIC(12,10),
    included_in_context BOOLEAN NOT NULL DEFAULT false,
    exclusion_reason VARCHAR(100),
    source_page INTEGER,
    source_section TEXT,
    PRIMARY KEY (retrieval_run_id, document_chunk_id),
    UNIQUE (retrieval_run_id, rank_position)
);
CREATE TABLE financial_metric_definitions (
    financial_metric_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    metric_key VARCHAR(120) NOT NULL UNIQUE,
    display_name VARCHAR(160) NOT NULL,
    description TEXT,
    source_concept VARCHAR(200),
    canonical_unit VARCHAR(40) NOT NULL,
    value_type VARCHAR(20) NOT NULL DEFAULT 'numeric' CHECK (value_type IN ('numeric','text','boolean')),
    calculation_definition JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_derived BOOLEAN NOT NULL DEFAULT false
);
CREATE TABLE financial_statements (
    financial_statement_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(company_id) ON DELETE CASCADE,
    instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    source_registry_id UUID REFERENCES source_registry(source_registry_id) ON DELETE SET NULL,
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    statement_type VARCHAR(24) NOT NULL CHECK (statement_type IN ('income','balance_sheet','cash_flow','other')),
    period_type VARCHAR(24) NOT NULL CHECK (period_type IN ('quarterly','annual','ttm','instant','other')),
    fiscal_year INTEGER,
    fiscal_period VARCHAR(20),
    period_start DATE,
    period_end DATE NOT NULL,
    filed_at TIMESTAMPTZ,
    accepted_at TIMESTAMPTZ,
    accession_number VARCHAR(80),
    filing_url TEXT,
    reporting_currency CHAR(3) REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    source_observed_at TIMESTAMPTZ,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_at TIMESTAMPTZ,
    CHECK (period_start IS NULL OR period_end >= period_start),
    UNIQUE (company_id, statement_type, period_type, period_end, accession_number)
);
CREATE TABLE financial_facts (
    financial_fact_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    financial_statement_id UUID NOT NULL REFERENCES financial_statements(financial_statement_id) ON DELETE CASCADE,
    financial_metric_definition_id UUID NOT NULL REFERENCES financial_metric_definitions(financial_metric_definition_id) ON DELETE RESTRICT,
    reported_concept VARCHAR(240),
    numeric_value NUMERIC(30,10),
    text_value TEXT,
    boolean_value BOOLEAN,
    unit VARCHAR(40) NOT NULL,
    currency_code CHAR(3) REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    dimensions JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_locator VARCHAR(240),
    fact_context JSONB NOT NULL DEFAULT '{}'::jsonb,
    valid_from TIMESTAMPTZ,
    valid_to TIMESTAMPTZ,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_at TIMESTAMPTZ,
    content_hash CHAR(64),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (num_nonnulls(numeric_value, text_value, boolean_value) <= 1)
);
CREATE TABLE reports (
    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    execution_run_id UUID REFERENCES execution_runs(execution_run_id) ON DELETE SET NULL,
    report_type VARCHAR(40) NOT NULL
        CHECK (report_type IN ('company_research','valuation','risk_analysis','portfolio_review','screen','backtest','custom')),
    title VARCHAR(300) NOT NULL,
    summary TEXT,
    report_content JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_uri TEXT,
    artifact_mime_type VARCHAR(120),
    as_of_at TIMESTAMPTZ,
    report_status VARCHAR(20) NOT NULL DEFAULT 'draft'
        CHECK (report_status IN ('draft','generating','ready','failed','archived','deletion_pending')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE report_citations (
    report_citation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id UUID NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    document_version_id UUID REFERENCES document_versions(document_version_id) ON DELETE SET NULL,
    document_chunk_id UUID REFERENCES document_chunks(document_chunk_id) ON DELETE SET NULL,
    financial_fact_id UUID REFERENCES financial_facts(financial_fact_id) ON DELETE SET NULL,
    source_registry_id UUID REFERENCES source_registry(source_registry_id) ON DELETE SET NULL,
    citation_label VARCHAR(300),
    source_url TEXT,
    page_number INTEGER,
    section_label TEXT,
    quoted_text TEXT,
    accessed_at TIMESTAMPTZ,
    CHECK (num_nonnulls(document_version_id, document_chunk_id, financial_fact_id, source_registry_id, source_url) >= 1)
);
CREATE INDEX ix_personal_conversations ON conversations(workspace_id,owner_user_id,updated_at DESC);
CREATE INDEX ix_thread_messages ON messages(conversation_id,created_at);
CREATE UNIQUE INDEX uq_one_stream ON messages(conversation_id) WHERE message_status='streaming';
CREATE INDEX ix_personal_reports ON reports(workspace_id,owner_user_id,created_at DESC);
INSERT INTO permissions(permission_key,description) VALUES
('conversations.create','Personal research conversations.create'),
('conversations.read','Personal research conversations.read'),
('conversations.write','Personal research conversations.write'),
('conversations.delete','Personal research conversations.delete'),
('analysis.feedback','Personal research analysis.feedback'),
('reports.read','Personal research reports.read'),
('reports.write','Personal research reports.write'),
('reports.export','Personal research reports.export')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('conversations.create', 'conversations.read', 'conversations.write', 'conversations.delete', 'analysis.feedback', 'reports.read', 'reports.write', 'reports.export')
ON CONFLICT DO NOTHING;
COMMIT;
