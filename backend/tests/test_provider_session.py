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
        "yandex-disk",
        "test-yandex-app",
        device_id="test-device-identifier",
        device_name="Test PC",
    )
    save_profile(cfg.data_dir, value)


def test_provider_session_refuses_unreconciled_legacy_folder_checkpoint(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)

    legacy = cloud_sync.snapshot_baseline_path(cfg)
    legacy.write_text('{"id":"legacy-id","hash":"legacy-hash"}', encoding="utf-8")

    with pytest.raises(cloud_sync.SyncError, match="старой синхронизации"):
        assert_provider_linkage_is_safe(cfg, "yandex-disk")

    assert legacy.is_file()
    assert not cloud_sync.provider_snapshot_baseline_path(cfg, "yandex-disk").exists()


def test_provider_session_refuses_unmigrated_legacy_folder_configuration(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)
    cloud_sync.atomic_json(cloud_sync.folder_config(cfg), {"folder": str(tmp_path / "dropbox")})

    with pytest.raises(cloud_sync.SyncError, match="старой синхронизации"):
        assert_provider_linkage_is_safe(cfg, "yandex-disk")

    assert cloud_sync.folder_config(cfg).is_file()
    assert not cloud_sync.provider_snapshot_baseline_path(cfg, "yandex-disk").exists()


def test_provider_session_accepts_existing_provider_checkpoint_without_reusing_legacy(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)

    legacy = cloud_sync.snapshot_baseline_path(cfg)
    legacy.write_text('{"id":"legacy-id","hash":"legacy-hash"}', encoding="utf-8")
    provider_state = cloud_sync.provider_snapshot_baseline_path(cfg, "yandex-disk")
    provider_state.write_text('{"id":"provider-id","hash":"provider-hash"}', encoding="utf-8")

    assert_provider_linkage_is_safe(cfg, "yandex-disk")
    assert cloud_sync.read_json(provider_state)["id"] == "provider-id"


def test_provider_session_refuses_a_second_unmigrated_provider_history(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)

    other_checkpoint = cloud_sync.provider_snapshot_baseline_path(cfg, "dropbox-api")
    other_checkpoint.write_text(
        '{"id":"existing-dropbox-history","hash":"existing-hash"}',
        encoding="utf-8",
    )

    with pytest.raises(cloud_sync.SyncError, match="другая история прямой синхронизации"):
        assert_provider_linkage_is_safe(cfg, "yandex-disk")

    assert other_checkpoint.is_file()
    assert not cloud_sync.provider_snapshot_baseline_path(cfg, "yandex-disk").exists()


def test_provider_session_allows_switch_only_when_destination_history_was_migrated(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    _profile(cfg)

    source_checkpoint = cloud_sync.provider_snapshot_baseline_path(cfg, "dropbox-api")
    destination_checkpoint = cloud_sync.provider_snapshot_baseline_path(cfg, "yandex-disk")
    source_checkpoint.write_text(
        '{"id":"dropbox-history","hash":"source-hash"}',
        encoding="utf-8",
    )
    destination_checkpoint.write_text(
        '{"id":"copied-history","hash":"destination-hash"}',
        encoding="utf-8",
    )

    assert_provider_linkage_is_safe(cfg, "yandex-disk")
    assert source_checkpoint.is_file()
    assert destination_checkpoint.is_file()


def test_invalid_provider_id_cannot_construct_checkpoint_path(tmp_path):
    cfg = Config(tmp_path / "device")
    db.migrate(cfg)
    with pytest.raises(cloud_sync.SyncError):
        cloud_sync.provider_snapshot_baseline_path(cfg, "../dropbox")
