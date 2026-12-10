-- Split the previously shared category catalog by operation kind.
-- Existing expense category IDs and all budget links remain unchanged.
-- Income operations currently linked to the expense category "Корректировка"
-- are repointed to an income category with the same label. Amounts, dates,
-- account links, notes, operation IDs and revisions are not modified.

DROP INDEX IF EXISTS finance_categories_name_unique;

CREATE UNIQUE INDEX IF NOT EXISTS finance_categories_kind_name_unique
    ON finance_categories(kind, trim(name) COLLATE NOCASE);

INSERT INTO finance_categories(id, name, kind, archived, revision)
SELECT
    'rule_inc_korrektirovka',
    'Корректировка',
    'income',
    0,
    'migration-018'
WHERE NOT EXISTS (
    SELECT 1
    FROM finance_categories
    WHERE kind = 'income'
      AND trim(name) = 'Корректировка' COLLATE NOCASE
);

UPDATE finance_categories
SET archived = 0,
    revision = 'migration-018'
WHERE id = 'default_salary'
  AND kind = 'income';

UPDATE finance_operations
SET category_id = (
    SELECT income_category.id
    FROM finance_categories AS income_category
    WHERE income_category.kind = 'income'
      AND trim(income_category.name) = 'Корректировка' COLLATE NOCASE
    ORDER BY income_category.id
    LIMIT 1
)
WHERE kind = 'income'
  AND category_id IN (
      SELECT expense_category.id
      FROM finance_categories AS expense_category
      WHERE expense_category.kind = 'expense'
        AND trim(expense_category.name) = 'Корректировка' COLLATE NOCASE
  )
  AND EXISTS (
      SELECT 1
      FROM finance_categories AS income_category
      WHERE income_category.kind = 'income'
        AND trim(income_category.name) = 'Корректировка' COLLATE NOCASE
  );
