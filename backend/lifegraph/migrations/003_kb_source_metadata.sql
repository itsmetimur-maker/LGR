-- v0.4: явное происхождение и библиографические метаданные внешних источников
-- CREATE IF NOT EXISTS сохраняет совместимость с базами, где библиотека уже была создана.
CREATE TABLE IF NOT EXISTS kb_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    t INTEGER NOT NULL,
    title TEXT NOT NULL,
    file TEXT NOT NULL,
    chars INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kb_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    locator TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_kb_chunks_doc ON kb_chunks(doc_id);

-- Отдельная таблица, чтобы миграция не меняла существующую структуру kb_docs.
CREATE TABLE IF NOT EXISTS kb_source_metadata (
    doc_id INTEGER PRIMARY KEY REFERENCES kb_docs(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL DEFAULT 'document',
    author TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
