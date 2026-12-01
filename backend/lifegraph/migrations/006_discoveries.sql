-- Самостоятельные короткие записи о приобретённых знаниях и наблюдениях.
CREATE TABLE discoveries (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    application TEXT NOT NULL DEFAULT '',
    t INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX ix_discoveries_date ON discoveries(date);
CREATE TABLE discovery_nodes (
    discovery_id TEXT NOT NULL REFERENCES discoveries(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    PRIMARY KEY (discovery_id, node_id)
);
CREATE INDEX ix_discovery_nodes_node ON discovery_nodes(node_id);
