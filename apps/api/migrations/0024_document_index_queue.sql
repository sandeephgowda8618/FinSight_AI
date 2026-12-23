BEGIN;
CREATE TABLE document_index_jobs (
    document_index_job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_version_id UUID NOT NULL REFERENCES document_versions(document_version_id) ON DELETE CASCADE,
    knowledge_index_id UUID NOT NULL REFERENCES knowledge_indexes(knowledge_index_id) ON DELETE CASCADE,
    background_job_id UUID REFERENCES background_jobs(background_job_id) ON DELETE SET NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','processing','indexed','failed','deletion_pending','deleted')),
    operation_key VARCHAR(200) NOT NULL UNIQUE,
    chunks_expected INTEGER,
    chunks_indexed INTEGER NOT NULL DEFAULT 0 CHECK (chunks_indexed >= 0),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_error_redacted TEXT,
    UNIQUE (document_version_id, knowledge_index_id, operation_key)
);
-- Only complete batches move to the optional pgvector relation.
CREATE TABLE document_embedding_stage (
    background_job_id UUID NOT NULL REFERENCES background_jobs(background_job_id) ON DELETE CASCADE,
    document_chunk_id UUID NOT NULL REFERENCES document_chunks(document_chunk_id) ON DELETE CASCADE,
    vector_text TEXT NOT NULL,
    PRIMARY KEY(background_job_id,document_chunk_id)
);
CREATE UNIQUE INDEX uq_active_document_index ON background_jobs ((payload->>'version'))
WHERE job_type='document.embed' AND status IN ('queued','running','retry_wait');
CREATE INDEX ix_document_index_history ON background_jobs(workspace_id,requested_by_user_id,created_at DESC)
WHERE job_type='document.embed';
COMMIT;
