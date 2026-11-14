-- v0.4: явное происхождение внешних источников.
-- Номер 004 выбран намеренно: миграция 003_suggestions_kb.sql уже создаёт kb_docs/kb_chunks.
-- Также IF NOT EXISTS восстанавливает таблицу подсказок для БД, где прежняя
-- конфликтующая миграция 003 успела установить user_version=3 до сбоя второй 003.
CREATE TABLE IF NOT EXISTS ai_suggestions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    t        INTEGER NOT NULL,
    key      TEXT NOT NULL,
    title    TEXT NOT NULL,
    reason   TEXT NOT NULL DEFAULT '',
    source   TEXT NOT NULL DEFAULT 'data',
    src      TEXT NOT NULL DEFAULT '{}',
    commands TEXT NOT NULL DEFAULT '[]',
    status   TEXT NOT NULL DEFAULT 'new',
    until    TEXT,
    decided  INTEGER
);
CREATE INDEX IF NOT EXISTS ix_ai_suggestions_status ON ai_suggestions(status);

CREATE TABLE IF NOT EXISTS kb_source_metadata (
    doc_id INTEGER PRIMARY KEY REFERENCES kb_docs(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL DEFAULT 'document',
    author TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
