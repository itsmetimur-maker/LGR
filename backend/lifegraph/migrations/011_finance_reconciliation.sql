-- Actual account balance, independently of historical ledger completeness.
CREATE TABLE finance_reconciliations (
    id TEXT PRIMARY KEY NOT NULL REFERENCES finance_accounts(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount BETWEEN -1000000000000 AND 1000000000000),
    included_ids TEXT NOT NULL,
    revision TEXT NOT NULL
);
