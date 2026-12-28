from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync, db
from lifegraph.config import Config
from lifegraph.storage import build_profile, save_profile
from lifegraph.storage.session import assert_provider_linkage_is_safe


def _profile(cfg):
    value = build_profile(
        "dropbox-api", "test-dropbox-app",
        device_id="test-device-identifier", device_name="Test PC",
    )
    save_profile(cfg.data_dir, value)






def test_provider_session_accepts_existing_provider_checkpoint_without_reusing_legacy(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)
    legacy = (cfg.data_dir / "snapshot-sync-state.json")
    legacy.write_text('{"id":"legacy-id","hash":"legacy-hash"}', encoding="utf-8")
    provider_state = cloud_sync.provider_snapshot_baseline_path(cfg, "dropbox-api")
    provider_state.write_text('{"id":"provider-id","hash":"provider-hash"}', encoding="utf-8")
    assert_provider_linkage_is_safe(cfg, "dropbox-api")
    assert cloud_sync.read_json(provider_state)["id"] == "provider-id"


def test_provider_session_refuses_a_second_unmigrated_provider_history(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)
    other_checkpoint = cloud_sync.provider_snapshot_baseline_path(cfg, "other-provider")
    other_checkpoint.write_text(
        '{"id":"existing-provider-history","hash":"existing-hash"}', encoding="utf-8"
    )
    with pytest.raises(cloud_sync.SyncError, match="другая история прямой синхронизации"):
        assert_provider_linkage_is_safe(cfg, "dropbox-api")
    assert other_checkpoint.is_file()
    assert not cloud_sync.provider_snapshot_baseline_path(cfg, "dropbox-api").exists()


def test_invalid_provider_id_cannot_construct_checkpoint_path(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with pytest.raises(cloud_sync.SyncError):
        cloud_sync.provider_snapshot_baseline_path(cfg, "../dropbox")


def test_startup_with_retired_linkage_and_no_api_object_does_not_prompt_or_create(tmp_path, monkeypatch):
    from lifegraph.storage import session
    from test_provider_exchange import MemoryRevisionProvider, PASSWORD

    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)
    marker = cfg.data_dir / "snapshot-sync-state.json"
    marker.write_text('{"id":"old"}', encoding="utf-8")
    provider = MemoryRevisionProvider()
    monkeypatch.setattr(session, "CredentialVault", lambda _: type(
        "Vault", (), {"load": lambda self, provider_id: {"snapshot_password": PASSWORD}}
    )())
    monkeypatch.setattr(session, "create_storage_provider", lambda *_: (provider, None))
    with pytest.raises(cloud_sync.SyncError, match="Автоматическая инициализация запрещена"):
        session.prepare_provider_session(cfg, input_func=lambda _: pytest.fail("No prompt expected"))
    assert provider.body is None
    assert marker.is_file()
