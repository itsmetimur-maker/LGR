-- Local-only journal for the next incremental sync protocol.
-- These tables are never included in shared checkpoints or event payloads.

CREATE TABLE sync_v2_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT INTO sync_v2_meta(key,value) VALUES
    ('next_sequence','1'),
    ('active_txid',''),
    ('suppress_events','0'),
    ('tracking_enabled','0');

CREATE TABLE sync_v2_transactions (
    txid TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence>0),
    created_utc TEXT NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0 CHECK(event_count>=0),
    exported INTEGER NOT NULL DEFAULT 0 CHECK(exported IN (0,1)),
    UNIQUE(device_id,sequence)
);
CREATE INDEX sync_v2_transactions_pending
    ON sync_v2_transactions(exported,sequence);

CREATE TABLE sync_v2_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    txid TEXT NOT NULL REFERENCES sync_v2_transactions(txid) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK(ordinal>=0),
    table_name TEXT NOT NULL,
    pk_json TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('insert','update','delete')),
    before_json TEXT,
    after_json TEXT,
    UNIQUE(txid,ordinal)
);
CREATE INDEX sync_v2_changes_txid ON sync_v2_changes(txid,ordinal);

CREATE TABLE sync_v2_applied (
    device_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence>0),
    transaction_id TEXT NOT NULL,
    event_hash TEXT NOT NULL,
    applied_utc TEXT NOT NULL,
    PRIMARY KEY(device_id,sequence)
);

CREATE TABLE sync_v2_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    transaction_id TEXT NOT NULL,
    table_name TEXT NOT NULL,
    pk_json TEXT NOT NULL,
    local_json TEXT,
    remote_before_json TEXT,
    remote_after_json TEXT,
    detected_utc TEXT NOT NULL,
    resolution_json TEXT,
    resolved_utc TEXT
);

CREATE TABLE sync_v2_receipts (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
