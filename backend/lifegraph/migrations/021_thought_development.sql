-- First-class branching history for the Thought Development subsystem.
-- A branch has one origin: either the root thought or one eligible event
-- in exactly one parent branch. Merge provenance is stored on a merge event
-- and never changes the branch's single-parent ancestry.

CREATE TABLE thought_branches (
    id TEXT PRIMARY KEY,
    thought_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    parent_branch_id TEXT REFERENCES thought_branches(id) ON DELETE CASCADE,
    fork_event_id TEXT,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'archived', 'deleted')),
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    CHECK (
        (parent_branch_id IS NULL AND fork_event_id IS NULL)
        OR
        (parent_branch_id IS NOT NULL AND fork_event_id IS NOT NULL)
    ),
    FOREIGN KEY (fork_event_id) REFERENCES thought_events(id) ON DELETE CASCADE
        DEFERRABLE INITIALLY DEFERRED
);

CREATE UNIQUE INDEX ux_thought_branches_root
    ON thought_branches(thought_id)
    WHERE parent_branch_id IS NULL;
CREATE INDEX ix_thought_branches_parent
    ON thought_branches(parent_branch_id, created);

CREATE TABLE thought_events (
    id TEXT PRIMARY KEY,
    thought_id TEXT NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
    branch_id TEXT NOT NULL REFERENCES thought_branches(id) ON DELETE CASCADE,
    parent_event_id TEXT REFERENCES thought_events(id) ON DELETE CASCADE
        DEFERRABLE INITIALLY DEFERRED,
    kind TEXT NOT NULL CHECK (
        kind IN (
            'origin', 'reflection', 'question', 'hypothesis',
            'conclusion', 'experiment', 'result', 'merge', 'ai_suggestion'
        )
    ),
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT 'user'
        CHECK (author IN ('user', 'ai', 'system')),
    source_branch_id TEXT REFERENCES thought_branches(id) ON DELETE CASCADE,
    source_event_id TEXT REFERENCES thought_events(id) ON DELETE CASCADE,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    CHECK (
        (kind = 'merge' AND source_branch_id IS NOT NULL AND source_event_id IS NOT NULL)
        OR
        (kind <> 'merge' AND source_branch_id IS NULL AND source_event_id IS NULL)
    ),
    UNIQUE (branch_id, parent_event_id)
);

CREATE UNIQUE INDEX ux_thought_events_branch_root
    ON thought_events(branch_id)
    WHERE parent_event_id IS NULL;
CREATE INDEX ix_thought_events_thought
    ON thought_events(thought_id, created, id);
CREATE INDEX ix_thought_events_parent
    ON thought_events(parent_event_id);
CREATE INDEX ix_thought_events_merge_source
    ON thought_events(source_branch_id, source_event_id)
    WHERE kind = 'merge';
