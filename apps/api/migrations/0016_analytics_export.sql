BEGIN;
INSERT INTO permissions(permission_key,description)
VALUES ('portfolio-analytics.export','Download own synthetic portfolio analytics as CSV')
ON CONFLICT (permission_key) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key='portfolio-analytics.export'
ON CONFLICT DO NOTHING;
COMMIT;
