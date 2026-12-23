BEGIN;
CREATE TABLE user_preferences (
    user_id UUID PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    theme VARCHAR(20) NOT NULL DEFAULT 'system' CHECK (theme IN ('light','dark','system')),
    language_code VARCHAR(12) NOT NULL DEFAULT 'en',
    timezone_name VARCHAR(80) NOT NULL DEFAULT 'Asia/Kolkata',
    default_market VARCHAR(20) NOT NULL DEFAULT 'US',
    base_currency CHAR(3) NOT NULL DEFAULT 'USD',
    preferred_benchmark_instrument_id UUID,
    preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMIT;
