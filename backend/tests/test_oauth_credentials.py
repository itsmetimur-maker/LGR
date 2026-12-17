from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from lifegraph.storage import CredentialVault, OAuthTokenManager, StorageError
from lifegraph.storage.http import HttpResponse


class FakeTokenTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, url, *, headers=None, body=None, timeout=30):
        self.requests.append({
            "method": method,
            "url": url,
            "headers": dict(headers or {}),
            "body": parse_qs((body or b"").decode("ascii")),
        })
        if not self.responses:
            raise AssertionError("Unexpected token refresh request")
        return self.responses.pop(0)


def test_credential_vault_encrypts_and_roundtrips_provider_credentials(tmp_path):
    def protect(raw):
        return b"TEST-SEALED:" + raw[::-1]

    def unprotect(raw):
        assert raw.startswith(b"TEST-SEALED:")
        return raw[len(b"TEST-SEALED:"):][::-1]

    vault = CredentialVault(tmp_path, protect=protect, unprotect=unprotect)
    credentials = {
        "client_id": "app-key-123",
        "client_secret": "app-secret-private",
        "access_token": "access-token-private",
        "refresh_token": "refresh-token-private",
        "expires_at": 2000,
        "scope": "files.content.read files.content.write",
    }

    vault.save("dropbox-api", credentials)
    stored = (tmp_path / "storage-credentials-dropbox-api.bin").read_bytes()

    assert b"access-token-private" not in stored
    assert b"refresh-token-private" not in stored
    assert b"app-secret-private" not in stored
    assert vault.load("dropbox-api") == {
        **credentials,
        "provider": "dropbox-api",
        "expires_at": 2000.0,
    }

    vault.delete("dropbox-api")
    assert vault.load("dropbox-api") is None


def test_dropbox_refresh_uses_offline_refresh_token_and_caches_new_access_token(tmp_path):
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + raw,
        unprotect=lambda raw: raw.removeprefix(b"sealed:"),
    )
    vault.save("dropbox-api", {
        "client_id": "dbx-app",
        "client_secret": "dbx-secret",
        "access_token": "expired-access",
        "refresh_token": "long-lived-refresh",
        "expires_at": 900,
    })
    transport = FakeTokenTransport([
        HttpResponse(200, {}, json.dumps({
            "access_token": "fresh-access",
            "expires_in": 3600,
            "token_type": "bearer",
            "scope": "files.content.read files.content.write",
        }).encode())
    ])
    manager = OAuthTokenManager(
        "dropbox-api", vault, transport=transport,
        refresh_margin_seconds=120, clock=lambda: 1000,
    )

    assert manager.get_access_token() == "fresh-access"
    assert manager.get_access_token() == "fresh-access"
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request["url"] == "https://api.dropboxapi.com/oauth2/token"
    assert request["body"]["grant_type"] == ["refresh_token"]
    assert request["body"]["refresh_token"] == ["long-lived-refresh"]
    assert request["body"]["client_id"] == ["dbx-app"]
    assert request["body"]["client_secret"] == ["dbx-secret"]

    saved = vault.load("dropbox-api")
    assert saved["access_token"] == "fresh-access"
    assert saved["refresh_token"] == "long-lived-refresh"
    assert saved["expires_at"] == 4600
    assert saved["scope"] == "files.content.read files.content.write"


def test_yandex_refresh_persists_rotated_refresh_token(tmp_path):
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + raw,
        unprotect=lambda raw: raw.removeprefix(b"sealed:"),
    )
    vault.save("yandex-disk", {
        "client_id": "ya-app",
        "client_secret": "ya-secret",
        "access_token": "expired-access",
        "refresh_token": "old-refresh",
        "expires_at": 10,
    })
    transport = FakeTokenTransport([
        HttpResponse(200, {}, json.dumps({
            "access_token": "new-access",
            "refresh_token": "rotated-refresh",
            "expires_in": 7200,
            "token_type": "bearer",
        }).encode())
    ])
    manager = OAuthTokenManager(
        "yandex-disk", vault, transport=transport, clock=lambda: 1000
    )

    assert manager.get_access_token() == "new-access"
    request = transport.requests[0]
    assert request["url"] == "https://oauth.yandex.com/token"
    assert request["body"]["grant_type"] == ["refresh_token"]
    assert request["body"]["refresh_token"] == ["old-refresh"]
    assert request["body"]["client_id"] == ["ya-app"]
    assert request["body"]["client_secret"] == ["ya-secret"]

    saved = vault.load("yandex-disk")
    assert saved["access_token"] == "new-access"
    assert saved["refresh_token"] == "rotated-refresh"
    assert saved["expires_at"] == 8200


def test_snapshot_password_is_validated_and_stored_only_inside_protected_blob(tmp_path):
    def protect(raw):
        return b"sealed:" + bytes(value ^ 0xA7 for value in raw)

    def unprotect(raw):
        return bytes(value ^ 0xA7 for value in raw.removeprefix(b"sealed:"))

    vault = CredentialVault(tmp_path, protect=protect, unprotect=unprotect)
    credentials = {
        "client_id": "provider-app",
        "access_token": "access-token",
        "refresh_token": "refresh-token",
        "expires_at": 2000,
        "snapshot_password": "shared-snapshot-password",
    }

    vault.save("dropbox-api", credentials)
    raw = (tmp_path / "storage-credentials-dropbox-api.bin").read_bytes()
    assert b"shared-snapshot-password" not in raw
    assert b"refresh-token" not in raw
    assert vault.load("dropbox-api")["snapshot_password"] == "shared-snapshot-password"

    with pytest.raises(StorageError, match="12 символов"):
        vault.save("dropbox-api", {**credentials, "snapshot_password": "too-short"})


def test_failed_refresh_does_not_replace_saved_credentials_or_leak_tokens(tmp_path):
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + raw,
        unprotect=lambda raw: raw.removeprefix(b"sealed:"),
    )
    initial = {
        "client_id": "dbx-app",
        "access_token": "old-access-secret",
        "refresh_token": "old-refresh-secret",
        "expires_at": 0,
    }
    vault.save("dropbox-api", initial)
    transport = FakeTokenTransport([
        HttpResponse(400, {}, b'{"error":"invalid_grant","refresh_token":"should-not-leak"}')
    ])
    manager = OAuthTokenManager(
        "dropbox-api", vault, transport=transport, clock=lambda: 1000
    )

    with pytest.raises(StorageError) as error:
        manager.get_access_token()

    assert "old-refresh-secret" not in str(error.value)
    assert "should-not-leak" not in str(error.value)
    assert vault.load("dropbox-api")["refresh_token"] == "old-refresh-secret"


def test_credential_vault_rejects_unknown_provider_and_mismatched_credentials(tmp_path):
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: raw,
        unprotect=lambda raw: raw,
    )
    with pytest.raises(StorageError):
        vault.save("../dropbox", {})
    with pytest.raises(StorageError):
        vault.save("dropbox-api", {
            "provider": "yandex-disk",
            "client_id": "id",
            "access_token": "token",
        })
