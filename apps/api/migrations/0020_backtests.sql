BEGIN;
CREATE TABLE strategies (
    strategy_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    strategy_name VARCHAR(180) NOT NULL,
    description TEXT,
    strategy_status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (strategy_status IN ('draft','validated','archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, strategy_name)
);

CREATE TABLE strategy_versions (
    strategy_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_id UUID NOT NULL REFERENCES strategies(strategy_id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    parent_version_id UUID REFERENCES strategy_versions(strategy_version_id) ON DELETE SET NULL,
    strategy_definition JSONB NOT NULL,
    entry_rules JSONB NOT NULL,
    exit_rules JSONB NOT NULL,
    position_sizing_rules JSONB NOT NULL DEFAULT '{}'::jsonb,
    risk_controls JSONB NOT NULL DEFAULT '{}'::jsonb,
    parameter_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_status VARCHAR(20) NOT NULL DEFAULT 'unvalidated'
        CHECK (validation_status IN ('unvalidated','valid','invalid','needs_data')),
    validation_report JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (strategy_id, version_number)
);

CREATE TABLE strategy_universe_instruments (
    strategy_version_id UUID NOT NULL REFERENCES strategy_versions(strategy_version_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    PRIMARY KEY (strategy_version_id, instrument_id)
);

CREATE TABLE strategy_variants (
    strategy_variant_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_version_id UUID NOT NULL REFERENCES strategy_versions(strategy_version_id) ON DELETE CASCADE,
    variant_name VARCHAR(160) NOT NULL,
    parameter_overrides JSONB NOT NULL,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (strategy_version_id, variant_name)
);
CREATE TABLE cost_model_versions (
    cost_model_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    model_name VARCHAR(160) NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    market_code VARCHAR(20) NOT NULL DEFAULT 'US',
    assumptions JSONB NOT NULL,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, model_name, version_number)
);

CREATE TABLE backtest_runs (
    backtest_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_run_id UUID NOT NULL UNIQUE REFERENCES execution_runs(execution_run_id) ON DELETE RESTRICT,
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    strategy_version_id UUID NOT NULL REFERENCES strategy_versions(strategy_version_id) ON DELETE RESTRICT,
    strategy_variant_id UUID REFERENCES strategy_variants(strategy_variant_id) ON DELETE SET NULL,
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    cost_model_version_id UUID REFERENCES cost_model_versions(cost_model_version_id) ON DELETE RESTRICT,
    benchmark_instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    interval_code VARCHAR(20) NOT NULL DEFAULT '1d',
    initial_capital NUMERIC(30,10) NOT NULL CHECK (initial_capital > 0),
    currency_code CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    execution_assumptions JSONB NOT NULL DEFAULT '{}'::jsonb,
    integrity_checks JSONB NOT NULL DEFAULT '{}'::jsonb,
    out_of_sample_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','partial','failed','insufficient_data','cancelled')),
    data_limitations JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_date >= start_date)
);
CREATE INDEX ix_personal_backtests ON backtest_runs(workspace_id,owner_user_id,created_at DESC);
INSERT INTO permissions(permission_key,description) VALUES
('backtests.run','Simulate private demo strategies'),('backtests.read','Review own demo backtests')
ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('backtests.run','backtests.read') ON CONFLICT DO NOTHING;
COMMIT;
