BEGIN;
CREATE TABLE research_sources (
    research_source_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_registry_id UUID NOT NULL REFERENCES source_registry(source_registry_id) ON DELETE RESTRICT,
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    source_name VARCHAR(180) NOT NULL,
    connector_kind VARCHAR(40) NOT NULL CHECK (connector_kind IN ('manual_upload','web','filing_api','news_api','rss','other')),
    source_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    sync_enabled BOOLEAN NOT NULL DEFAULT false,
    last_sync_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, source_name)
);
CREATE TABLE research_documents (
    research_document_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    research_source_id UUID REFERENCES research_sources(research_source_id) ON DELETE SET NULL,
    company_id UUID REFERENCES companies(company_id) ON DELETE SET NULL,
    instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    document_type VARCHAR(40) NOT NULL
        CHECK (document_type IN ('filing','earnings_report','transcript','research_note','news','dataset','user_document','other')),
    title VARCHAR(500) NOT NULL,
    canonical_url TEXT,
    publisher_name VARCHAR(200),
    language_code VARCHAR(12),
    published_at TIMESTAMPTZ,
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    content_hash CHAR(64),
    lifecycle_status VARCHAR(24) NOT NULL DEFAULT 'uploaded'
        CHECK (lifecycle_status IN ('uploaded','queued','processing','indexed','failed','deletion_pending','deleted')),
    tags TEXT[] NOT NULL DEFAULT '{}',
    financial_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE document_versions (
    document_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    research_document_id UUID NOT NULL REFERENCES research_documents(research_document_id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    supersedes_version_id UUID REFERENCES document_versions(document_version_id) ON DELETE SET NULL,
    mime_type VARCHAR(120),
    size_bytes BIGINT CHECK (size_bytes IS NULL OR size_bytes >= 0),
    malware_scan_status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (malware_scan_status IN ('pending','clean','infected','skipped','failed')),
    content_hash CHAR(64) NOT NULL,
    original_storage_uri TEXT,
    extracted_text_storage_uri TEXT,
    extracted_text TEXT,
    extraction_status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (extraction_status IN ('pending','processing','succeeded','failed','unsupported')),
    extracted_at TIMESTAMPTZ,
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (research_document_id, version_number),
    UNIQUE (research_document_id, content_hash)
);
CREATE TABLE document_chunks (
    document_chunk_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_version_id UUID NOT NULL REFERENCES document_versions(document_version_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
    text_content TEXT NOT NULL,
    token_count INTEGER CHECK (token_count IS NULL OR token_count >= 0),
    page_number INTEGER CHECK (page_number IS NULL OR page_number > 0),
    section_path TEXT,
    character_start BIGINT,
    character_end BIGINT,
    paragraph_start INTEGER,
    paragraph_end INTEGER,
    table_index INTEGER,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    content_hash CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_version_id, chunk_index),
    CHECK (character_end IS NULL OR character_start IS NULL OR character_end >= character_start)
);

CREATE UNIQUE INDEX uq_document_one_active_version ON document_versions(research_document_id) WHERE is_active;
CREATE UNIQUE INDEX uq_private_document_content ON research_documents(workspace_id,owner_user_id,content_hash)
    WHERE lifecycle_status <> 'deleted';
CREATE INDEX ix_document_text ON document_chunks USING gin(to_tsvector('simple',text_content));
INSERT INTO permissions(permission_key,description) VALUES
('documents.read','Read personal documents'),
('documents.create','Upload personal plain text'),
('documents.search','Search personal excerpts')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('documents.read','documents.create','documents.search')
ON CONFLICT DO NOTHING;
COMMIT;
