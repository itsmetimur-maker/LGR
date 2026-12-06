-- v0.5: локальный журнал транзакционных изменений для инкрементальной синхронизации.
-- Эти таблицы являются состоянием конкретного устройства и не входят в cloud payload.
CREATE TABLE sync_local_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE sync_events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name  TEXT NOT NULL,
    pk_json     TEXT NOT NULL,
    before_json TEXT,
    after_json  TEXT,
    created     INTEGER NOT NULL
);
CREATE INDEX ix_sync_events_created ON sync_events(created);

CREATE TABLE sync_applied (
    actor      TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    event_hash TEXT NOT NULL,
    PRIMARY KEY (actor, seq)
);
