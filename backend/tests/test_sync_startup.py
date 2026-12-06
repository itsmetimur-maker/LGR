from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync, db
from lifegraph.config import Config


PASSWORD = "startup-incremental-sync-test-password"


def _runner():
    path = Path(__file__).resolve().parents[1] / "run.py"
    spec = importlib.util.spec_from_file_location("lifegraph_run_startup_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_initial_cloud_history_waits_for_second_device_before_migration(tmp_path, monkeypatch):
    cfg = Config(tmp_path / "device")
    folder = tmp_path / "cloud"
    folder.mkdir()
    db.migrate(cfg)
    cloud_sync.configure(cfg, folder)

    prompts = iter(["1", "ДА"])
    monkeypatch.setattr("builtins.input", lambda *_: next(prompts))
    monkeypatch.setattr("getpass.getpass", lambda *_: PASSWORD)

    calls = []

    def fake_synchronize(*args, **kwargs):
        calls.append(kwargs.get("initialize", False))
        return "mock exchange"

    monkeypatch.setattr(cloud_sync, "synchronize", fake_synchronize)

    exchange = _runner().prepare_cloud_session(
        cfg, interactive_setup=True, remember_password=False
    )

    # The first PC creates the compatible initial snapshot, but does not
    # migrate it before the second PC has established the same baseline.
    assert calls == [True]
    assert not (folder / "lifegraph.lgrsync").exists()

    assert exchange() == "mock exchange"
    assert calls == [True, False]
