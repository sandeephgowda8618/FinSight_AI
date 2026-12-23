BEGIN;
CREATE TABLE portfolios (
    portfolio_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    portfolio_name VARCHAR(180) NOT NULL,
    portfolio_type VARCHAR(20) NOT NULL DEFAULT 'manual'
        CHECK (portfolio_type IN ('manual','imported','paper')),
    base_currency CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    benchmark_instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE SET NULL,
    data_source_label VARCHAR(160),
    portfolio_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (portfolio_status IN ('active','archived','read_only')),
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, portfolio_name)
);
CREATE TABLE portfolio_snapshots (
    portfolio_snapshot_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    portfolio_id UUID NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    as_of_at TIMESTAMPTZ NOT NULL,
    total_market_value NUMERIC(30,10),
    cash_value NUMERIC(30,10),
    total_equity_value NUMERIC(30,10),
    realized_pnl NUMERIC(30,10),
    unrealized_pnl NUMERIC(30,10),
    base_currency CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    valuation_status VARCHAR(20) NOT NULL DEFAULT 'complete'
        CHECK (valuation_status IN ('complete','partial','unavailable')),
    limitation_detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (portfolio_id, as_of_at, data_snapshot_id)
);
CREATE TABLE portfolio_positions (
    portfolio_position_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    portfolio_snapshot_id UUID NOT NULL REFERENCES portfolio_snapshots(portfolio_snapshot_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    quantity NUMERIC(28,10) NOT NULL,
    average_cost NUMERIC(24,10),
    market_price NUMERIC(24,10),
    market_value NUMERIC(30,10),
    cost_basis NUMERIC(30,10),
    realized_pnl NUMERIC(30,10),
    unrealized_pnl NUMERIC(30,10),
    portfolio_weight NUMERIC(18,10),
    currency_code CHAR(3) REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    valuation_source VARCHAR(30) NOT NULL DEFAULT 'market_data',
    UNIQUE (portfolio_snapshot_id, instrument_id)
);

INSERT INTO permissions(permission_key,description) VALUES
('portfolios.read','View personal portfolio snapshots'),
('portfolios.write','Save personal portfolio snapshots')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('portfolios.read','portfolios.write')
ON CONFLICT DO NOTHING;
COMMIT;
