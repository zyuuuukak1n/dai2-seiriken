"""Application configuration loaded strictly from environment variables."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_STATE_URL = "https://seiriken-r4rtwwcpbq-an.a.run.app/public/seiriken/state"
DEFAULT_STATE_FALLBACK_URL = "https://storage.googleapis.com/dai2group-seiriken-public/state.json"
DEFAULT_DISCOVERY_PAGE_URL = "https://dai2group.jp/pages/seiriken"
DEFAULT_POLL_INTERVAL_SEC = 60


def _parse_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, value)


def _parse_url(name: str, default: str, *, allow_empty: bool = False) -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    if not cleaned:
        return "" if allow_empty else default
    return cleaned


def _clean_secret(value: str | None) -> str:
    if not value:
        return ""
    cleaned = value.strip()
    if cleaned.startswith("REPLACE_WITH_"):
        return ""
    return cleaned


def is_valid_vapid_subject(subject: str) -> bool:
    """pywebpush requires VAPID 'sub' claim in mailto:<email> format."""
    cleaned = (subject or "").strip()
    if not cleaned.startswith("mailto:"):
        return False
    addr = cleaned[len("mailto:") :]
    if not addr or " " in addr or "@" not in addr:
        return False
    local, domain = addr.split("@", 1)
    return bool(local and domain and "@" not in domain)


@dataclass(frozen=True)
class Settings:
    state_url: str
    poll_interval_sec: int
    db_path: str
    root_path: str
    vapid_public_key: str
    vapid_private_key: str
    vapid_subject: str
    log_level: str
    enable_poller: bool = True
    state_fallback_url: str = ""
    discovery_page_url: str = ""
    admin_token: str = ""

    def __post_init__(self) -> None:
        if not self.vapid_subject_valid:
            logger.warning(
                "Invalid VAPID_SUBJECT (%r): pywebpush requires 'mailto:<email>' format. "
                "Web Push notifications will be disabled.",
                self.vapid_subject,
            )

    @property
    def state_urls(self) -> tuple[str, ...]:
        urls: list[str] = []
        for candidate in (self.state_url, self.state_fallback_url):
            cleaned = (candidate or "").strip()
            if cleaned and cleaned not in urls:
                urls.append(cleaned)
        return tuple(urls)

    @property
    def vapid_subject_valid(self) -> bool:
        return is_valid_vapid_subject(self.vapid_subject)

    @property
    def push_enabled(self) -> bool:
        return bool(
            self.vapid_public_key
            and self.vapid_private_key
            and self.vapid_subject_valid
        )

    @property
    def admin_enabled(self) -> bool:
        return bool(self.admin_token)


def load_settings() -> Settings:
    return Settings(
        state_url=_parse_url("STATE_URL", DEFAULT_STATE_URL, allow_empty=False),
        state_fallback_url=_parse_url(
            "STATE_FALLBACK_URL",
            DEFAULT_STATE_FALLBACK_URL,
            allow_empty=True,
        ),
        discovery_page_url=_parse_url(
            "DISCOVERY_PAGE_URL",
            DEFAULT_DISCOVERY_PAGE_URL,
            allow_empty=True,
        ),
        poll_interval_sec=_parse_int(
            "POLL_INTERVAL_SEC",
            default=DEFAULT_POLL_INTERVAL_SEC,
            minimum=5,
        ),
        db_path=os.getenv("DB_PATH", "./data/seiriken.db").strip(),
        root_path=os.getenv("ROOT_PATH", "").strip(),
        vapid_public_key=_clean_secret(os.getenv("VAPID_PUBLIC_KEY")),
        vapid_private_key=_clean_secret(os.getenv("VAPID_PRIVATE_KEY")),
        vapid_subject=os.getenv("VAPID_SUBJECT", "mailto:admin@example.com").strip(),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        enable_poller=os.getenv("ENABLE_POLLER", "true").strip().lower() not in {"0", "false", "no"},
        admin_token=_clean_secret(os.getenv("ADMIN_TOKEN")),
    )
