from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import db
from lifegraph.config import Config


def test_migration_21_marks_complete_existing_thought_schema_as_applied(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("PRAGMA user_version = 15")
        conn.commit()

    with sqlite3.connect(cfg.db_path) as conn:
        db.apply_migration(
            conn,
            21,
            db.MIGRATIONS_DIR / "021_thought_development.sql",
        )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 21
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name IN ('thought_branches','thought_events')"
        ).fetchone()[0] == 2


def test_migration_21_rejects_partial_thought_schema_without_advancing_version(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("DROP TABLE thought_events")
        conn.execute("PRAGMA user_version = 15")
        conn.commit()

    with sqlite3.connect(cfg.db_path) as conn:
        with pytest.raises(sqlite3.DatabaseError, match="partial thought-development schema"):
            db.apply_migration(
                conn,
                21,
                db.MIGRATIONS_DIR / "021_thought_development.sql",
            )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 15
