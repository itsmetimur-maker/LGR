-- Finance module: integer kopecks, separate from graph and AI context.
CREATE TABLE finance_accounts (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 120),
    opening INTEGER NOT NULL CHECK(typeof(opening)='integer' AND opening BETWEEN -1000000000000 AND 1000000000000),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
    revision TEXT NOT NULL
);
CREATE TABLE finance_categories (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 120),
    kind TEXT NOT NULL CHECK(kind IN ('income','expense')),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
    revision TEXT NOT NULL
);
CREATE TABLE finance_operations (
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
    CHECK((kind='transfer' AND target_id IS NOT NULL AND target_id<>account_id AND category_id IS NULL)
       OR (kind IN ('income','expense') AND target_id IS NULL AND category_id IS NOT NULL))
);
CREATE INDEX finance_operations_date ON finance_operations(date);
CREATE INDEX finance_operations_account ON finance_operations(account_id);
INSERT INTO finance_categories(id,name,kind,archived,revision) VALUES
 ('default_salary','Заработная плата','income',0,'initial'),
 ('default_other_income','Прочие доходы','income',0,'initial'),
 ('default_food','Продукты','expense',0,'initial'),
 ('default_home','Дом и быт','expense',0,'initial'),
 ('default_transport','Транспорт','expense',0,'initial'),
 ('default_health','Здоровье','expense',0,'initial'),
 ('default_other_expense','Прочие расходы','expense',0,'initial');
