-- Keep account visibility separate from archival. Hidden accounts remain
-- available to historical operations, balances, and account selectors.
ALTER TABLE finance_accounts
    ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0
    CHECK (hidden IN (0, 1));
