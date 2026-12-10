-- Add a dedicated income category for interest actually credited by a bank.
-- Interest remains an ordinary income operation: the user enters the credited
-- amount and date, and selects the deposit account that received it.
INSERT INTO finance_categories(id, name, kind, archived, revision)
SELECT
    'rule_inc_procenty_vklady',
    'Проценты по вкладам',
    'income',
    0,
    'migration-020'
WHERE NOT EXISTS (
    SELECT 1
    FROM finance_categories
    WHERE id = 'rule_inc_procenty_vklady'
)
AND NOT EXISTS (
    SELECT 1
    FROM finance_categories
    WHERE kind = 'income'
      AND trim(name) = 'Проценты по вкладам' COLLATE NOCASE
);
