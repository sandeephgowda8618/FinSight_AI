BEGIN;
CREATE TABLE provider_connections (
    provider_connection_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    market_data_provider_id UUID NOT NULL REFERENCES market_data_providers(market_data_provider_id) ON DELETE RESTRICT,
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    connection_name VARCHAR(160) NOT NULL,
    secret_ref TEXT,
    access_mode VARCHAR(20) NOT NULL DEFAULT 'read_only' CHECK (access_mode IN ('read_only','admin')),
    connection_status VARCHAR(20) NOT NULL DEFAULT 'unverified'
        CHECK (connection_status IN ('unverified','healthy','failed','revoked','disabled')),
    last_tested_at TIMESTAMPTZ,
    last_successful_sync_at TIMESTAMPTZ,
    non_secret_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider_connection_id, workspace_id)
);
CREATE TABLE ingestion_batches (
    ingestion_batch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_connection_id UUID REFERENCES provider_connections(provider_connection_id) ON DELETE SET NULL,
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    background_job_id UUID REFERENCES background_jobs(background_job_id) ON DELETE SET NULL,
    batch_type VARCHAR(60) NOT NULL,
    idempotency_key VARCHAR(200) NOT NULL UNIQUE,
    request_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','validated','completed','partial','failed','cancelled')),
    requested_start_at TIMESTAMPTZ,
    requested_end_at TIMESTAMPTZ,
    rows_received BIGINT NOT NULL DEFAULT 0 CHECK (rows_received >= 0),
    rows_accepted BIGINT NOT NULL DEFAULT 0 CHECK (rows_accepted >= 0),
    rows_rejected BIGINT NOT NULL DEFAULT 0 CHECK (rows_rejected >= 0),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    error_summary TEXT
);

CREATE TABLE raw_data_records (
    raw_data_record_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ingestion_batch_id UUID NOT NULL REFERENCES ingestion_batches(ingestion_batch_id) ON DELETE CASCADE,
    external_record_key VARCHAR(240),
    entity_type VARCHAR(80) NOT NULL,
    observed_at TIMESTAMPTZ,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload JSONB NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    validation_status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (validation_status IN ('pending','accepted','rejected','duplicate')),
    UNIQUE (ingestion_batch_id, payload_hash)
);

CREATE TABLE data_quality_rules (
    data_quality_rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    rule_key VARCHAR(120) NOT NULL,
    entity_type VARCHAR(80) NOT NULL,
    severity VARCHAR(16) NOT NULL CHECK (severity IN ('info','warning','error','critical')),
    rule_definition JSONB NOT NULL,
    is_enabled BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, rule_key)
);

CREATE TABLE data_quality_issues (
    data_quality_issue_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE CASCADE,
    ingestion_batch_id UUID REFERENCES ingestion_batches(ingestion_batch_id) ON DELETE CASCADE,
    data_quality_rule_id UUID REFERENCES data_quality_rules(data_quality_rule_id) ON DELETE SET NULL,
    entity_type VARCHAR(80) NOT NULL,
    entity_id UUID,
    field_name VARCHAR(160),
    severity VARCHAR(16) NOT NULL CHECK (severity IN ('info','warning','error','critical')),
    issue_code VARCHAR(100) NOT NULL,
    issue_detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    issue_status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (issue_status IN ('open','resolved','waived')),
    detected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    resolved_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL
);
CREATE INDEX ix_market_ingest_history ON ingestion_batches(batch_type,started_at DESC);
CREATE INDEX ix_market_issues ON data_quality_issues(ingestion_batch_id);
CREATE UNIQUE INDEX uq_demo_current ON data_snapshots(source_registry_id)
WHERE dataset_type='daily_bars' AND workspace_id IS NULL AND data_mode='demo' AND snapshot_status='current';
INSERT INTO permissions(permission_key,description) VALUES
('providers.read','View demo providers'),('sources.read','View demo source registry'),
('ingestion.read','View demo ingestion history'),('quality.read','Review demo quality findings'),
('datasets.export','Export authorized daily bars'),('market-data.ingest','Request internal demo refresh'),
('market-data.reconcile','Verify demo snapshot') ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions WHERE scope='workspace'
AND role_key IN ('workspace_admin','operator','standard_user') AND permission_key IN
('providers.read','sources.read','ingestion.read','quality.read','datasets.export') ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions WHERE scope='workspace'
AND role_key IN ('workspace_admin','operator') AND permission_key IN ('market-data.ingest','market-data.reconcile') ON CONFLICT DO NOTHING;
COMMIT;
