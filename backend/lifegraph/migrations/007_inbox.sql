-- Независимый Inbox: свободные заметки без обязательной классификации.
CREATE TABLE inbox (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    t INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX ix_inbox_t ON inbox(t);
