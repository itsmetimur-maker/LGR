-- Income entries no longer require a category. Expenses still do; transfers
-- continue to require a distinct destination account and forbid categories.
-- Rebuild the table because SQLite cannot alter an existing CHECK constraint.
CREATE TABLE finance_operations_new (
    id TEXT PRIMARY KEY NOT NULL,
    date TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('income','expense','transfer')),
    amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount BETWEEN 1 AND 1000000000000),
    account_id TEXT NOT NULL REFERENCES finance_accounts(id) ON DELETE RESTRICT,
    target_id TEXT REFERENCES finance_accounts(id) ON DELETE RESTRICT,
    category_id TEXT REFERENCES finance_categories(id) ON DELETE RESTRICT,
    note TEXT NOT NULL DEFAULT '' CHECK(length(note)<=2000),
    node_id TEXT REFERENCES nodes(id) ON DELETE SET NULL,
    revision TEXT NOT NULL,
    sequence INTEGER NOT NULL DEFAULT 0
        CHECK(typeof(sequence)='integer' AND sequence>=0),
    CHECK(
        (kind='transfer' AND target_id IS NOT NULL
            AND target_id<>account_id AND category_id IS NULL)
        OR (kind='expense' AND target_id IS NULL AND category_id IS NOT NULL)
        OR (kind='income' AND target_id IS NULL)
    )
);

INSERT INTO finance_operations_new (
    id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence
)
SELECT
    id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence
FROM finance_operations;

DROP TABLE finance_operations;
ALTER TABLE finance_operations_new RENAME TO finance_operations;

CREATE INDEX finance_operations_date ON finance_operations(date);
CREATE INDEX finance_operations_account ON finance_operations(account_id);
