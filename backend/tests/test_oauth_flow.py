from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from lifegraph.storage import (
    CredentialVault,
    StorageError,
    build_authorization_request,
    exchange_authorization_code,
    parse_authorization_response,
)
from lifegraph.storage.http import HttpResponse


class FakeOAuthTransport:
    def __init__(self, response):
        self.response = response
        self.request_data = None

    def request(self, method, url, *, headers=None, body=None, timeout=30):
        self.request_data = {
            "method": method,
            "url": url,
            "headers": dict(headers or {}),
            "body": parse_qs((body or b"").decode("ascii")),
        }
        return self.response


def test_dropbox_authorization_url_uses_pkce_offline_and_registered_redirect():
    request = build_authorization_request(
        "dropbox-api",
        "dropbox-app-id",
        redirect_uri="http://localhost:8769/oauth/callback",
        scopes=("files.content.read", "files.content.write", "files.metadata.read", "files.metadata.write"),
        clock=lambda: 100,
    )
    parsed = urlparse(request.authorization_url)
    query = parse_qs(parsed.query)

    assert parsed.scheme == "https"
    assert parsed.netloc == "www.dropbox.com"
    assert parsed.path == "/oauth2/authorize"
    assert query["client_id"] == ["dropbox-app-id"]
    assert query["response_type"] == ["code"]
    assert query["token_access_type"] == ["offline"]
    assert query["redirect_uri"] == ["http://localhost:8769/oauth/callback"]
    assert query["state"] == [request.state]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == [
        "files.content.read files.content.write files.metadata.read files.metadata.write"
    ]

    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(request.code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert query["code_challenge"] == [challenge]


def test_dropbox_callback_parser_checks_registered_callback_and_state():
    request = build_authorization_request(
        "dropbox-api",
        "dropbox-app-id",
        redirect_uri="http://localhost:8769/oauth/callback",
        clock=lambda: 100,
    )
    code, state = parse_authorization_response(
        request,
        "http://localhost:8769/oauth/callback?code=one-time-code&state=" + request.state,
    )
    assert code == "one-time-code"
    assert state == request.state

    with pytest.raises(StorageError, match="неожиданный адрес"):
        parse_authorization_response(
            request,
            "http://localhost:8770/oauth/callback?code=x&state=y",
        )


def test_authorization_rejects_bad_state_expired_code_and_missing_refresh_token(tmp_path):
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + bytes(value ^ 0xA7 for value in raw),
        unprotect=lambda raw: bytes(value ^ 0xA7 for value in raw.removeprefix(b"sealed:")),
    )
    request = build_authorization_request(
        "dropbox-api",
        "dropbox-app-id",
        redirect_uri="http://localhost:8769/oauth/callback",
        scopes=("files.content.read", "files.content.write"),
        clock=lambda: 100,
    )
    transport = FakeOAuthTransport(HttpResponse(200, {}, json.dumps({
        "access_token": "short-lived-only",
        "expires_in": 3600,
    }).encode()))

    with pytest.raises(StorageError, match="state"):
        exchange_authorization_code(
            request, "code", "wrong-state", vault,
            transport=transport, clock=lambda: 150,
        )
    assert transport.request_data is None

    with pytest.raises(StorageError, match="истёк"):
        exchange_authorization_code(
            request, "code", request.state, vault,
            transport=transport, clock=lambda: 701,
        )
    assert transport.request_data is None

    with pytest.raises(StorageError, match="refresh token"):
        exchange_authorization_code(
            request, "code", request.state, vault,
            transport=transport, clock=lambda: 150,
        )
    assert vault.load("dropbox-api") is None

def test_dropbox_manual_code_flow_uses_pkce_without_redirect_or_state(tmp_path):
    request = build_authorization_request(
        "dropbox-api",
        "dropbox-app-id",
        scopes=("files.content.read", "files.content.write"),
        clock=lambda: 100,
    )
    query = parse_qs(urlparse(request.authorization_url).query)

    assert not request.redirect_uri
    assert request.state is None
    assert "redirect_uri" not in query
    assert "state" not in query
    assert query["token_access_type"] == ["offline"]
    assert query["code_challenge_method"] == ["S256"]
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(request.code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert query["code_challenge"] == [challenge]

    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + bytes(value ^ 0xA7 for value in raw),
        unprotect=lambda raw: bytes(value ^ 0xA7 for value in raw.removeprefix(b"sealed:")),
    )
    transport = FakeOAuthTransport(HttpResponse(200, {}, json.dumps({
        "access_token": "dropbox-access-secret",
        "refresh_token": "dropbox-refresh-secret",
        "expires_in": 14400,
        "scope": "files.content.read files.content.write",
    }).encode()))

    result = exchange_authorization_code(
        request, "one-time-code", None, vault,
        transport=transport, clock=lambda: 200,
    )

    assert result["provider"] == "dropbox-api"
    assert transport.request_data["body"]["code"] == ["one-time-code"]
    assert transport.request_data["body"]["code_verifier"] == [request.code_verifier]
    assert "redirect_uri" not in transport.request_data["body"]
    saved = vault.load("dropbox-api")
    assert saved["refresh_token"] == "dropbox-refresh-secret"


def test_dropbox_oauth_http_error_exposes_only_safe_diagnostics(tmp_path):
    request = build_authorization_request(
        "dropbox-api", "dropbox-app-id", clock=lambda: 100
    )
    vault = CredentialVault(
        tmp_path,
        protect=lambda raw: b"sealed:" + bytes(value ^ 0xA7 for value in raw),
        unprotect=lambda raw: bytes(value ^ 0xA7 for value in raw.removeprefix(b"sealed:")),
    )
    transport = FakeOAuthTransport(HttpResponse(
        400,
        {"x-dropbox-request-id": "dropbox-request-123"},
        json.dumps({
            "error": "invalid_grant",
            "error_description": "Authorization code does not exist or has expired.",
            "access_token": "must-not-appear-in-diagnostics",
        }).encode(),
    ))

    with pytest.raises(StorageError) as caught:
        exchange_authorization_code(
            request, "one-time-code", None, vault,
            transport=transport, clock=lambda: 150,
        )

    message = str(caught.value)
    assert "invalid_grant" in message
    assert "does not exist or has expired" in message
    assert "dropbox-request-123" in message
    assert "must-not-appear-in-diagnostics" not in message

