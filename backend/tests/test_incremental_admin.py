from __future__ import annotations

import pytest

from lifegraph import db
from lifegraph.config import Config
from lifegraph import incremental_admin as admin
from lifegraph import incremental_engine as engine
from lifegraph import incremental_receiver as receiver
from lifegraph import incremental_protocol as protocol


PASSWORD = "test-password-for-incremental-admin"


def make_db(path):
    cfg = Config(path)
    db.migrate(cfg)
    with db.session(cfg) as conn:
        conn.execute(
            "INSERT INTO nodes(id,type,title) VALUES('base','goal','Base')"
        )
    return cfg


def test_sync_status_reports_unacknowledged_device(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    receiver.register_device(target, log, PASSWORD)

    status = admin.inspect_sync_state(log, PASSWORD)

    assert len(status["devices"]) == 2
    assert status["can_compact"] is True  # Both devices have acknowledged the checkpoint baseline.
    assert status["vector"] == {}


def test_device_retirement_requires_explicit_confirmation(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)

    with pytest.raises(admin.AdminError, match="явное подтверждение"):
        admin.retire_device(
            source, log, PASSWORD, registration["device_id"], confirmation="нет"
        )


def test_retired_device_is_removed_from_active_compaction_barrier(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)

    result = admin.retire_device(
        source, log, PASSWORD, registration["device_id"], confirmation="ДА"
    )
    status = admin.inspect_sync_state(log, PASSWORD)

    assert result["retired"] is True
    assert status["can_compact"] is True
    assert any(item["device_id"] == registration["device_id"] and item["retired"] for item in status["devices"])


def test_last_active_device_cannot_be_retired(tmp_path):
    source = make_db(tmp_path / "source")
    target = make_db(tmp_path / "target")
    log = tmp_path / "lifegraph.lgrsync"
    engine.initialize_log(source, log, PASSWORD, device_id="device-a")
    registration = receiver.register_device(target, log, PASSWORD)
    admin.retire_device(
        source, log, PASSWORD, registration["device_id"], confirmation="ДА"
    )

    with pytest.raises(admin.AdminError, match="не найдено или уже отключено"):
        admin.retire_device(
            source, log, PASSWORD, registration["device_id"], confirmation="ДА"
        )
