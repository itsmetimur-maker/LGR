from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync, db, repo
from lifegraph.config import Config
from lifegraph.storage.base import (
    ProviderCapabilities,
    StorageConflict,
    StorageMetadata,
    StorageProvider,
)


PASSWORD = "provider-exchange-test-password"


class MemoryRevisionProvider(StorageProvider):
    """Deterministic in-memory CAS provider for protocol-level tests."""

    provider_id = "memory-cas"
    capabilities = ProviderCapabilities(
        compare_and_swap=True,
        create_only=True,
        cooperative_lock=False,
        multi_device_safe=True,
    )

    def __init__(self):
        self.body: bytes | None = None
        self.revision_number = 0
        self.before_next_publish = None
        self.tamper_after_next_publish = False
        self.tamper_next_readback = False

    def _metadata(self, key: str) -> StorageMetadata:
        assert self.body is not None
        digest = hashlib.sha256(self.body).hexdigest()
        return StorageMetadata(
            key=key,
            revision=f"r{self.revision_number}",
            size=len(self.body),
            content_hash=digest,
        )

    def stat(self, key: str) -> StorageMetadata | None:
        return None if self.body is None else self._metadata(key)

    def download(self, key: str, destination: Path) -> StorageMetadata:
        metadata = self.stat(key)
        if metadata is None:
            raise RuntimeError("Object not found")
        body = self.body
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if self.tamper_next_readback:
            self.tamper_next_readback = False
            destination.write_bytes(body + b"tampered")
        else:
            destination.write_bytes(body)
        after = self.stat(key)
        if after is None or after.revision != metadata.revision:
            raise StorageConflict("Object changed during download")
        return metadata

    def publish(
        self,
        key: str,
        source: Path,
        *,
        expected_revision: str | None,
    ) -> StorageMetadata:
        if self.before_next_publish is not None:
            callback = self.before_next_publish
            self.before_next_publish = None
            callback()

        current = self.stat(key)
        if expected_revision is None:
            if current is not None:
                raise StorageConflict("Create-only conflict")
        elif current is None or current.revision != expected_revision:
            raise StorageConflict("Stale server revision")

        self.body = Path(source).read_bytes()
        self.revision_number += 1
        if self.tamper_after_next_publish:
            self.tamper_after_next_publish = False
            self.tamper_next_readback = True
        return self._metadata(key)

    def advance_revision_without_changing_content(self):
        if self.body is None:
            raise RuntimeError("No current object to advance")
        self.revision_number += 1

    def close(self):
        return None


def add_note(cfg: Config, ident: str, text: str) -> None:
    with db.session(cfg) as conn:
        repo.apply_sync(conn, {
            "inbox": {
                "upsert": [{
                    "id": ident,
                    "text": text,
                    "date": "2026-12-16",
                    "type": "thought",
                    "t": 1797379200000,
                    "updated": 1797379200000,
                    "nodeIds": [],
                }]
            }
        })


def notes(cfg: Config) -> dict[str, str]:
    with db.reader(cfg) as conn:
        return {
            row["id"]: row["text"]
            for row in conn.execute("SELECT id, text FROM inbox")
        }


def exchange(cfg: Config, provider: StorageProvider, device: str, **kwargs):
    # The same lock is held for local and cloud-enabled server sessions.
    with cloud_sync.local_lock(cfg):
        return cloud_sync.synchronize_with_provider(
            cfg, provider, PASSWORD, device, **kwargs
        )


def test_provider_protocol_initializes_then_merges_independent_records(tmp_path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    db.migrate(home)
    db.migrate(work)
    provider = MemoryRevisionProvider()

    add_note(home, "seed-note", "Общая исходная запись")
    assert "Создан" in exchange(home, provider, "home", initialize=True)
    legacy_checkpoint = home.data_dir / "snapshot-sync-state.json"
    legacy_checkpoint.write_text(
        '{"id":"legacy-folder-history","hash":"legacy-folder-hash"}',
        encoding="utf-8",
    )
    legacy_checkpoint_before = legacy_checkpoint.read_bytes()

    assert provider.stat("lifegraph-sync-v1/lifegraph.lgrsync") is not None

    # Provider API checkpoints are isolated from the legacy local-folder mode.
    assert legacy_checkpoint.read_bytes() == legacy_checkpoint_before
    provider_checkpoint = cloud_sync.provider_snapshot_baseline_path(home, "memory-cas")
    assert provider_checkpoint.is_file()
    provider_state = cloud_sync.read_json(provider_checkpoint)
    assert provider_state["id"]
    assert provider_state["hash"]
    assert (home.data_dir / "snapshot-sync-base-memory-cas" / (provider_state["id"] + ".db")).is_file()

    initial_work_result = exchange(work, provider, "work")
    assert (
        "получена" in initial_work_result
        or "объединены" in initial_work_result
    )
    assert notes(work) == notes(home)

    add_note(home, "home-note", "Изменение дома")
    add_note(work, "work-note", "Изменение на работе")

    assert "опубликован" in exchange(home, provider, "home")
    assert "объединены" in exchange(work, provider, "work")
    assert "получена" in exchange(home, provider, "home")

    expected = {
        "seed-note": "Общая исходная запись",
        "home-note": "Изменение дома",
        "work-note": "Изменение на работе",
    }
    assert notes(home) == expected
    assert notes(work) == expected


def test_stale_server_revision_does_not_advance_local_baseline(tmp_path):
    home = Config(tmp_path / "home")
    work = Config(tmp_path / "work")
    db.migrate(home)
    db.migrate(work)
    provider = MemoryRevisionProvider()

    add_note(home, "seed-note", "База")
    exchange(home, provider, "home", initialize=True)
    exchange(work, provider, "work")
    add_note(work, "work-note", "Локальное изменение")

    baseline_path = cloud_sync.provider_snapshot_baseline_path(work, "memory-cas")
    baseline_before = baseline_path.read_bytes()
    provider.before_next_publish = provider.advance_revision_without_changing_content

    with pytest.raises(cloud_sync.SyncError, match="Stale server revision"):
        exchange(work, provider, "work")

    assert baseline_path.read_bytes() == baseline_before
    assert notes(work)["work-note"] == "Локальное изменение"


def test_failed_readback_does_not_advance_local_baseline(tmp_path):
    home = Config(tmp_path / "home")
    db.migrate(home)
    provider = MemoryRevisionProvider()

    add_note(home, "seed-note", "База")
    exchange(home, provider, "home", initialize=True)

    add_note(home, "second-note", "Новое изменение")
    baseline_path = cloud_sync.provider_snapshot_baseline_path(home, "memory-cas")
    baseline_before = baseline_path.read_bytes()
    provider.tamper_after_next_publish = True

    with pytest.raises(
        cloud_sync.SyncError,
        match="Повторное чтение облачного снимка не подтвердило",
    ):
        exchange(home, provider, "home")

    assert baseline_path.read_bytes() == baseline_before
    assert notes(home)["second-note"] == "Новое изменение"




def test_retired_linkage_never_creates_new_api_history(tmp_path):
    cfg = Config(tmp_path / "work")
    db.migrate(cfg)
    add_note(cfg, "old", "Локальная история")
    marker = cfg.data_dir / "snapshot-sync-state.json"
    marker.write_text('{"id":"old"}', encoding="utf-8")
    provider = MemoryRevisionProvider()
    before = cloud_sync.fingerprint(cfg.db_path)
    with pytest.raises(cloud_sync.SyncError, match="Создание отдельной истории запрещено"):
        exchange(cfg, provider, "work", initialize=True)
    assert provider.body is None
    assert cloud_sync.fingerprint(cfg.db_path) == before
    assert marker.read_text(encoding="utf-8") == '{"id":"old"}'


def test_retired_linkage_joins_equal_api_snapshot_without_writing_cloud(tmp_path):
    home, work = Config(tmp_path / "home"), Config(tmp_path / "work")
    db.migrate(home)
    add_note(home, "seed", "Общая база")
    work.ensure()
    cloud_sync.snapshot(home.db_path, work.db_path)
    marker = work.data_dir / "cloud-sync.json"
    marker.write_text('{"folder":"not-used"}', encoding="utf-8")
    provider = MemoryRevisionProvider()
    exchange(home, provider, "home", initialize=True)
    rev = provider.revision_number
    assert "совпадают" in exchange(work, provider, "work")
    assert provider.revision_number == rev
    assert marker.read_text(encoding="utf-8") == '{"folder":"not-used"}'
    assert cloud_sync.provider_snapshot_baseline_path(work, provider.provider_id).is_file()


def test_retired_linkage_merges_only_with_authenticated_common_base(tmp_path):
    home, work = Config(tmp_path / "home"), Config(tmp_path / "work")
    db.migrate(home)
    add_note(home, "seed", "Общая база")
    work.ensure()
    cloud_sync.snapshot(home.db_path, work.db_path)
    marker = work.data_dir / "snapshot-sync-state.json"
    marker.write_text('{"id":"old"}', encoding="utf-8")
    provider = MemoryRevisionProvider()
    exchange(home, provider, "home", initialize=True)
    from lifegraph import sync_payload
    old_id = "1" * 32
    old_base = work.data_dir / "snapshot-sync-base" / (old_id + ".db")
    old_base.parent.mkdir()
    sync_payload.shared_snapshot(work.db_path, old_base)
    cloud_sync.atomic_json(marker, {"id": old_id, "hash": cloud_sync.fingerprint(old_base)[0]})
    add_note(home, "home", "Дома")
    add_note(work, "work", "На работе")
    exchange(home, provider, "home")
    assert "объединены" in exchange(work, provider, "work")
    assert notes(work) == {"seed":"Общая база", "home":"Дома", "work":"На работе"}
    assert marker.is_file() and old_base.is_file()


def test_retired_linkage_without_common_base_refuses_divergent_data(tmp_path):
    home, work = Config(tmp_path / "home"), Config(tmp_path / "work")
    db.migrate(home)
    db.migrate(work)
    add_note(home, "home", "Дома")
    add_note(work, "work", "На работе")
    marker = work.data_dir / "cloud-sync-state.json"
    marker.write_text('{"id":"old"}', encoding="utf-8")
    provider = MemoryRevisionProvider()
    exchange(home, provider, "home", initialize=True)
    body = provider.body
    # A backup of the current remote head alone is not a proven local baseline.
    work.backups_dir.mkdir(exist_ok=True)
    cloud_sync.snapshot(home.db_path, work.backups_dir / "unrelated.db")
    before = cloud_sync.fingerprint(work.db_path)
    with pytest.raises(cloud_sync.SyncError, match="не найдена подтверждённая"):
        exchange(work, provider, "work")
    assert cloud_sync.fingerprint(work.db_path) == before
    assert provider.body == body
    assert marker.is_file()
    assert not cloud_sync.provider_snapshot_baseline_path(work, provider.provider_id).exists()
