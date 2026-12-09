-- The order of Overview blocks is a device-local UI preference.
-- Keep it in data/device.json and remove it from the shared app settings row.
UPDATE sync_local_meta
SET value='1'
WHERE key='suppress_events';

UPDATE settings
SET value=json_remove(value, '$.overviewLayout')
WHERE key='app'
  AND json_valid(value)
  AND json_type(value, '$.overviewLayout') IS NOT NULL;

UPDATE sync_local_meta
SET value='0'
WHERE key='suppress_events';
