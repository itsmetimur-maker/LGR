-- Provide a dedicated income category for manually recorded deposit interest.
-- The recorded amount is always entered by the user from the bank's actual credit.
INSERT INTO finance_categories(id, name, kind, archived, revision)
SELECT
    'rule_inc_deposit_interest',
    'Проценты по вкладам',
    'income',
    0,
    'migration-020'
WHERE NOT EXISTS (
    SELECT 1
    FROM finance_categories
    WHERE kind = 'income'
      AND trim(name) = 'Проценты по вкладам' COLLATE NOCASE
);