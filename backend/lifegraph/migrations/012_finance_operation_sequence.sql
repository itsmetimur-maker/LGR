-- Stable per-day order. Existing rows get a deterministic historical order by ID;
-- new and edited operations receive the next local sequence in their selected date.
-- Independent devices may produce equal sequence values; operation ID is the stable
-- tie-breaker after synchronization, so parallel inserts can still be merged.
ALTER TABLE finance_operations
    ADD COLUMN sequence INTEGER NOT NULL DEFAULT 0
    CHECK(typeof(sequence)='integer' AND sequence>=0);

UPDATE finance_operations AS current
SET sequence = (
    SELECT COUNT(*)
    FROM finance_operations AS prior
    WHERE prior.date=current.date AND prior.id<=current.id
);

