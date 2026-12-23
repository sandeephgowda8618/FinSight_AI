BEGIN;
CREATE TABLE service_health_checks (
    service_health_check_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    service_key VARCHAR(120) NOT NULL,
    service_instance VARCHAR(240),
    status VARCHAR(24) NOT NULL CHECK (status IN ('healthy','degraded','unavailable','unknown')),
    latency_ms BIGINT CHECK (latency_ms IS NULL OR latency_ms >= 0),
    details_redacted JSONB NOT NULL DEFAULT '{}'::jsonb,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_service_health_time ON service_health_checks(service_key, checked_at DESC);
COMMIT;
