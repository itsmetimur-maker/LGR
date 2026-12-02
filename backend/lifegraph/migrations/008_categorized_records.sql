-- Categorized personal records, retaining legacy Inbox IDs and timestamps.
ALTER TABLE inbox ADD COLUMN date TEXT;
ALTER TABLE inbox ADD COLUMN type TEXT;
CREATE TABLE inbox_nodes (
    inbox_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    PRIMARY KEY (inbox_id,node_id)
);
CREATE INDEX ix_inbox_nodes_node ON inbox_nodes(node_id);
CREATE INDEX ix_inbox_date ON inbox(date);
