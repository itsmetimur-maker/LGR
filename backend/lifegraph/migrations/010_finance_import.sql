-- Original import rows are retained even if the derived ledger operation is edited or deleted.
ALTER TABLE finance_accounts ADD COLUMN opening_verified INTEGER NOT NULL DEFAULT 1 CHECK(opening_verified IN (0,1));
CREATE TABLE finance_import_rows (
 id TEXT PRIMARY KEY NOT NULL,
 source TEXT NOT NULL,
 row_number INTEGER NOT NULL CHECK(row_number>0),
 raw TEXT NOT NULL,
 operation_id TEXT,
 reason TEXT NOT NULL DEFAULT '',
 UNIQUE(source,row_number)
);
