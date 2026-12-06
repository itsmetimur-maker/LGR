from __future__ import annotations

import pytest

from lifegraph.config import Config
from lifegraph import incremental_lock as lock


def test_process_lock_rejects_a_second_owner_for_same_data_directory(tmp_path):
    cfg = Config(tmp_path / "data")
    with lock.process_lock(cfg):
        with pytest.raises(lock.SyncLockError, match="Другой процесс"):
            with lock.process_lock(cfg):
                pass


def test_process_lock_releases_after_exception(tmp_path):
    cfg = Config(tmp_path / "data")
    with pytest.raises(RuntimeError):
        with lock.process_lock(cfg):
            raise RuntimeError("test")
    with lock.process_lock(cfg):
        pass


def test_lock_file_is_local_to_data_directory_and_persistent(tmp_path):
    cfg = Config(tmp_path / "data")
    with lock.process_lock(cfg):
        pass
    path = cfg.data_dir / ".lifegraph-sync-v2.lock"
    assert path.is_file()
    assert path.read_bytes() == b"\0"
