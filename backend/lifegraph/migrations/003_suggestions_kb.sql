-- v0.4: подсказки ИИ и библиотека знаний

CREATE TABLE ai_suggestions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    t        INTEGER NOT NULL,
    key      TEXT NOT NULL,                 -- отпечаток заголовка: чтобы не предлагать одно и то же
    title    TEXT NOT NULL,
    reason   TEXT NOT NULL DEFAULT '',      -- основание: цифра аналитики, запись дневника
    source   TEXT NOT NULL DEFAULT 'data',  -- data | library | web | general
    src      TEXT NOT NULL DEFAULT '{}',    -- откуда совет: {title, locator, chunk} или {title, url}
    commands TEXT NOT NULL DEFAULT '[]',
    status   TEXT NOT NULL DEFAULT 'new',   -- new | accepted | rejected | snoozed
    until    TEXT,                          -- для «позже»: дата возврата
    decided  INTEGER
);
CREATE INDEX ix_ai_suggestions_status ON ai_suggestions(status);

CREATE TABLE kb_docs (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    t      INTEGER NOT NULL,
    title  TEXT NOT NULL,
    file   TEXT NOT NULL,
    chars  INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE kb_chunks (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id  INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
    idx     INTEGER NOT NULL,
    locator TEXT NOT NULL DEFAULT '',       -- «стр. 12» или «фрагмент 5»
    text    TEXT NOT NULL
);
CREATE INDEX ix_kb_chunks_doc ON kb_chunks(doc_id);
