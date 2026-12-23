BEGIN;
CREATE TABLE portfolio_transactions (
    portfolio_transaction_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    portfolio_id UUID NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
    instrument_id UUID REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    data_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    transaction_type VARCHAR(24) NOT NULL
        CHECK (transaction_type IN ('buy','sell','dividend','deposit','withdrawal','fee','split','transfer','other')),
    transaction_time TIMESTAMPTZ NOT NULL,
    settlement_date DATE,
    quantity NUMERIC(28,10),
    unit_price NUMERIC(24,10),
    gross_amount NUMERIC(28,10),
    fees NUMERIC(24,10) NOT NULL DEFAULT 0 CHECK (fees >= 0),
    currency_code CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    external_transaction_id VARCHAR(200),
    notes TEXT,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (portfolio_id, external_transaction_id)
);
CREATE INDEX ix_portfolio_history ON portfolio_transactions(portfolio_id,transaction_time,created_at);
INSERT INTO permissions(permission_key,description) VALUES
('portfolios.transactions.write','Record personal historical portfolio events'),
('portfolio-analytics.read','Read personal historical performance')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('portfolios.transactions.write','portfolio-analytics.read')
ON CONFLICT DO NOTHING;
COMMIT;
