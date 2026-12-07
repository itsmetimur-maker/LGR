"""Тесты локальной парольной защиты LifeGraph."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lifegraph.app import create_app
from lifegraph.auth import AuthError, AuthRateLimitError, LocalAuth
from lifegraph.config import Config


PASSWORD = "correct horse battery"
NEW_PASSWORD = "another correct battery"


def make_auth(tmp_path):
    return LocalAuth(Config(tmp_path / "data"))


def test_password_setup_persists_only_local_hash_and_issues_session(tmp_path):
    cfg = Config(tmp_path / "data")
    auth = LocalAuth(cfg)

    token = auth.setup(PASSWORD, PASSWORD)

    assert auth.enabled is True
    assert auth.is_authenticated(token) is True
    assert auth.path.is_file()
    stored = auth.path.read_text(encoding="utf-8")
    assert PASSWORD not in stored
    assert "hash" in stored and "salt" in stored


def test_setup_rejects_short_or_mismatched_password(tmp_path):
    auth = make_auth(tmp_path)

    with pytest.raises(AuthError, match="не менее"):
        auth.setup("abc", "abc")
    with pytest.raises(AuthError, match="не совпадают"):
        auth.setup(PASSWORD, "different")
    assert auth.enabled is False


def test_four_character_password_is_accepted(tmp_path):
    auth = make_auth(tmp_path)
    token = auth.setup("1234", "1234")
    assert auth.enabled is True
    assert auth.is_authenticated(token) is True


def test_login_lock_and_unlock_sessions(tmp_path):
    auth = make_auth(tmp_path)
    auth.setup(PASSWORD, PASSWORD)

    token = auth.login(PASSWORD)
    assert auth.is_authenticated(token) is True

    auth.lock_all()
    assert auth.is_authenticated(token) is False

    new_token = auth.login(PASSWORD)
    assert auth.is_authenticated(new_token) is True


def test_password_change_invalidates_old_sessions(tmp_path):
    auth = make_auth(tmp_path)
    old_token = auth.setup(PASSWORD, PASSWORD)

    new_token = auth.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)

    assert auth.is_authenticated(old_token) is False
    assert auth.is_authenticated(new_token) is True
    with pytest.raises(AuthError, match="Неверный пароль"):
        auth.login(PASSWORD)
    assert auth.is_authenticated(auth.login(NEW_PASSWORD)) is True


def test_disable_requires_password_and_removes_local_config(tmp_path):
    auth = make_auth(tmp_path)
    token = auth.setup(PASSWORD, PASSWORD)

    with pytest.raises(AuthError, match="Неверный пароль"):
        auth.disable("wrong password")
    assert auth.is_authenticated(token) is True

    auth.disable(PASSWORD)
    assert auth.enabled is False
    assert auth.path.exists() is False
    assert auth.is_authenticated(token) is False


def test_login_is_rate_limited_after_five_failures(tmp_path):
    auth = make_auth(tmp_path)
    auth.setup(PASSWORD, PASSWORD)

    for _ in range(auth.MAX_FAILED_ATTEMPTS):
        with pytest.raises(AuthError, match="Неверный пароль"):
            auth.login("wrong password")
    with pytest.raises(AuthRateLimitError, match="Слишком много"):
        auth.login(PASSWORD)


def test_api_is_closed_until_login_and_after_lock(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "none")
    with TestClient(app) as client:
        assert client.get("/api/auth/status").json() == {
            "enabled": False,
            "authenticated": False,
        }
        assert client.get("/api/state").status_code == 200

        setup = client.post("/api/auth/setup", json={
            "password": PASSWORD,
            "confirmation": PASSWORD,
        })
        assert setup.status_code == 200, setup.text
        token = setup.json()["token"]
        headers = {"X-LGR-Session": token}

        status = client.get("/api/auth/status", headers=headers).json()
        assert status == {"enabled": True, "authenticated": True}
        assert client.get("/api/state").status_code == 401
        assert client.get("/api/state", headers=headers).status_code == 200

        locked = client.post("/api/auth/lock", headers=headers)
        assert locked.status_code == 200, locked.text
        assert client.get("/api/state", headers=headers).status_code == 401


def test_api_login_and_disable(tmp_path):
    cfg = Config(tmp_path / "data")
    app = create_app(cfg, static_dir=tmp_path / "none")
    with TestClient(app) as client:
        setup = client.post("/api/auth/setup", json={
            "password": PASSWORD,
            "confirmation": PASSWORD,
        })
        token = setup.json()["token"]

        wrong = client.post("/api/auth/login", json={"password": "wrong"})
        assert wrong.status_code == 401
        login = client.post("/api/auth/login", json={"password": PASSWORD})
        assert login.status_code == 200
        assert login.json()["token"]

        disabled = client.post(
            "/api/auth/disable",
            headers={"X-LGR-Session": token},
            json={"password": PASSWORD},
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["enabled"] is False
        assert client.get("/api/state").status_code == 200
