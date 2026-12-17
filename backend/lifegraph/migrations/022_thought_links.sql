-- Global semantic links between independent inbox thoughts.
CREATE TABLE thought_links (
    id TEXT PRIMARY KEY,
    source_thought_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    target_thought_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (
        kind IN ('develops', 'explains', 'supports', 'contradicts', 'associates', 'generates')
    ),
    note TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    CHECK (source_thought_id <> target_thought_id)
);
CREATE UNIQUE INDEX ux_thought_links_pair_kind
    ON thought_links(source_thought_id, target_thought_id, kind);
CREATE INDEX ix_thought_links_source ON thought_links(source_thought_id);
CREATE INDEX ix_thought_links_target ON thought_links(target_thought_id);
