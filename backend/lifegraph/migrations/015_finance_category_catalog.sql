-- Finance plugin: normalize one category record per visible name.
-- Previously the same data-validation list was inserted twice (income/expense).
-- Repoint operations and budgets to one canonical category ID before removing duplicates.
CREATE TEMP TABLE finance_category_dedupe_map (
    old_id TEXT PRIMARY KEY NOT NULL,
    canonical_id TEXT NOT NULL
);

INSERT INTO finance_category_dedupe_map(old_id, canonical_id)
SELECT source.id,
       COALESCE(
           (SELECT MIN(preferred.id)
            FROM finance_categories AS preferred
            WHERE trim(preferred.name) = trim(source.name) COLLATE NOCASE
              AND preferred.id LIKE 'rule_exp_%'),
           (SELECT MIN(candidate.id)
            FROM finance_categories AS candidate
            WHERE trim(candidate.name) = trim(source.name) COLLATE NOCASE)
       )
FROM finance_categories AS source;

UPDATE finance_operations
SET category_id = (
    SELECT canonical_id FROM finance_category_dedupe_map
    WHERE old_id = finance_operations.category_id
)
WHERE category_id IS NOT NULL
  AND category_id IN (SELECT old_id FROM finance_category_dedupe_map);

UPDATE finance_budgets
SET category_id = (
    SELECT canonical_id FROM finance_category_dedupe_map
    WHERE old_id = finance_budgets.category_id
)
WHERE category_id IN (SELECT old_id FROM finance_category_dedupe_map);

DELETE FROM finance_categories
WHERE id IN (
    SELECT old_id FROM finance_category_dedupe_map
    WHERE old_id <> canonical_id
);

UPDATE finance_categories SET name = trim(name);

DROP TABLE finance_category_dedupe_map;

CREATE UNIQUE INDEX finance_categories_name_unique
    ON finance_categories(trim(name) COLLATE NOCASE);
