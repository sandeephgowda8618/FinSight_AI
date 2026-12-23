-- FIN-13/15/63/65. Account lifecycle and explicit workspace roles.
BEGIN;

CREATE TABLE password_reset_tokens (
    reset_token_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE api_credentials (
    api_credential_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    label VARCHAR(120) NOT NULL,
    token_prefix VARCHAR(24) NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scopes TEXT[] NOT NULL DEFAULT '{}',
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE data_export_requests (
    data_export_request_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE SET NULL,
    requested_by_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    export_scope JSONB NOT NULL,
    request_status VARCHAR(24) NOT NULL DEFAULT 'queued'
        CHECK (request_status IN ('queued','processing','ready','failed','expired','cancelled')),
    artifact_uri TEXT,
    artifact_expires_at TIMESTAMPTZ,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    error_redacted TEXT
);

CREATE TABLE account_deletion_requests (
    account_deletion_request_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    target_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    requested_by_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    approved_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    request_status VARCHAR(24) NOT NULL DEFAULT 'requested'
        CHECK (request_status IN ('requested','under_review','approved','processing','completed','rejected','cancelled')),
    retention_and_ownership_plan JSONB NOT NULL DEFAULT '{}'::jsonb,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    decision_note TEXT
);

CREATE INDEX ix_reset_user ON password_reset_tokens(user_id) WHERE consumed_at IS NULL;
CREATE INDEX ix_credentials_owner ON api_credentials(user_id, created_at DESC);
INSERT INTO roles(role_key,display_name,scope) VALUES
    ('workspace_admin','Workspace Administrator','workspace'),
    ('operator','Operator','workspace'),
    ('standard_user','Standard User','workspace')
ON CONFLICT(role_key) DO NOTHING;

CREATE FUNCTION enforce_workspace_role_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM roles WHERE role_id=NEW.role_id AND scope='workspace') THEN
        RAISE EXCEPTION 'Workspace role required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER workspace_role_scope BEFORE INSERT OR UPDATE OF role_id ON workspace_members
FOR EACH ROW EXECUTE FUNCTION enforce_workspace_role_scope();

-- Also cover password rotation performed by the trusted provisioning CLI.
CREATE FUNCTION invalidate_previous_password() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE password_reset_tokens SET consumed_at=now() WHERE user_id=NEW.user_id AND consumed_at IS NULL;
    UPDATE mfa_login_challenges SET consumed_at=now() WHERE user_id=NEW.user_id AND consumed_at IS NULL;
    UPDATE auth_sessions SET revoked_at=now(), revoke_reason='password_changed'
        WHERE user_id=NEW.user_id AND revoked_at IS NULL;
    RETURN NEW;
END
$$;
CREATE TRIGGER changed_password AFTER UPDATE OF password_hash ON users
FOR EACH ROW WHEN (OLD.password_hash IS DISTINCT FROM NEW.password_hash)
EXECUTE FUNCTION invalidate_previous_password();
COMMIT;
