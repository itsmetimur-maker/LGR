-- Исходная структура базы LifeGraph (модель данных ТЗ, раздел 2)

CREATE TABLE nodes (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,              -- sphere | goal | action | habit | skill | metric | barrier | resource
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '[]', -- JSON-массив строк
    importance  INTEGER,                    -- 1..5, задаёт пользователь
    status      TEXT,                       -- idea | active | paused | done | dropped
    archived    INTEGER NOT NULL DEFAULT 0, -- мягкое удаление
    created     INTEGER,                    -- мс с 1970
    updated     INTEGER,
    pos_x       REAL,
    pos_y       REAL,
    props       TEXT NOT NULL DEFAULT '{}'  -- поля конкретного типа (срок, критерий, расписание…), JSON
);
CREATE INDEX ix_nodes_type ON nodes(type);

CREATE TABLE edges (
    id      TEXT PRIMARY KEY,
    source  TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    target  TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    type    TEXT NOT NULL,                  -- part | influences | requires | measures | uses
    weight  REAL NOT NULL DEFAULT 1,
    comment TEXT NOT NULL DEFAULT '',
    origin  TEXT NOT NULL DEFAULT 'user',   -- user | ai
    created INTEGER
);
CREATE INDEX ix_edges_source ON edges(source);
CREATE INDEX ix_edges_target ON edges(target);

CREATE TABLE checks (
    date    TEXT NOT NULL,                  -- YYYY-MM-DD
    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    result  TEXT NOT NULL,                  -- done | partial | skip
    t       INTEGER,
    PRIMARY KEY (date, node_id)
);
CREATE INDEX ix_checks_node ON checks(node_id);

CREATE TABLE metric_values (
    metric_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    date      TEXT NOT NULL,
    value     REAL NOT NULL,
    PRIMARY KEY (metric_id, date)
);

CREATE TABLE journal (
    date TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    t    INTEGER
);

CREATE TABLE reviews (
    week TEXT PRIMARY KEY,
    data TEXT NOT NULL
);

CREATE TABLE change_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    t      INTEGER NOT NULL,
    label  TEXT NOT NULL,
    ids    TEXT NOT NULL DEFAULT '[]',
    origin TEXT NOT NULL DEFAULT 'user'
);
CREATE INDEX ix_change_log_t ON change_log(t);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
