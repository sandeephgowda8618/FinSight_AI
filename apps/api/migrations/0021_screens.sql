BEGIN;
CREATE TABLE saved_screens (
    saved_screen_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    screen_name VARCHAR(180) NOT NULL,
    description TEXT,
    market_code VARCHAR(20) NOT NULL DEFAULT 'US',
    rule_definition JSONB NOT NULL,
    version_number INTEGER NOT NULL DEFAULT 1 CHECK (version_number > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, screen_name)
);

CREATE TABLE screen_runs (
    screen_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    saved_screen_id UUID NOT NULL REFERENCES saved_screens(saved_screen_id) ON DELETE RESTRICT,
    execution_run_id UUID NOT NULL UNIQUE REFERENCES execution_runs(execution_run_id) ON DELETE RESTRICT,
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    run_parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_count INTEGER NOT NULL DEFAULT 0 CHECK (result_count >= 0),
    status VARCHAR(20) NOT NULL CHECK (status IN ('queued','running','completed','partial','failed','insufficient_data')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE screen_results (
    screen_run_id UUID NOT NULL REFERENCES screen_runs(screen_run_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    result_rank INTEGER,
    matched_conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (screen_run_id, instrument_id)
);

CREATE TABLE signals (
    signal_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    strategy_version_id UUID REFERENCES strategy_versions(strategy_version_id) ON DELETE SET NULL,
    screen_run_id UUID REFERENCES screen_runs(screen_run_id) ON DELETE SET NULL,
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    signal_type VARCHAR(40) NOT NULL,
    direction VARCHAR(20) CHECK (direction IN ('bullish','bearish','neutral','long','short','exit')),
    explanation TEXT,
    triggering_rule JSONB NOT NULL,
    observed_inputs JSONB NOT NULL DEFAULT '{}'::jsonb,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    current_status VARCHAR(24) NOT NULL DEFAULT 'new'
        CHECK (current_status IN ('new','active','acknowledged','expired','invalidated','closed'))
);

CREATE TABLE signal_observations (
    signal_observation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    signal_id UUID NOT NULL REFERENCES signals(signal_id) ON DELETE CASCADE,
    metric_key VARCHAR(100) NOT NULL,
    numeric_value NUMERIC(30,12),
    text_value TEXT,
    unit VARCHAR(40),
    source_price_bar_id UUID REFERENCES price_bars(price_bar_id) ON DELETE SET NULL,
    source_financial_fact_id UUID REFERENCES financial_facts(financial_fact_id) ON DELETE SET NULL,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    observation_detail JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE signal_status_history (
    signal_status_history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    signal_id UUID NOT NULL REFERENCES signals(signal_id) ON DELETE CASCADE,
    previous_status VARCHAR(24),
    new_status VARCHAR(24) NOT NULL,
    changed_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    reason TEXT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_personal_screen_history ON screen_runs(saved_screen_id,created_at DESC);
CREATE INDEX ix_signal_workspace_time ON signals(workspace_id,generated_at DESC);
CREATE UNIQUE INDEX uq_screen_signal ON signals(screen_run_id,instrument_id) WHERE screen_run_id IS NOT NULL;
CREATE UNIQUE INDEX uq_strategy_demo_signal ON signals(strategy_version_id,data_snapshot_id,instrument_id)
WHERE signal_type='demo_sma';
INSERT INTO permissions(permission_key,description) VALUES
('screens.read','View private screens'),('screens.write','Manage private screens'),
('screens.run','Run private screens'),('signals.read','Review private signals'),
('signals.run','Generate research signals') ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('screens.read','screens.write','screens.run','signals.read','signals.run')
ON CONFLICT DO NOTHING;
COMMIT;
