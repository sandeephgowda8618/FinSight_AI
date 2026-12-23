BEGIN;
CREATE TABLE notification_preferences (
    notification_preference_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    notification_type VARCHAR(80) NOT NULL,
    channel VARCHAR(30) NOT NULL CHECK (channel IN ('in_app','email','webhook')),
    enabled BOOLEAN NOT NULL DEFAULT true,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (user_id, notification_type, channel)
);
CREATE TABLE report_data_snapshots (
    report_id UUID NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    data_snapshot_id UUID NOT NULL REFERENCES data_snapshots(data_snapshot_id) ON DELETE RESTRICT,
    usage_purpose VARCHAR(80) NOT NULL DEFAULT 'analysis_input',
    PRIMARY KEY (report_id, data_snapshot_id)
);

-- Retain delivery history while respecting opt-outs at creation.
CREATE FUNCTION apply_in_app_preferences() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM notification_preferences
        WHERE user_id=NEW.user_id AND notification_type=NEW.notification_type
        AND channel='in_app' AND NOT enabled) THEN
        NEW.delivery_status := 'suppressed';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER respect_in_app_preferences BEFORE INSERT ON notifications
FOR EACH ROW WHEN (NEW.notification_type IN ('screen_match','paper_signal'))
EXECUTE FUNCTION apply_in_app_preferences();
INSERT INTO report_data_snapshots(report_id,data_snapshot_id)
SELECT DISTINCT r.report_id,s.data_snapshot_id FROM reports r
CROSS JOIN LATERAL jsonb_array_elements(r.report_content->'sections') item
JOIN data_snapshots s ON s.data_snapshot_id::text=item->'calculation'->>'snapshot_id'
WHERE r.report_type='company_research' ON CONFLICT DO NOTHING;
COMMIT;
