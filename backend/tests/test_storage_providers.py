from __future__ import annotations

import hashlib
import http.client
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph.storage import (
    DropboxApiStorage,
    LocalFolderStorage,
    StorageConflict,
    StorageLocked,
    YandexDiskStorage,
)
from lifegraph.storage.http import HttpResponse


class FakeDropboxTransport:
    def __init__(self):
        self.objects = {}
        self.folders = set()
        self.sequence = 0
        self.authorization_headers = []

    def request(self, method, url, *, headers=None, body=None, timeout=30):
        headers = headers or {}
        self.authorization_headers.append(headers.get("Authorization"))
        if url.endswith("/files/create_folder_v2"):
            path = json.loads(body)["path"]
            if path in self.folders:
                return HttpResponse(409, {}, b'{"error":{".tag":"path"}}')
            self.folders.add(path)
            return HttpResponse(200, {}, b'{"metadata":{".tag":"folder"}}')

        if url.endswith("/files/get_metadata"):
            path = json.loads(body)["path"]
            item = self.objects.get(path)
            if item is None:
                return HttpResponse(409, {}, b'{"error":{".tag":"path/not_found"}}')
            return HttpResponse(200, {}, json.dumps(item["meta"]).encode())

        if url.endswith("/files/download"):
            args = json.loads(headers["Dropbox-API-Arg"])
            item = self.objects.get(args["path"])
            if item is None:
                return HttpResponse(409, {}, b'{"error":{".tag":"path/not_found"}}')
            return HttpResponse(
                200,
                {"dropbox-api-result": json.dumps(item["meta"])},
                item["body"],
            )

        if url.endswith("/files/upload"):
            args = json.loads(headers["Dropbox-API-Arg"])
            path = args["path"]
            mode = args["mode"]
            current = self.objects.get(path)
            if mode[".tag"] == "add" and current is not None:
                return HttpResponse(409, {}, b'{"error":{".tag":"path"}}')
            if mode[".tag"] == "update":
                if current is None or current["meta"]["rev"] != mode["update"]:
                    return HttpResponse(409, {}, b'{"error":{".tag":"path"}}')
            self.sequence += 1
            metadata = {
                "rev": f"rev-{self.sequence}",
                "size": len(body),
                "content_hash": hashlib.sha256(body).hexdigest(),
                "server_modified": "2026-12-16T00:00:00Z",
            }
            self.objects[path] = {"meta": metadata, "body": body}
            return HttpResponse(200, {}, json.dumps(metadata).encode())

        raise AssertionError(f"Unexpected Dropbox request: {method} {url}")


class RetryDropboxTransport(FakeDropboxTransport):
    def __init__(self):
        super().__init__()
        self.incomplete_reads_remaining = 0
        self.truncated_bodies_remaining = 0
        self.download_attempts = 0

    def request(self, method, url, *, headers=None, body=None, timeout=30):
        if url.endswith("/files/download"):
            self.download_attempts += 1
            if self.incomplete_reads_remaining:
                self.incomplete_reads_remaining -= 1
                raise http.client.IncompleteRead(b"partial", 100)

        response = super().request(
            method, url, headers=headers, body=body, timeout=timeout
        )
        if url.endswith("/files/download") and self.truncated_bodies_remaining:
            self.truncated_bodies_remaining -= 1
            return HttpResponse(
                response.status, response.headers, response.body[:-1]
            )
        return response


class FakeYandexTransport:
    def __init__(self):
        self.objects = {}
        self.directories = set()
        self.sequence = 0

    def request(self, method, url, *, headers=None, body=None, timeout=30):
        parsed = urlparse(url)
        path = parsed.path
        params = parse_qs(parsed.query)

        if parsed.netloc == "upload.test" and method == "PUT":
            key = unquote(path.lstrip("/"))
            overwrite = params.get("overwrite", ["false"])[0] == "true"
            if key in self.objects and not overwrite:
                return HttpResponse(409, {}, b'{"error":"PathExistsError"}')
            self.sequence += 1
            self.objects[key] = {"body": body or b"", "revision": self.sequence}
            return HttpResponse(201, {}, b"")

        if parsed.netloc == "download.test" and method == "GET":
            key = unquote(path.lstrip("/"))
            item = self.objects.get(key)
            if item is None:
                return HttpResponse(404, {}, b"{}")
            return HttpResponse(200, {}, item["body"])

        if parsed.netloc != "cloud-api.yandex.net":
            raise AssertionError(f"Unexpected Yandex URL: {url}")

        if path.endswith("/resources") and method == "PUT":
            key = params["path"][0]
            if key in self.directories:
                return HttpResponse(409, {}, b'{"error":"DiskPathPointsToExistentDirectoryError"}')
            self.directories.add(key)
            return HttpResponse(201, {}, b"")

        if path.endswith("/resources") and method == "GET":
            key = params["path"][0]
            item = self.objects.get(key)
            if item is None:
                return HttpResponse(404, {}, b'{"error":"DiskNotFoundError"}')
            data = {
                "name": key.rsplit("/", 1)[-1],
                "path": key,
                "size": len(item["body"]),
                "sha256": hashlib.sha256(item["body"]).hexdigest(),
                "revision": item["revision"],
                "modified": "2026-12-16T00:00:00Z",
                "type": "file",
            }
            return HttpResponse(200, {}, json.dumps(data).encode())

        if path.endswith("/resources/download") and method == "GET":
            key = params["path"][0]
            if key not in self.objects:
                return HttpResponse(404, {}, b"{}")
            href = "https://download.test/" + quote_path(key)
            return HttpResponse(200, {}, json.dumps({"href": href}).encode())

        if path.endswith("/resources/upload") and method == "GET":
            key = params["path"][0]
            overwrite = params.get("overwrite", ["false"])[0] == "true"
            if key in self.objects and not overwrite:
                return HttpResponse(409, {}, b'{"error":"DiskPathPointsToExistentFileError"}')
            href = (
                "https://upload.test/" + quote_path(key)
                + "?overwrite=" + ("true" if overwrite else "false")
            )
            return HttpResponse(200, {}, json.dumps({"href": href}).encode())

        if path.endswith("/resources") and method == "DELETE":
            key = params["path"][0]
            self.objects.pop(key, None)
            return HttpResponse(204, {}, b"")

        raise AssertionError(f"Unexpected Yandex request: {method} {url}")


def quote_path(value: str) -> str:
    from urllib.parse import quote
    return quote(value, safe="")


def test_local_folder_provider_is_explicitly_not_multi_device_safe(tmp_path):
    root = tmp_path / "cloud"
    root.mkdir()
    provider = LocalFolderStorage(root)

    assert not provider.capabilities.multi_device_safe
    assert not provider.capabilities.compare_and_swap

    source = tmp_path / "source.bin"
    source.write_bytes(b"first")
    metadata = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                                expected_revision=None)

    replacement = tmp_path / "replacement.bin"
    replacement.write_bytes(b"second")
    updated = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", replacement,
                               expected_revision=metadata.revision)
    assert updated.revision != metadata.revision

    with pytest.raises(StorageConflict):
        provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                         expected_revision=metadata.revision)


def test_dropbox_provider_uses_server_revision_for_compare_and_swap(tmp_path):
    transport = FakeDropboxTransport()
    provider = DropboxApiStorage("test-token", root="/Apps/LifeGraph", transport=transport)
    source = tmp_path / "snapshot.bin"
    source.write_bytes(b"first encrypted snapshot")

    first = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                             expected_revision=None)
    assert first.revision == "rev-1"

    downloaded = tmp_path / "downloaded.bin"
    fetched = provider.download("lifegraph-sync-v1/lifegraph.lgrsync", downloaded)
    assert downloaded.read_bytes() == source.read_bytes()
    assert fetched.revision == first.revision

    source.write_bytes(b"second encrypted snapshot")
    second = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                              expected_revision=first.revision)
    assert second.revision == "rev-2"

    with pytest.raises(StorageConflict):
        provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                         expected_revision=first.revision)

    assert transport.objects["/Apps/LifeGraph/lifegraph-sync-v1/lifegraph.lgrsync"]["body"] == source.read_bytes()
    assert transport.folders == {
        "/Apps", "/Apps/LifeGraph", "/Apps/LifeGraph/lifegraph-sync-v1"
    }



def test_dropbox_download_retries_incomplete_http_reads(tmp_path, monkeypatch):
    monkeypatch.setattr("lifegraph.storage.dropbox.time.sleep", lambda _delay: None)
    transport = RetryDropboxTransport()
    transport.incomplete_reads_remaining = 2
    provider = DropboxApiStorage("test-token", transport=transport)
    source = tmp_path / "snapshot.bin"
    source.write_bytes(b"complete encrypted snapshot")
    provider.publish(
        "lifegraph-sync-v1/lifegraph.lgrsync",
        source,
        expected_revision=None,
    )

    downloaded = tmp_path / "downloaded.bin"
    metadata = provider.download("lifegraph-sync-v1/lifegraph.lgrsync", downloaded)

    assert downloaded.read_bytes() == source.read_bytes()
    assert metadata.size == source.stat().st_size
    assert transport.download_attempts == 3


def test_dropbox_download_retries_truncated_success_response(tmp_path, monkeypatch):
    monkeypatch.setattr("lifegraph.storage.dropbox.time.sleep", lambda _delay: None)
    transport = RetryDropboxTransport()
    transport.truncated_bodies_remaining = 1
    provider = DropboxApiStorage("test-token", transport=transport)
    source = tmp_path / "snapshot.bin"
    source.write_bytes(b"complete encrypted snapshot")
    provider.publish(
        "lifegraph-sync-v1/lifegraph.lgrsync",
        source,
        expected_revision=None,
    )

    downloaded = tmp_path / "downloaded.bin"
    metadata = provider.download("lifegraph-sync-v1/lifegraph.lgrsync", downloaded)

    assert downloaded.read_bytes() == source.read_bytes()
    assert metadata.size == source.stat().st_size
    assert transport.download_attempts == 2


def test_dropbox_adapter_uses_a_fresh_token_supplier_for_each_api_call():
    transport = FakeDropboxTransport()
    tokens = iter(["token-one", "token-two"])
    provider = DropboxApiStorage(lambda: next(tokens), transport=transport)

    assert provider.stat("lifegraph-sync-v1/lifegraph.lgrsync") is None
    assert provider.stat("lifegraph-sync-v1/lifegraph.lgrsync") is None

    assert transport.authorization_headers == [
        "Bearer token-one",
        "Bearer token-two",
    ]


def test_yandex_provider_serializes_writers_and_checks_revision_under_lock(tmp_path):
    transport = FakeYandexTransport()
    provider = YandexDiskStorage(
        "test-token", root="disk:/Apps/LifeGraph", transport=transport,
        device_name="test-device",
    )
    source = tmp_path / "snapshot.bin"
    source.write_bytes(b"first encrypted snapshot")

    first = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                             expected_revision=None)
    assert first.revision == "2"
    assert not any(key.endswith(".lgrsync.lock") for key in transport.objects)

    source.write_bytes(b"second encrypted snapshot")
    second = provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                              expected_revision=first.revision)
    assert second.revision == "4"

    with pytest.raises(StorageConflict):
        provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                         expected_revision=first.revision)

    final = tmp_path / "final.bin"
    provider.download("lifegraph-sync-v1/lifegraph.lgrsync", final)
    assert final.read_bytes() == source.read_bytes()
    assert not any(key.endswith(".lgrsync.lock") for key in transport.objects)
    assert transport.directories == {
        "disk:/Apps", "disk:/Apps/LifeGraph", "disk:/Apps/LifeGraph/lifegraph-sync-v1"
    }


def test_yandex_provider_fails_closed_when_an_orphan_lock_exists(tmp_path):
    transport = FakeYandexTransport()
    provider = YandexDiskStorage(
        "test-token", root="disk:/Apps/LifeGraph", transport=transport,
        device_name="test-device",
    )
    lock_path = "disk:/Apps/LifeGraph/lifegraph-sync-v1/lifegraph.lgrsync.lgr-lock"
    transport.objects[lock_path] = {
        "body": b'{"owner":"another-device","device":"other","created":"2026-12-16T00:00:00Z","protocol":1}',
        "revision": 1,
    }

    source = tmp_path / "snapshot.bin"
    source.write_bytes(b"must not publish")

    with pytest.raises(StorageLocked):
        provider.publish("lifegraph-sync-v1/lifegraph.lgrsync", source,
                         expected_revision=None)

    assert "disk:/Apps/LifeGraph/lifegraph-sync-v1/lifegraph.lgrsync" not in transport.objects
    assert lock_path in transport.objects

    lock_info = provider.inspect_lock("lifegraph-sync-v1/lifegraph.lgrsync")
    assert lock_info["owner"] == "another-device"
    assert lock_info["device"] == "other"
    assert lock_info["created"] == "2026-12-16T00:00:00Z"

    with pytest.raises(StorageLocked, match="ID владельца"):
        provider.remove_stale_lock(
            "lifegraph-sync-v1/lifegraph.lgrsync", "wrong-owner"
        )
    assert lock_path in transport.objects

    provider.remove_stale_lock(
        "lifegraph-sync-v1/lifegraph.lgrsync", "another-device"
    )
    assert lock_path not in transport.objects


def test_storage_key_rejects_parent_traversal():
    from lifegraph.storage.base import normalize_key

    with pytest.raises(ValueError):
        normalize_key("../outside.lgrsync")
    with pytest.raises(ValueError):
        normalize_key("folder/../../outside.lgrsync")
