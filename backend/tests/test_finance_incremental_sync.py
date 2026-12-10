from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from lifegraph import db, incremental_log, incremental_sync, sync_journal, sync_payload
from lifegraph.cloud_sync import SyncError
from lifegraph.config import Config


PASSWORD = "finance-incremental-sync-test-password"


def _insert_finance_baseline(cfg: Config) -> None:
    with db.session(cfg) as conn:
        category = conn.execute(
            "SELECT id FROM finance_categories WHERE kind='expense' AND archived=0 ORDER BY id LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO finance_accounts(id,name,opening,archived,revision) "
            "VALUES ('account-main','Основной счёт',100000,0,'r1')"
        )
        conn.execute(
            "INSERT INTO finance_operations("
            "id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence"
            ") VALUES ('operation-base','2026-12-01','expense',1250,'account-main',NULL,?,"
            "'Исходная операция',NULL,'r1',1)",
            (category,),
        )
        conn.execute(
            "INSERT INTO finance_import_rows(id,source,row_number,raw,operation_id,reason) "
            "VALUES ('import-base','bank.csv',2,'amount=1250',"
            "'operation-base','')"
        )
        conn.execute(
            "INSERT INTO finance_reconciliations(id,date,amount,included_ids,revision) "
            "VALUES ('account-main','2026-12-01',98750,'[]','r1')"
        )
        conn.execute(
            "INSERT INTO finance_budgets(id,period,category_id,amount,revision) "
            "VALUES ('budget-base','2026-12',?,25000,'r1')",
            (category,),
        )


def _prepare_pair(tmp_path: Path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    folder = tmp_path / "cloud"
    folder.mkdir()
    for cfg in (home, work):
        db.migrate(cfg)
        # Both devices begin from the same verified shared checkpoint. The
        # test then exercises finance-only row deltas after the second device joins.
        _insert_finance_baseline(cfg)

    actor, cursor, _ = incremental_sync._identity(home)
    checkpoint = tmp_path / "finance-checkpoint.db"
    sync_payload.shared_snapshot(home.db_path, checkpoint)
    path = folder / "lifegraph.lgrsync"
    incremental_log.create_log(
        path,
        checkpoint,
        PASSWORD,
        "home",
        actor=actor,
        vector={actor: cursor},
        devices=[actor],
        ack_vectors={actor: {actor: cursor}},
    )
    incremental_sync._set_export_cursor(home, cursor)
    return home, work, folder, path


def _downgrade_finance_checkpoint_to_v16(path: Path) -> None:
    """Model an immutable checkpoint created before income categories became optional."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.executescript(
            """
            CREATE TABLE finance_operations_pre_017 (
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
                sequence INTEGER NOT NULL DEFAULT 0
                    CHECK(typeof(sequence)='integer' AND sequence>=0),
                CHECK(
                    (kind='transfer' AND target_id IS NOT NULL
                        AND target_id<>account_id AND category_id IS NULL)
                    OR (kind IN ('income','expense')
                        AND target_id IS NULL AND category_id IS NOT NULL)
                )
            );
            INSERT INTO finance_operations_pre_017 (
                id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence
            )
            SELECT id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence
            FROM finance_operations;
            DROP TABLE finance_operations;
            ALTER TABLE finance_operations_pre_017 RENAME TO finance_operations;
            CREATE INDEX finance_operations_date ON finance_operations(date);
            CREATE INDEX finance_operations_account ON finance_operations(account_id);
            PRAGMA user_version=16;
            """
        )
    finally:
        conn.close()

    # Use SQLite's online backup API to flatten any journal/WAL state into a
    # standalone checkpoint before its authenticated payload hash is computed.
    stable_path = path.with_name(path.stem + "-stable.db")
    source = sqlite3.connect(path)
    target = sqlite3.connect(stable_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    stable_path.replace(path)


def test_remote_cache_upgrades_old_checkpoint_before_replaying_uncategorized_income(tmp_path):
    home = Config(tmp_path / "home")
    folder = tmp_path / "cloud"
    folder.mkdir()
    db.migrate(home)
    _insert_finance_baseline(home)

    actor, cursor, _ = incremental_sync._identity(home)
    checkpoint = tmp_path / "pre-017-checkpoint.db"
    sync_payload.shared_snapshot(home.db_path, checkpoint)
    _downgrade_finance_checkpoint_to_v16(checkpoint)

    with sqlite3.connect(checkpoint) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 16

    path = folder / "lifegraph.lgrsync"
    incremental_log.create_log(
        path,
        checkpoint,
        PASSWORD,
        "home",
        actor=actor,
        vector={actor: cursor},
        devices=[actor],
        ack_vectors={actor: {actor: cursor}},
    )
    incremental_sync._set_export_cursor(home, cursor)

    with db.session(home) as conn:
        conn.execute(
            "INSERT INTO finance_operations("
            "id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence"
            ") VALUES ('operation-income-no-category','2026-12-09','income',50000,"
            "'account-main',NULL,NULL,'Доход без категории',NULL,'income-r1',1)"
        )
    with db.reader(home) as conn:
        batch = sync_journal.pending_batch(conn)
    assert batch["events"]

    log = incremental_log.read_log(path, PASSWORD)
    incremental_log.append_events(path, log, batch)
    log = incremental_log.read_log(path, PASSWORD)
    state = incremental_log.log_state(log)

    cache_work = tmp_path / "cache-work"
    cache_work.mkdir()
    cache_path = incremental_sync._update_remote_state_cache(
        home, folder, log, state, cache_work
    )

    with sqlite3.connect(cache_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == max(number for number, _ in db.available_migrations())
        assert conn.execute(
            "SELECT kind, category_id FROM finance_operations "
            "WHERE id='operation-income-no-category'"
        ).fetchone() == ("income", None)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute(
            "SELECT value FROM sync_local_meta WHERE key='suppress_events'"
        ).fetchone() == ("1",)
        assert conn.execute("SELECT COUNT(*) FROM sync_events").fetchone()[0] == 0

    # The immutable cloud checkpoint and the receiving device's main DB are not
    # rewritten while the disposable cache is migrated and replayed.
    with sqlite3.connect(checkpoint) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 16
    with db.reader(home) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == max(number for number, _ in db.available_migrations())
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def _rows(cfg: Config, table: str) -> list[dict]:
    with db.reader(cfg) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY id')]


def _finance_state(cfg: Config) -> dict[str, list[dict]]:
    tables = (
        "finance_accounts",
        "finance_categories",
        "finance_operations",
        "finance_import_rows",
        "finance_reconciliations",
        "finance_budgets",
    )
    return {table: _rows(cfg, table) for table in tables}


def test_finance_tables_sync_incrementally_in_both_directions(tmp_path):
    home, work, folder, path = _prepare_pair(tmp_path)

    # The second device joins the verified shared checkpoint and keeps its local tables.
    incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert _finance_state(work) == _finance_state(home)

    # Current checkpoint epochs are immutable: event batches are stored
    # in per-device sidecar segments rather than appended to lifegraph.lgrsync.
    initial_segment_size = sum(
        segment.stat().st_size
        for segment in folder.glob(path.name + ".seg-*")
    )
    checkpoint_size = path.stat().st_size
    with db.session(home) as conn:
        category = conn.execute(
            "SELECT id FROM finance_categories WHERE kind='expense' AND archived=0 ORDER BY id LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "UPDATE finance_accounts SET name=?, revision=? WHERE id=?",
            ("Основной счёт — обновлён", "r2", "account-main"),
        )
        conn.execute(
            "INSERT INTO finance_operations("
            "id,date,kind,amount,account_id,target_id,category_id,note,node_id,revision,sequence"
            ") VALUES ('operation-new','2026-12-05','expense',3500,'account-main',NULL,?,"
            "'Новая покупка',NULL,'r1',1)",
            (category,),
        )
        conn.execute(
            "INSERT INTO finance_import_rows(id,source,row_number,raw,operation_id,reason) "
            "VALUES ('import-new','bank.csv',3,'amount=3500','operation-new','')"
        )
        conn.execute(
            "UPDATE finance_budgets SET amount=?, revision=? WHERE id='budget-base'",
            (30000, "r2"),
        )
        conn.execute(
            "UPDATE finance_reconciliations SET amount=?, revision=? WHERE id='account-main'",
            (95250, "r2"),
        )
        conn.execute(
            "INSERT INTO finance_categories(id,name,kind,archived,revision) "
            "VALUES ('category-temporary','Временная','expense',0,'r1')"
        )
        conn.execute(
            "UPDATE finance_categories SET name=?, revision=? WHERE id='category-temporary'",
            ("Временная исправленная", "r2"),
        )
        conn.execute(
            "DELETE FROM finance_categories WHERE id='category-temporary'"
        )

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    delta_size = sum(
        segment.stat().st_size
        for segment in folder.glob(path.name + ".seg-*")
    ) - initial_segment_size
    assert path.stat().st_size == checkpoint_size, "Publishing a delta must not rewrite the checkpoint"
    assert 0 < delta_size < 128 * 1024, "A small row-change batch should publish only a small segment"

    result = incremental_sync.exchange(work, folder, PASSWORD, "work")
    assert "получено" in result.casefold()
    assert _finance_state(work) == _finance_state(home)

    # The second device's edits and deletions are returned as their own row events.
    with db.session(work) as conn:
        conn.execute(
            "UPDATE finance_operations SET note=?, revision=? WHERE id='operation-new'",
            ("Изменено на втором компьютере", "r2"),
        )
        conn.execute(
            "DELETE FROM finance_import_rows WHERE id='import-base'"
        )
        conn.execute(
            "DELETE FROM finance_operations WHERE id='operation-base'"
        )
        conn.execute(
            "INSERT INTO finance_budgets(id,period,category_id,amount,revision) "
            "SELECT 'budget-extra','2027-01',id,15000,'r1' FROM finance_categories "
            "WHERE id=(SELECT category_id FROM finance_budgets WHERE id='budget-base')"
        )

    incremental_sync.exchange(work, folder, PASSWORD, "work")
    incremental_sync.exchange(home, folder, PASSWORD, "home")
    assert _finance_state(home) == _finance_state(work)

    assert {row["id"] for row in _rows(home, "finance_operations")} == {"operation-new"}
    assert {row["id"] for row in _rows(home, "finance_import_rows")} == {"import-new"}
    assert {row["id"] for row in _rows(home, "finance_budgets")} == {"budget-base", "budget-extra"}
    with db.reader(home) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_concurrent_finance_row_edit_is_rejected_without_overwriting_either_copy(tmp_path):
    home, work, folder, _ = _prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")

    with db.session(home) as conn:
        conn.execute(
            "UPDATE finance_accounts SET name=?, revision=? WHERE id='account-main'",
            ("Изменение на первом ПК", "home-r2"),
        )
    with db.session(work) as conn:
        conn.execute(
            "UPDATE finance_accounts SET name=?, revision=? WHERE id='account-main'",
            ("Изменение на втором ПК", "work-r2"),
        )

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    with pytest.raises(SyncError, match="конфликт|conflict"):
        incremental_sync.exchange(work, folder, PASSWORD, "work")

    assert _rows(home, "finance_accounts")[0]["name"] == "Изменение на первом ПК"
    assert _rows(work, "finance_accounts")[0]["name"] == "Изменение на втором ПК"


def test_finance_tables_are_tracked_and_not_classified_as_local_or_untracked(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)

    with db.reader(cfg) as conn:
        sync_journal.assert_trackable(conn)
        local_tables = sync_payload.LOCAL_ONLY_TABLES
        assert not any(table.startswith("finance_") for table in local_tables)
        tracked_sql = [
            row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name LIKE 'lgr_sync_%'"
            )
        ]
        for table in (
            "finance_accounts",
            "finance_categories",
            "finance_operations",
            "finance_import_rows",
            "finance_reconciliations",
            "finance_budgets",
        ):
            assert any(f'ON "{table}"' in sql for sql in tracked_sql), table


def test_device_local_audit_ids_do_not_conflict_between_computers(tmp_path):
    home, work, folder, _ = _prepare_pair(tmp_path)
    incremental_sync.exchange(work, folder, PASSWORD, "work")

    # The AUTOINCREMENT IDs may legitimately match because audit history is
    # local to each device and is not part of the shared row journal.
    with db.session(home) as conn:
        conn.execute(
            "INSERT INTO change_log(t,label,ids,origin) VALUES (1,'Home local audit','[]','user')"
        )
    with db.session(work) as conn:
        conn.execute(
            "INSERT INTO change_log(t,label,ids,origin) VALUES (1,'Work local audit','[]','user')"
        )

    home_id = _rows(home, "change_log")[0]["id"]
    work_id = _rows(work, "change_log")[0]["id"]
    assert home_id == work_id

    incremental_sync.exchange(home, folder, PASSWORD, "home")
    incremental_sync.exchange(work, folder, PASSWORD, "work")

    assert _rows(home, "change_log")[0]["label"] == "Home local audit"
    assert _rows(work, "change_log")[0]["label"] == "Work local audit"
    assert _finance_state(home) == _finance_state(work)
