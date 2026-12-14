"""Configuration and VAPID_SUBJECT validation tests."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from app.config import (
    DEFAULT_POLL_INTERVAL_SEC,
    DEFAULT_STATE_FALLBACK_URL,
    DEFAULT_STATE_URL,
    Settings,
    is_valid_vapid_subject,
    load_settings,
)
from app.main import create_app


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("mailto:admin@example.com", True),
        ("mailto:user.name+tag@sub.example.jp", True),
        ("  mailto:ops@example.com  ", True),
        ("https://zyuuuukak1n.dev", False),
        ("http://example.com", False),
        ("", False),
        ("mailto:", False),
        ("mailto:not-an-email", False),
        ("mailto:@example.com", False),
        ("mailto:user@", False),
        ("mailto:user@exa mple.com", False),
        ("admin@example.com", False),
    ],
)
def test_is_valid_vapid_subject(subject: str, expected: bool):
    assert is_valid_vapid_subject(subject) is expected


def test_load_settings_rejects_https_vapid_subject_with_warning_and_disables_push(
    monkeypatch, caplog, tmp_path
):
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "BTestPublicKey1234567890")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "TestPrivateKey1234567890")
    monkeypatch.setenv("VAPID_SUBJECT", "https://zyuuuukak1n.dev")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "cfg.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = load_settings()

    assert settings.vapid_subject == "https://zyuuuukak1n.dev"
    assert settings.vapid_subject_valid is False
    assert settings.push_enabled is False
    assert any("VAPID_SUBJECT" in rec.message and "mailto:" in rec.message for rec in caplog.records)

    # App must still start up cleanly with push disabled
    app = create_app(settings)
    with TestClient(app) as client:
        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["pushEnabled"] is False

        key_resp = client.get("/api/vapid-public-key")
        assert key_resp.status_code == 200
        assert key_resp.json() == {"enabled": False, "publicKey": ""}

        test_push_resp = client.post(
            "/api/test-push",
            json={"endpoint": "https://fcm.googleapis.com/fcm/send/example-token-123456"},
        )
        assert test_push_resp.status_code == 503


def test_load_settings_accepts_mailto_vapid_subject(monkeypatch, caplog, tmp_path):
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "BTestPublicKey1234567890")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "TestPrivateKey1234567890")
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:ops@example.com")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "cfg_ok.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = load_settings()

    assert settings.vapid_subject_valid is True
    assert settings.push_enabled is True
    assert not any("VAPID_SUBJECT" in rec.message for rec in caplog.records)


def test_settings_direct_construction_with_invalid_subject_disables_push(caplog, tmp_path):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings(
            state_url="https://example.invalid/state.json",
            poll_interval_sec=60,
            db_path=str(tmp_path / "direct.db"),
            root_path="",
            vapid_public_key="BTestPublicKey1234567890",
            vapid_private_key="TestPrivateKey1234567890",
            vapid_subject="https://invalid.example.com",
            log_level="WARNING",
            enable_poller=False,
        )

    assert settings.push_enabled is False
    assert any("VAPID_SUBJECT" in rec.message for rec in caplog.records)


def test_load_settings_default_state_urls(monkeypatch, tmp_path):
    monkeypatch.delenv("STATE_URL", raising=False)
    monkeypatch.delenv("STATE_FALLBACK_URL", raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "urls_default.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    settings = load_settings()
    assert settings.state_url == "https://seiriken-r4rtwwcpbq-an.a.run.app/public/seiriken/state"
    assert (
        settings.state_fallback_url
        == "https://storage.googleapis.com/dai2group-seiriken-public/state.json"
    )
    assert settings.state_urls == (DEFAULT_STATE_URL, DEFAULT_STATE_FALLBACK_URL)


def test_load_settings_state_url_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "urls_override.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    # Override both primary and fallback
    monkeypatch.setenv("STATE_URL", "https://custom-primary.example/state")
    monkeypatch.setenv("STATE_FALLBACK_URL", "https://custom-fallback.example/state.json")
    s1 = load_settings()
    assert s1.state_urls == (
        "https://custom-primary.example/state",
        "https://custom-fallback.example/state.json",
    )

    # Explicitly disable fallback via empty env var
    monkeypatch.setenv("STATE_FALLBACK_URL", "")
    s2 = load_settings()
    assert s2.state_fallback_url == ""
    assert s2.state_urls == ("https://custom-primary.example/state",)

    # Deduplicate when primary and fallback match
    monkeypatch.setenv("STATE_FALLBACK_URL", "https://custom-primary.example/state")
    s3 = load_settings()
    assert s3.state_urls == ("https://custom-primary.example/state",)

    # Empty STATE_URL falls back to default primary URL
    monkeypatch.setenv("STATE_URL", "   ")
    monkeypatch.delenv("STATE_FALLBACK_URL", raising=False)
    s4 = load_settings()
    assert s4.state_urls == (DEFAULT_STATE_URL, DEFAULT_STATE_FALLBACK_URL)


def test_load_settings_default_poll_interval_and_override(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "poll_interval.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    monkeypatch.delenv("POLL_INTERVAL_SEC", raising=False)
    s_default = load_settings()
    assert DEFAULT_POLL_INTERVAL_SEC == 60
    assert s_default.poll_interval_sec == 60

    monkeypatch.setenv("POLL_INTERVAL_SEC", "90")
    assert load_settings().poll_interval_sec == 90

    monkeypatch.setenv("POLL_INTERVAL_SEC", "")
    assert load_settings().poll_interval_sec == 60

    monkeypatch.setenv("POLL_INTERVAL_SEC", "not-an-int")
    assert load_settings().poll_interval_sec == 60


def test_load_settings_admin_token(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "admin_cfg.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    s_unset = load_settings()
    assert s_unset.admin_token == ""
    assert s_unset.admin_enabled is False

    monkeypatch.setenv("ADMIN_TOKEN", "   ")
    s_blank = load_settings()
    assert s_blank.admin_token == ""
    assert s_blank.admin_enabled is False

    monkeypatch.setenv("ADMIN_TOKEN", "REPLACE_WITH_ADMIN_TOKEN")
    s_placeholder = load_settings()
    assert s_placeholder.admin_token == ""
    assert s_placeholder.admin_enabled is False

    monkeypatch.setenv("ADMIN_TOKEN", "  secret-admin-token-123  ")
    s_valid = load_settings()
    assert s_valid.admin_token == "secret-admin-token-123"
    assert s_valid.admin_enabled is True


def test_load_settings_discovery_page_url(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "disc_cfg.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")

    monkeypatch.delenv("DISCOVERY_PAGE_URL", raising=False)
    s_default = load_settings()
    assert s_default.discovery_page_url == "https://dai2group.jp/pages/seiriken"

    monkeypatch.setenv("DISCOVERY_PAGE_URL", "https://custom.example/pages/seiriken")
    s_custom = load_settings()
    assert s_custom.discovery_page_url == "https://custom.example/pages/seiriken"

    monkeypatch.setenv("DISCOVERY_PAGE_URL", "")
    s_disabled = load_settings()
    assert s_disabled.discovery_page_url == ""
