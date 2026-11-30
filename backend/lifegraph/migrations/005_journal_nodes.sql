-- Явная тематическая связь записи дня с существующим элементом графа.
-- Удаление связи или элемента не удаляет исходную запись.
CREATE TABLE journal_nodes (
    date TEXT NOT NULL REFERENCES journal(date) ON DELETE CASCADE,
    node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    PRIMARY KEY (date, node_id)
);
CREATE INDEX journal_nodes_node_date_idx ON journal_nodes(node_id, date);
