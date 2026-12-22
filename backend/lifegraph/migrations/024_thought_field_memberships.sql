-- Many-to-many membership: a thought may be present in several Thought Fields.
-- Preserve the old single-field assignment, then retire the legacy scalar value.
CREATE TABLE IF NOT EXISTS thought_field_memberships (
    thought_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    field_id TEXT NOT NULL REFERENCES thought_fields(id) ON DELETE CASCADE,
    PRIMARY KEY (thought_id, field_id)
);

CREATE INDEX IF NOT EXISTS ix_thought_field_memberships_field
    ON thought_field_memberships(field_id);

INSERT OR IGNORE INTO thought_field_memberships (thought_id, field_id)
SELECT id, thought_field_id
FROM inbox
WHERE thought_field_id IS NOT NULL;

UPDATE inbox
SET thought_field_id = NULL
WHERE thought_field_id IS NOT NULL;
