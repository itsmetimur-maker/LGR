-- v0.3: типы и теги записей журнала, память ИИ, очередь «сделать дома»

ALTER TABLE journal ADD COLUMN type TEXT NOT NULL DEFAULT 'entry';  -- entry | thought | reflection | goal | idea | error | insight | plan | eval
ALTER TABLE journal ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';     -- JSON-массив строк

-- История разговоров с ИИ (память хранится в базе, а не в модели)
CREATE TABLE ai_messages (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    t       INTEGER NOT NULL,
    conv    TEXT NOT NULL DEFAULT 'main',
    role    TEXT NOT NULL,          -- user | assistant
    mode    TEXT NOT NULL,          -- assistant | journal | review
    content TEXT NOT NULL,
    meta    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_ai_messages_t ON ai_messages(t);

-- Сжатые конспекты (недели журнала и т.п.)
CREATE TABLE ai_summaries (
    key    TEXT PRIMARY KEY,        -- например week:2026-11-02
    t      INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT '', -- отпечаток исходных данных: если изменились — конспект пересоздаётся
    text   TEXT NOT NULL
);

-- Векторы для поиска по смыслу
CREATE TABLE ai_embeddings (
    kind  TEXT NOT NULL,            -- journal | node
    ref   TEXT NOT NULL,            -- дата записи или id узла
    model TEXT NOT NULL,
    hash  TEXT NOT NULL,            -- отпечаток текста
    vec   BLOB NOT NULL,            -- float32
    PRIMARY KEY (kind, ref)
);

-- Очередь запросов «сделать дома» (с компьютера без ИИ)
CREATE TABLE ai_queue (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    t      INTEGER NOT NULL,
    mode   TEXT NOT NULL,
    text   TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | done | error
    result TEXT NOT NULL DEFAULT ''
);
