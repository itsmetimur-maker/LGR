from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph import cloud_sync
from lifegraph.storage import (
    CredentialVault,
    build_profile,
    create_storage_provider,
    load_profile,
    save_profile,
)
from lifegraph.storage.base import StorageError


def test_dropbox_profile_roundtrips_without_credentials(tmp_path):
    profile = build_profile(
        "dropbox-api",
        "dropbox-client-id",
        redirect_uri="http://localhost:8769/oauth/callback",
        root="",
        device_id="device-identifier-123",
        device_name="Work PC",
    )

    path = save_profile(tmp_path, profile)
    loaded = load_profile(tmp_path)

    assert path.name == "storage-provider.json"
    assert loaded == profile
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["provider"] == "dropbox-api"
    assert raw["client_id"] == "dropbox-client-id"
    assert "access_token" not in raw
    assert "refresh_token" not in raw
    assert "client_secret" not in raw


def test_yandex_profile_uses_disk_app_folder_defaults(tmp_path):
    profile = build_profile(
        "yandex-disk",
        "yandex-client-id",
        device_id="stable-device-identifier",
        device_name="Home PC",
    )

    assert profile.root == "disk:/Apps/LifeGraph"
    assert profile.redirect_uri == "https://oauth.yandex.ru/verification_code"
    assert profile.scopes == ("cloud_api:disk.read", "cloud_api:disk.write")

    save_profile(tmp_path, profile)
    assert load_profile(tmp_path) == profile


@pytest.mark.parametrize(
    "kwargs",
    [
        {"root": "../escape"},
        {"object_key": "../outside.lgrsync"},
        {"device_id": "x"},
        {"redirect_uri": "file:///tmp/callback"},
    ],
)
def test_profile_rejects_unsafe_paths_and_invalid_device_details(tmp_path, kwargs):
    base = {
        "provider_id": "dropbox-api",
        "client_id": "dropbox-client-id",
        "redirect_uri": "http://localhost:8769/oauth/callback",
        "device_id": "valid-device-id",
        "device_name": "Work PC",
    }
    base.update(kwargs)
    with pytest.raises(StorageError):
        build_profile(**base)


def test_provider_factory_builds_lazy_token_supplier_without_network_calls(tmp_path):
    profile = build_profile(
        "dropbox-api",
        "dropbox-client-id",
        redirect_uri="http://localhost:8769/oauth/callback",
        device_id="work-device-identifier",
        device_name="Work PC",
    )

    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + bytes(value ^ 0xA7 for value in raw),
        unprotect=lambda raw: bytes(value ^ 0xA7 for value in raw.removeprefix(b"sealed:")),
    )
    provider, manager = create_storage_provider(profile, vault)

    assert provider.provider_id == "dropbox-api"
    assert provider.capabilities.multi_device_safe
    assert manager.provider == "dropbox-api"
    # Construction is lazy: no token is read and no HTTP call is made yet.
    assert not (tmp_path / "storage-credentials-dropbox-api.bin").exists()
    provider.close()

def test_dropbox_profile_roundtrips_with_manual_code_mode(tmp_path):
    profile = build_profile(
        "dropbox-api",
        "dropbox-client-id",
        device_id="device-identifier-123",
        device_name="Work PC",
    )

    assert profile.redirect_uri == ""
    path = save_profile(tmp_path, profile)
    loaded = load_profile(tmp_path)

    assert path.name == "storage-provider.json"
    assert loaded == profile
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["redirect_uri"] == ""

