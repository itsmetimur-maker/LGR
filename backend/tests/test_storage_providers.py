from __future__ import annotations

import hashlib
import http.client
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph.storage import DropboxApiStorage, StorageConflict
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

def test_storage_key_rejects_parent_traversal():
    from lifegraph.storage.base import normalize_key

    with pytest.raises(ValueError):
        normalize_key("../outside.lgrsync")
    with pytest.raises(ValueError):
        normalize_key("folder/../../outside.lgrsync")
