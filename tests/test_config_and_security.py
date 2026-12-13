"""Tests for configuration, encryption, allowlist fail-closed, and zero-trading guarantee."""

from pathlib import Path

import pytest

from investment_os.core.config import Settings
from investment_os.core.security import (
    FieldEncryptor,
    SecurityConfigError,
    is_user_authorized,
    validate_allowlist_non_empty,
)


def test_settings_allowed_user_ids_parsing():
    s = Settings(TELEGRAM_ALLOWED_USER_IDS="111111, 222222 ,")
    assert s.allowed_telegram_user_ids == {111111, 222222}


def test_allowlist_fails_closed_when_empty():
    with pytest.raises(SecurityConfigError):
        validate_allowlist_non_empty(set())
    assert is_user_authorized(12345, set()) is False
    assert is_user_authorized(None, {12345}) is False
    assert is_user_authorized(12345, {12345}) is True
    assert is_user_authorized(99999, {12345}) is False


def test_field_encryptor_roundtrip():
    key = FieldEncryptor.generate_key()
    enc = FieldEncryptor(key)
    secret = "3500000"
    token = enc.encrypt(secret)
    assert token != secret
    assert enc.decrypt(token) == secret


def test_field_encryptor_rejects_bad_key():
    with pytest.raises(SecurityConfigError):
        FieldEncryptor("")
    with pytest.raises(SecurityConfigError):
        FieldEncryptor("not-a-valid-fernet-key")


def test_zero_trading_capability_in_source():
    """Ensure no brokerage order-placement or trading API code exists in src/."""
    src_root = Path(__file__).resolve().parents[1] / "src" / "investment_os"
    forbidden_terms = ("place_order", "submit_order", "brokerage_password", "execute_trade")
    for py_file in src_root.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8").lower()
        for term in forbidden_terms:
            assert term not in content, f"Forbidden trading term '{term}' found in {py_file}"
