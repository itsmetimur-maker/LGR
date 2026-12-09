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

-- Normalize the serialized row so filtered historical event images compare
-- byte-for-byte with the migrated shared settings value.
UPDATE settings
SET value=json(value)
WHERE key='app' AND json_valid(value);

UPDATE sync_local_meta
SET value='0'
WHERE key='suppress_events';
