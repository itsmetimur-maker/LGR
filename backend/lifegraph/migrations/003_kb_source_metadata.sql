-- v0.4: библиотека внешних источников с явным происхождением и библиографией
-- Таблицы создаются здесь, чтобы новая установка и обновление старой базы имели одну схему.
CREATE TABLE IF NOT EXISTS kb_docs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    t           INTEGER NOT NULL,
    title       TEXT NOT NULL,
    file        TEXT NOT NULL,
    chars       INTEGER NOT NULL DEFAULT 0,
    chunks      INTEGER NOT NULL DEFAULT 0,
    source_type TEXT NOT NULL DEFAULT 'document',
    author      TEXT NOT NULL DEFAULT '',
    year        TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    notes       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id  INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
    idx     INTEGER NOT NULL,
    locator TEXT NOT NULL DEFAULT '',
    text    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_kb_chunks_doc ON kb_chunks(doc_id);
