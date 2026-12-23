BEGIN;
CREATE TABLE risk_model_versions (
    risk_model_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_key VARCHAR(100) NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    methodology VARCHAR(40) NOT NULL,
    implementation_version VARCHAR(120) NOT NULL,
    implementation_hash CHAR(64),
    formula_definitions JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (model_key, version_number)
);

CREATE TABLE risk_config_versions (
    risk_config_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    config_name VARCHAR(160) NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    risk_free_rate NUMERIC(14,10),
    annualization_factor NUMERIC(12,6) NOT NULL DEFAULT 252 CHECK (annualization_factor > 0),
    default_confidence_level NUMERIC(6,5) NOT NULL DEFAULT 0.95000 CHECK (default_confidence_level > 0 AND default_confidence_level < 1),
    default_benchmark_instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    configuration JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT false,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, config_name, version_number)
);
CREATE UNIQUE INDEX uq_risk_config_active ON risk_config_versions(workspace_id, config_name) WHERE is_active;

CREATE TABLE risk_runs (
    risk_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_run_id UUID NOT NULL UNIQUE REFERENCES execution_runs(execution_run_id) ON DELETE RESTRICT,
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    portfolio_id UUID REFERENCES portfolios(portfolio_id) ON DELETE SET NULL,
    portfolio_snapshot_id UUID REFERENCES portfolio_snapshots(portfolio_snapshot_id) ON DELETE SET NULL,
    risk_model_version_id UUID NOT NULL REFERENCES risk_model_versions(risk_model_version_id) ON DELETE RESTRICT,
    risk_config_version_id UUID REFERENCES risk_config_versions(risk_config_version_id) ON DELETE SET NULL,
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    benchmark_instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    run_name VARCHAR(180),
    calculation_method VARCHAR(24) NOT NULL
        CHECK (calculation_method IN ('historical','parametric','monte_carlo','hybrid')),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    return_frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    confidence_level NUMERIC(6,5) NOT NULL DEFAULT 0.95000 CHECK (confidence_level > 0 AND confidence_level < 1),
    annualization_factor NUMERIC(12,6) NOT NULL DEFAULT 252 CHECK (annualization_factor > 0),
    risk_free_rate NUMERIC(14,10),
    simulation_count INTEGER,
    random_seed BIGINT,
    covariance_method VARCHAR(40),
    config_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(20) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','partial','failed','insufficient_data')),
    data_limitations JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_date >= start_date),
    CHECK (simulation_count IS NULL OR simulation_count > 0)
);
CREATE INDEX ix_risk_runs_portfolio_date ON risk_runs(portfolio_id, created_at DESC);

CREATE TABLE risk_run_positions (
    risk_run_id UUID NOT NULL REFERENCES risk_runs(risk_run_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    quantity NUMERIC(28,10),
    market_value NUMERIC(30,10),
    portfolio_weight NUMERIC(18,10) NOT NULL,
    currency_code CHAR(3) REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    source_portfolio_position_id UUID REFERENCES portfolio_positions(portfolio_position_id) ON DELETE SET NULL,
    PRIMARY KEY (risk_run_id, instrument_id)
);
CREATE TABLE stress_scenarios (
    stress_scenario_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    scenario_name VARCHAR(180) NOT NULL,
    scenario_description TEXT,
    scenario_type VARCHAR(30) NOT NULL CHECK (scenario_type IN ('historical_replay','factor_shock','custom','macro')),
    shocks JSONB NOT NULL,
    is_system_scenario BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, scenario_name)
);

CREATE TABLE risk_stress_results (
    risk_run_id UUID NOT NULL REFERENCES risk_runs(risk_run_id) ON DELETE CASCADE,
    stress_scenario_id UUID NOT NULL REFERENCES stress_scenarios(stress_scenario_id) ON DELETE RESTRICT,
    pnl_amount NUMERIC(30,10),
    pnl_percent NUMERIC(18,10),
    stressed_portfolio_value NUMERIC(30,10),
    result_detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    scenario_definition_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitation TEXT,
    PRIMARY KEY (risk_run_id, stress_scenario_id)
);
INSERT INTO risk_model_versions(model_key,version_number,methodology,implementation_version,formula_definitions)
VALUES ('demo_close_stress',1,'historical','close-stress-v1','{"shock":"position value * shock percent / 100","cash":"unchanged"}');
INSERT INTO permissions(permission_key,description) VALUES
('risk.run','Evaluate own synthetic holdings'),('risk.read','Read own risk runs')
ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('risk.run','risk.read') ON CONFLICT DO NOTHING;
COMMIT;
