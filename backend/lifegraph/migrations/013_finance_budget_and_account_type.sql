-- Finance plugin: account purpose and monthly category budgets.
ALTER TABLE finance_accounts
    ADD COLUMN account_type TEXT NOT NULL DEFAULT 'bank'
    CHECK(account_type IN ('cash','bank','deposit','investment','property','other'));

CREATE TABLE finance_budgets (
    id TEXT PRIMARY KEY NOT NULL,
    period TEXT NOT NULL CHECK(length(period)=7 AND period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    category_id TEXT NOT NULL REFERENCES finance_categories(id) ON DELETE RESTRICT,
    amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount BETWEEN 1 AND 1000000000000),
    revision TEXT NOT NULL,
    UNIQUE(period,category_id)
);
