"""Unit tests for lanzapper.auth."""

from __future__ import annotations

import pytest

from lanzapper.auth import AuthManager, generate_pin, generate_token


def test_generate_token_and_pin_formats() -> None:
    token = generate_token()
    pin = generate_pin()
    assert len(token) == 6
    assert token.isalnum()
    assert token == token.lower()
    assert len(pin) == 4
    assert pin.isdigit()


def test_auth_manager_random_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANZAPPER_TOKEN", raising=False)
    monkeypatch.delenv("LANZAPPER_PIN", raising=False)

    mgr = AuthManager()
    assert len(mgr.token) == 6
    assert len(mgr.pin) == 4
    assert mgr.pin.isdigit()
    assert mgr.require_auth is True


def test_auth_manager_env_and_explicit_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANZAPPER_TOKEN", "envtok")
    monkeypatch.setenv("LANZAPPER_PIN", "1357")

    env_mgr = AuthManager()
    assert env_mgr.token == "envtok"
    assert env_mgr.pin == "1357"

    explicit_mgr = AuthManager(token="k9x2m7", pin="4829")
    assert explicit_mgr.token == "k9x2m7"
    assert explicit_mgr.pin == "4829"


def test_verify_token_pin_and_credentials() -> None:
    mgr = AuthManager(token="k9x2m7", pin="4829", use_env=False)

    assert mgr.verify_token("k9x2m7") is True
    assert mgr.verify_token(" k9x2m7 ") is True
    assert mgr.verify_token("4829") is False
    assert mgr.verify_token("wrong") is False
    assert mgr.verify_token("") is False
    assert mgr.verify_token(None) is False

    assert mgr.verify_pin("4829") is True
    assert mgr.verify_pin(" 4829 ") is True
    assert mgr.verify_pin("k9x2m7") is False
    assert mgr.verify_pin("0000") is False
    assert mgr.verify_pin(None) is False

    assert mgr.verify_credentials(token="k9x2m7") is True
    assert mgr.verify_credentials(pin="4829") is True
    assert mgr.verify_credentials(token="bad", pin="4829") is True
    assert mgr.verify_credentials(token="k9x2m7", pin="bad") is True
    assert mgr.verify_credentials(token="bad", pin="0000") is False
    assert mgr.verify_credentials() is False


def test_auth_disabled_allows_all() -> None:
    mgr = AuthManager(token="k9x2m7", pin="4829", require_auth=False, use_env=False)
    assert mgr.verify_token(None) is True
    assert mgr.verify_token("anything") is True
    assert mgr.verify_pin("wrong") is True
    assert mgr.verify_credentials() is True


def test_extract_token_precedence() -> None:
    mgr = AuthManager(token="abc123", pin="1111", use_env=False)
    assert mgr.extract_token(query_token="qtok") == "qtok"
    assert mgr.extract_token(query_token="qtok", authorization="Bearer btok") == "btok"
    assert (
        mgr.extract_token(
            query_token="qtok",
            header_token="htok",
            authorization="Bearer btok",
        )
        == "htok"
    )
    assert mgr.extract_token(authorization="Basic abc") is None
    assert mgr.extract_token() is None


def test_regenerate_changes_credentials() -> None:
    mgr = AuthManager(token="fixed1", pin="0000", use_env=False)
    new_token, new_pin = mgr.regenerate()
    assert new_token == mgr.token
    assert new_pin == mgr.pin
    assert len(new_token) == 6
    assert len(new_pin) == 4
