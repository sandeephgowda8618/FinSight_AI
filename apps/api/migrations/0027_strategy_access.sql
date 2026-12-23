BEGIN;
INSERT INTO permissions(permission_key,description) VALUES
 ('strategies.read','Inspect own synthetic strategy versions'),
 ('strategies.write','Publish personal simulation settings'),
 ('strategies.run','Evaluate personal synthetic strategies')
ON CONFLICT DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
SELECT role_id,permission_id FROM roles CROSS JOIN permissions
WHERE scope='workspace' AND role_key IN ('workspace_admin','operator','standard_user')
AND permission_key IN ('strategies.read','strategies.write','strategies.run')
ON CONFLICT DO NOTHING;
CREATE UNIQUE INDEX uq_strategy_monitor ON workflow_versions ((execution_policy->>'strategy_version_id'))
 WHERE execution_policy ? 'strategy_version_id';
COMMIT;
