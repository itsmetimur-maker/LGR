-- The order of Overview blocks is a device-local UI preference.
-- Keep it in data/device.json and remove it from the shared app settings row.
-- Preserve the prior suppression state (cloud checkpoints carry value '1').
CREATE TEMP TABLE lgr_migration_019_state AS
SELECT value AS suppress_events
FROM sync_local_meta
WHERE key='suppress_events';

INSERT OR IGNORE INTO sync_local_meta(key, value)
VALUES ('suppress_events', '0');

UPDATE sync_local_meta
SET value='1'
WHERE key='suppress_events';

UPDATE settings
SET value=json_remove(value, '$.overviewLayout')
WHERE key='app'
  AND json_valid(value)
  AND json_type(value, '$.overviewLayout') IS NOT NULL;

UPDATE sync_local_meta
SET value=COALESCE(
    (SELECT suppress_events FROM lgr_migration_019_state LIMIT 1),
    '0'
)
WHERE key='suppress_events';

DROP TABLE lgr_migration_019_state;
