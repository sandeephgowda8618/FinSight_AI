-- FIN-55/57/61/83. Canonical subset for workspace-scoped and personal execution.
BEGIN;

CREATE TABLE workspaces (
    workspace_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(160) NOT NULL,
    slug VARCHAR(180) NOT NULL UNIQUE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    workspace_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (workspace_status IN ('active','suspended','archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE workspace_members (
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role_id UUID NOT NULL REFERENCES roles(role_id) ON DELETE RESTRICT,
    member_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (member_status IN ('invited','active','suspended','removed')),
    invited_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    joined_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);

CREATE TABLE ai_providers (
    ai_provider_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_key VARCHAR(100) NOT NULL UNIQUE,
    display_name VARCHAR(160) NOT NULL,
    provider_kind VARCHAR(30) NOT NULL
        CHECK (provider_kind IN ('ollama','openai_compatible','local','hosted','other')),
    base_url TEXT,
    secret_ref TEXT,
    provider_status VARCHAR(20) NOT NULL DEFAULT 'configured'
        CHECK (provider_status IN ('configured','healthy','degraded','unavailable','disabled')),
    last_health_check_at TIMESTAMPTZ,
    non_secret_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ai_models (
    ai_model_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ai_provider_id UUID NOT NULL REFERENCES ai_providers(ai_provider_id) ON DELETE RESTRICT,
    model_key VARCHAR(160) NOT NULL,
    model_name VARCHAR(240) NOT NULL,
    model_type VARCHAR(24) NOT NULL CHECK (model_type IN ('chat','embedding','reranker','other')),
    embedding_dimension INTEGER CHECK (embedding_dimension IS NULL OR embedding_dimension > 0),
    context_window_tokens INTEGER CHECK (context_window_tokens IS NULL OR context_window_tokens > 0),
    is_available BOOLEAN NOT NULL DEFAULT true,
    model_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ai_provider_id, model_key),
    CHECK ((model_type = 'embedding' AND embedding_dimension IS NOT NULL) OR model_type <> 'embedding')
);

CREATE TABLE ai_config_versions (
    ai_config_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ai_model_id UUID NOT NULL REFERENCES ai_models(ai_model_id) ON DELETE RESTRICT,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    config_name VARCHAR(160) NOT NULL,
    generation_parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT false,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ai_model_id, version_number)
);

CREATE TABLE execution_runs (
    execution_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE SET NULL,
    initiated_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    execution_type VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','failed','cancelled','needs_approval')),
    idempotency_key VARCHAR(200),
    correlation_id UUID,
    input_parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_artifact_uri TEXT,
    error_code VARCHAR(100),
    error_message_redacted TEXT,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    duration_ms BIGINT CHECK (duration_ms IS NULL OR duration_ms >= 0),
    UNIQUE (workspace_id, idempotency_key)
);

CREATE TABLE execution_steps (
    execution_step_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_run_id UUID NOT NULL REFERENCES execution_runs(execution_run_id) ON DELETE CASCADE,
    step_number INTEGER NOT NULL CHECK (step_number >= 0),
    step_key VARCHAR(120) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','failed','skipped','cancelled')),
    input_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code VARCHAR(100),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    UNIQUE (execution_run_id, step_number)
);

CREATE TABLE execution_events (
    execution_event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_run_id UUID NOT NULL REFERENCES execution_runs(execution_run_id) ON DELETE CASCADE,
    execution_step_id UUID REFERENCES execution_steps(execution_step_id) ON DELETE SET NULL,
    event_type VARCHAR(80) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'info' CHECK (severity IN ('debug','info','warning','error')),
    message_redacted TEXT,
    event_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE background_jobs (
    background_job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_run_id UUID REFERENCES execution_runs(execution_run_id) ON DELETE SET NULL,
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE SET NULL,
    requested_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    job_type VARCHAR(100) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','failed','cancelled','retry_wait')),
    idempotency_key VARCHAR(200) UNIQUE,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    max_attempts SMALLINT NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 20),
    attempt_count SMALLINT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_error_redacted TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE job_attempts (
    job_attempt_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    background_job_id UUID NOT NULL REFERENCES background_jobs(background_job_id) ON DELETE CASCADE,
    attempt_number SMALLINT NOT NULL CHECK (attempt_number > 0),
    worker_id VARCHAR(120),
    status VARCHAR(20) NOT NULL CHECK (status IN ('running','completed','failed','cancelled')),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    error_code VARCHAR(100),
    error_message_redacted TEXT,
    UNIQUE (background_job_id, attempt_number)
);
CREATE UNIQUE INDEX uq_ai_config_active_per_model ON ai_config_versions(ai_model_id) WHERE is_active;
CREATE INDEX ix_workspace_members_user ON workspace_members(user_id, member_status);
CREATE INDEX ix_execution_runs_workspace_time ON execution_runs(workspace_id, queued_at DESC);
CREATE INDEX ix_execution_runs_status ON execution_runs(status, queued_at);
CREATE INDEX ix_background_jobs_dispatch ON background_jobs(status, available_at) WHERE status IN ('queued','retry_wait');
CREATE INDEX ix_job_attempts_job ON job_attempts(background_job_id, attempt_number DESC);

CREATE UNIQUE INDEX uq_personal_operation ON execution_runs
    (initiated_by_user_id, execution_type, idempotency_key) WHERE workspace_id IS NULL;
CREATE INDEX ix_personal_history ON execution_runs(initiated_by_user_id, queued_at DESC, execution_run_id DESC);
CREATE INDEX ix_run_events ON execution_events(execution_run_id, occurred_at, execution_event_id);
CREATE UNIQUE INDEX uq_active_default_model ON ai_config_versions(config_name) WHERE is_active;
ALTER TABLE audit_events ADD CONSTRAINT audit_workspace_fk
    FOREIGN KEY(workspace_id) REFERENCES workspaces(workspace_id) ON DELETE RESTRICT;
COMMIT;
