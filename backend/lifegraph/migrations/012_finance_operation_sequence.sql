-- Stable per-day order. Existing rows get a deterministic historical order by ID;
-- new and edited operations receive the next sequence in their selected date.
ALTER TABLE finance_operations
    ADD COLUMN sequence INTEGER NOT NULL DEFAULT 0
    CHECK(typeof(sequence)='integer' AND sequence>=0);

UPDATE finance_operations AS current
SET sequence = (
    SELECT COUNT(*)
    FROM finance_operations AS prior
    WHERE prior.date=current.date AND prior.id<=current.id
);

CREATE UNIQUE INDEX finance_operations_date_sequence
    ON finance_operations(date, sequence);
