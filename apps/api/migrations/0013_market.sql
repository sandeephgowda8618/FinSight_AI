BEGIN;
CREATE TABLE currencies (
    currency_code CHAR(3) PRIMARY KEY,
    currency_name VARCHAR(80) NOT NULL,
    minor_unit SMALLINT NOT NULL DEFAULT 2 CHECK (minor_unit BETWEEN 0 AND 4)
);
CREATE TABLE exchanges (
    exchange_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    mic_code VARCHAR(12) UNIQUE,
    exchange_code VARCHAR(30) NOT NULL UNIQUE,
    exchange_name VARCHAR(160) NOT NULL,
    country_code CHAR(2),
    timezone_name VARCHAR(80) NOT NULL,
    currency_code CHAR(3) REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE companies (
    company_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    legal_name VARCHAR(240) NOT NULL,
    display_name VARCHAR(240),
    country_code CHAR(2),
    cik VARCHAR(20),
    lei VARCHAR(20),
    website_url TEXT,
    incorporation_date DATE,
    company_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (company_status IN ('active','inactive','delisted','unknown')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE instruments (
    instrument_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID REFERENCES companies(company_id) ON DELETE SET NULL,
    exchange_id UUID REFERENCES exchanges(exchange_id) ON DELETE RESTRICT,
    symbol VARCHAR(40) NOT NULL,
    instrument_name VARCHAR(240) NOT NULL,
    instrument_type VARCHAR(30) NOT NULL
        CHECK (instrument_type IN ('equity','etf','index','fund','adr','future','option','fx','other')),
    currency_code CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    isin VARCHAR(20),
    figi VARCHAR(24),
    listing_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (listing_status IN ('active','inactive','delisted','suspended','unknown')),
    valid_from DATE,
    valid_to DATE,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);
CREATE TABLE source_registry (
    source_registry_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_key VARCHAR(160) NOT NULL UNIQUE,
    source_type VARCHAR(30) NOT NULL
        CHECK (source_type IN ('market_data','filing','news','research','user_upload','internal','other')),
    display_name VARCHAR(200) NOT NULL,
    publisher VARCHAR(200),
    base_url TEXT,
    licence_status VARCHAR(30) NOT NULL DEFAULT 'unknown'
        CHECK (licence_status IN ('approved','restricted','research_only','unknown','revoked')),
    licence_url TEXT,
    permitted_usage JSONB NOT NULL DEFAULT '{}'::jsonb,
    attribution_text TEXT,
    terms_reviewed_at TIMESTAMPTZ,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE market_data_providers (
    market_data_provider_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_registry_id UUID NOT NULL REFERENCES source_registry(source_registry_id) ON DELETE RESTRICT,
    provider_key VARCHAR(100) NOT NULL UNIQUE,
    display_name VARCHAR(160) NOT NULL,
    supported_regions TEXT[] NOT NULL DEFAULT '{}',
    data_delay_type VARCHAR(20) NOT NULL DEFAULT 'end_of_day'
        CHECK (data_delay_type IN ('real_time','delayed','end_of_day','historical_only','demo')),
    adapter_name VARCHAR(120) NOT NULL,
    rate_limit_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    provider_status VARCHAR(20) NOT NULL DEFAULT 'configured'
        CHECK (provider_status IN ('configured','healthy','degraded','unavailable','disabled')),
    last_health_check_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE data_snapshots (
    data_snapshot_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(workspace_id) ON DELETE SET NULL,
    market_data_provider_id UUID REFERENCES market_data_providers(market_data_provider_id) ON DELETE SET NULL,
    source_registry_id UUID REFERENCES source_registry(source_registry_id) ON DELETE SET NULL,
    parent_snapshot_id UUID REFERENCES data_snapshots(data_snapshot_id) ON DELETE SET NULL,
    dataset_type VARCHAR(60) NOT NULL,
    snapshot_key VARCHAR(240),
    data_mode VARCHAR(24) NOT NULL
        CHECK (data_mode IN ('real_time','delayed','end_of_day','historical','demo','user_upload','derived','cached_copy')),
    freshness_status VARCHAR(20) NOT NULL DEFAULT 'unknown'
        CHECK (freshness_status IN ('fresh','cached','stale','demo','unknown')),
    snapshot_status VARCHAR(20) NOT NULL DEFAULT 'building'
        CHECK (snapshot_status IN ('building','validated','current','stale','failed','superseded','retained')),
    as_of_at TIMESTAMPTZ,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    coverage_start_at TIMESTAMPTZ,
    coverage_end_at TIMESTAMPTZ,
    source_version VARCHAR(160),
    content_hash CHAR(64),
    record_count BIGINT CHECK (record_count IS NULL OR record_count >= 0),
    quality_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by_user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    CHECK (coverage_end_at IS NULL OR coverage_start_at IS NULL OR coverage_end_at >= coverage_start_at)
);
CREATE TABLE price_bars (
    price_bar_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE RESTRICT,
    interval_code VARCHAR(20) NOT NULL DEFAULT '1d',
    bar_time TIMESTAMPTZ NOT NULL,
    open_price NUMERIC(24,10) NOT NULL CHECK (open_price > 0),
    high_price NUMERIC(24,10) NOT NULL CHECK (high_price > 0),
    low_price NUMERIC(24,10) NOT NULL CHECK (low_price > 0),
    close_price NUMERIC(24,10) NOT NULL CHECK (close_price > 0),
    volume NUMERIC(30,6) CHECK (volume IS NULL OR volume >= 0),
    currency_code CHAR(3) NOT NULL REFERENCES currencies(currency_code) ON DELETE RESTRICT,
    adjustment_type VARCHAR(24) NOT NULL DEFAULT 'raw'
        CHECK (adjustment_type IN ('raw','split_adjusted','dividend_adjusted','total_return')),
    source_observed_at TIMESTAMPTZ,
    valid_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    valid_to TIMESTAMPTZ,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_at TIMESTAMPTZ,
    quality_status VARCHAR(20) NOT NULL DEFAULT 'valid' CHECK (quality_status IN ('valid','warning','invalid')),
    UNIQUE (data_snapshot_id, instrument_id, interval_code, bar_time, adjustment_type),
    CHECK (high_price >= low_price),
    CHECK (high_price >= GREATEST(open_price, close_price)),
    CHECK (low_price <= LEAST(open_price, close_price)),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
CREATE TABLE watchlists (
    watchlist_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    watchlist_name VARCHAR(160) NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    display_preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, owner_user_id, watchlist_name)
);
CREATE TABLE watchlist_items (
    watchlist_id UUID NOT NULL REFERENCES watchlists(watchlist_id) ON DELETE CASCADE,
    instrument_id UUID NOT NULL REFERENCES instruments(instrument_id) ON DELETE CASCADE,
    display_order INTEGER NOT NULL DEFAULT 0,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    note TEXT,
    PRIMARY KEY (watchlist_id, instrument_id)
);

CREATE UNIQUE INDEX uq_instruments_exchange_symbol_active ON instruments(exchange_id, upper(symbol))
    WHERE listing_status = 'active';
CREATE UNIQUE INDEX uq_market_fixture ON data_snapshots(source_registry_id,content_hash)
    WHERE data_mode='demo' AND workspace_id IS NULL;
CREATE INDEX ix_market_daily ON price_bars(instrument_id,bar_time DESC);
INSERT INTO permissions(permission_key,description) VALUES
('market.read','Read supported market instruments'),
('watchlists.read','View personal watchlists'),
('watchlists.write','Manage personal watchlists')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('market.read','watchlists.read','watchlists.write')
ON CONFLICT DO NOTHING;
COMMIT;
