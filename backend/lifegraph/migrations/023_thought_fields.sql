-- Named thought workspaces (Поля мыслей) and optional membership of inbox thoughts.
CREATE TABLE thought_fields (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 120),
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL CHECK (updated >= created)
);

ALTER TABLE inbox
    ADD COLUMN thought_field_id TEXT
    REFERENCES thought_fields(id) ON DELETE SET NULL;

CREATE INDEX ix_inbox_thought_field
    ON inbox(thought_field_id);
