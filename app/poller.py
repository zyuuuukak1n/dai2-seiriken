"""Background poller with ETag conditional GET and exponential backoff."""

from __future__ import annotations

import asyncio
import email.utils
from html.parser import HTMLParser
import json
import logging
import math
from pathlib import Path
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.db import Database
from app.estimator import estimate_progress
from app.notifier import PushNotifier
from app.state_parser import (
    VALID_KINDS,
    OfficialState,
    StateParseError,
    StateTransition,
    evaluate_state_transition,
    parse_official_state,
)

logger = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300  # 5 minutes
MANUAL_FRESH_SECONDS = 300.0  # 5 minutes
FRESH_DATA_MAX_AGE_SECONDS = 600.0  # 10 minutes
DISCOVERY_INTERVAL_SECONDS = 6 * 3600  # 6 hours
ERROR_LOG_FAILURE_THRESHOLD = 3
DISCOVERY_FAILURE_RETRY_INTERVAL = 3
NO_FALLBACK_STATUS_CODES = frozenset({403, 429})

ADAPTIVE_ACTIVE_CHANGING_SECONDS = 30
ADAPTIVE_ACTIVE_IDLE_SECONDS = 60
ADAPTIVE_OFF_HOURS_SECONDS = 300
RECENT_CHANGE_WINDOW_SECONDS = 600.0  # 10 minutes
MAX_RETRY_AFTER_SECONDS = 3600
JST = timezone(timedelta(hours=9))
DEFAULT_SCHEDULE_PATH = Path(__file__).resolve().parent.parent / "static" / "schedule.json"
_TIME_RANGE_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*[-–〜~]\s*(\d{1,2}):(\d{2})$")


def load_schedule_venues(schedule_path: Path | None = None) -> list[dict[str, Any]]:
    """Load venue timetable entries from static/schedule.json."""
    target = schedule_path or DEFAULT_SCHEDULE_PATH
    try:
        raw = target.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        logger.warning("Failed to load schedule file (%s): %s", target, exc)
        return []
    if not isinstance(data, dict) or not isinstance(data.get("venues"), list):
        return []
    return [v for v in data["venues"] if isinstance(v, dict)]


def is_schedule_operating(venues: list[dict[str, Any]], now: datetime) -> bool:
    """Return True when goods or lottery are in an operating timetable slot in Asia/Tokyo."""
    if not venues:
        return False
    jst_now = now.astimezone(JST)
    date_str = jst_now.strftime("%Y-%m-%d")
    now_min = jst_now.hour * 60 + jst_now.minute

    for venue in venues:
        if venue.get("date") != date_str:
            continue
        items = venue.get("items")
        if not isinstance(items, list):
            continue
        for pair in items:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            time_str = str(pair[0] or "").strip()
            label = str(pair[1] or "")
            if not (("物販" in label or "くじ" in label) and "会員先行くじ" not in label):
                continue
            match = _TIME_RANGE_RE.match(time_str)
            if not match:
                continue
            start_min = int(match.group(1)) * 60 + int(match.group(2))
            end_min = int(match.group(3)) * 60 + int(match.group(4))
            if start_min <= now_min < end_min:
                return True
    return False


def parse_retry_after_seconds(header_value: str | None, now: datetime | None = None) -> int | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date) into positive seconds."""
    if not header_value or not isinstance(header_value, str):
        return None
    raw = header_value.strip()
    if not raw:
        return None
    if re.fullmatch(r"\d+", raw):
        return min(MAX_RETRY_AFTER_SECONDS, max(1, int(raw)))
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    delta = (dt.astimezone(timezone.utc) - ref).total_seconds()
    if delta <= 0:
        return None
    return min(MAX_RETRY_AFTER_SECONDS, max(1, math.ceil(delta)))


class _PublicStateUrlParser(HTMLParser):
    """Extract the first valid data-public-state-url attribute value from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.found_url is not None:
            return
        for attr_name, attr_val in attrs:
            if attr_name.lower() == "data-public-state-url" and attr_val:
                cleaned = attr_val.strip()
                if not cleaned or any(ch.isspace() for ch in cleaned):
                    continue
                parsed = urlparse(cleaned)
                if parsed.scheme == "https" and parsed.netloc:
                    self.found_url = cleaned
                    return


def extract_public_state_url(html: str) -> str | None:
    """Parse official page HTML and extract the `data-public-state-url` https URL."""
    if not html or not isinstance(html, str):
        return None
    parser = _PublicStateUrlParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        return None
    return parser.found_url


class StatePoller:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        notifier: PushNotifier,
        http_client: httpx.AsyncClient | None = None,
        schedule_venues: list[dict[str, Any]] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.notifier = notifier
        self._external_client = http_client
        self._client: httpx.AsyncClient | None = http_client
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._ingest_lock = asyncio.Lock()

        self.schedule_venues: list[dict[str, Any]] = (
            load_schedule_venues() if schedule_venues is None else list(schedule_venues)
        )
        self.consecutive_failures: int = 0
        self.last_error: str | None = None
        self.last_attempt_at: datetime | None = None
        self.last_success_at: datetime | None = db.get_last_fetch_ok_at()
        self.last_manual_update_at: datetime | None = db.get_last_manual_update_at()
        self.last_called_change_at: datetime | None = None
        self._retry_after_seconds: int | None = None
        self.last_source_url: str | None = None
        self.discovery_url: str | None = db.get_discovered_state_url()
        self.last_discovery_at: datetime | None = None
        self._discovery_failed: bool = False
        self.running: bool = False

    @property
    def _manual_fresh_window_seconds(self) -> float:
        return max(MANUAL_FRESH_SECONDS, self.settings.poll_interval_sec * 3.5)

    @property
    def has_fresh_manual_update(self) -> bool:
        if self.last_manual_update_at is None:
            return False
        age = (datetime.now(timezone.utc) - self.last_manual_update_at).total_seconds()
        return age <= self._manual_fresh_window_seconds

    @property
    def is_stale(self) -> bool:
        if self.has_fresh_manual_update:
            return False
        if self.consecutive_failures > 0:
            return True
        if self.last_success_at is None:
            return True
        age = (datetime.now(timezone.utc) - self.last_success_at).total_seconds()
        # Consider stale if no successful poll for > 3.5x effective poll interval (min 90s)
        base_interval = max(self.settings.poll_interval_sec, self.adaptive_interval_seconds())
        return age > max(90.0, base_interval * 3.5)

    @property
    def last_fresh_at(self) -> datetime | None:
        candidates = [dt for dt in (self.last_success_at, self.last_manual_update_at) if dt is not None]
        return max(candidates) if candidates else None

    def is_no_fresh_data(self, now: datetime | None = None) -> bool:
        """Return True when more than 10 minutes have elapsed since the last valid fetch/manual update."""
        ref = now or datetime.now(timezone.utc)
        latest_ok = self.last_fresh_at
        if latest_ok is None:
            return self.db.get_latest_state() is not None
        return (ref - latest_ok).total_seconds() > FRESH_DATA_MAX_AGE_SECONDS

    def candidate_urls(self) -> tuple[str, ...]:
        """Return deduplicated candidate state URLs in priority order."""
        raw_order = (
            (self.settings.state_url, self.settings.state_fallback_url, self.discovery_url)
            if self._discovery_failed
            else (self.discovery_url, self.settings.state_url, self.settings.state_fallback_url)
        )
        urls: list[str] = []
        for candidate in raw_order:
            cleaned = (candidate or "").strip()
            if cleaned and cleaned not in urls:
                urls.append(cleaned)
        return tuple(urls)

    @property
    def current_source_url(self) -> str | None:
        if self.last_source_url:
            return self.last_source_url
        urls = self.candidate_urls()
        return urls[0] if urls else None

    def has_recent_called_change(self, now: datetime | None = None) -> bool:
        """Return True when calledUpTo changed within the last 10 minutes."""
        ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        candidates: list[datetime] = []
        if self.last_called_change_at is not None:
            candidates.append(self.last_called_change_at.astimezone(timezone.utc))

        latest = self.db.get_latest_state()
        if latest is not None:
            for kind in VALID_KINDS:
                pts = self.db.get_round_history(latest.round, kind)
                for idx in range(1, len(pts)):
                    if pts[idx].called_up_to != pts[idx - 1].called_up_to:
                        candidates.append(pts[idx].updated_at.astimezone(timezone.utc))

        if not candidates:
            return False
        latest_change = max(candidates)
        return (ref - latest_change).total_seconds() <= RECENT_CHANGE_WINDOW_SECONDS

    def adaptive_interval_seconds(self, now: datetime | None = None) -> int:
        """Compute adaptive poll interval based on schedule hours and recent progress."""
        if not self.schedule_venues:
            return self.settings.poll_interval_sec
        ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not is_schedule_operating(self.schedule_venues, ref):
            return ADAPTIVE_OFF_HOURS_SECONDS
        if self.has_recent_called_change(ref):
            return ADAPTIVE_ACTIVE_CHANGING_SECONDS
        return ADAPTIVE_ACTIVE_IDLE_SECONDS

    def next_delay_seconds(self, now: datetime | None = None) -> int:
        if self.consecutive_failures <= 0:
            return self.adaptive_interval_seconds(now=now)
        if self._retry_after_seconds is not None:
            return self._retry_after_seconds
        delay = self.settings.poll_interval_sec * (2 ** (self.consecutive_failures - 1))
        return min(max(MAX_BACKOFF_SECONDS, self.settings.poll_interval_sec), delay)

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop_event.clear()
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(10.0),
                headers={"User-Agent": "dai2-seiriken-monitor/1.0"},
                follow_redirects=True,
            )
        self.running = True
        self._task = asyncio.create_task(self._run_loop(), name="state-poller")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.running = False
        if self._external_client is None and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _run_loop(self) -> None:
        logger.info(
            "Poller started (urls=%s, discovery_page=%s, interval=%ss)",
            list(self.candidate_urls()),
            self.settings.discovery_page_url or "(disabled)",
            self.settings.poll_interval_sec,
        )
        if self.settings.discovery_page_url:
            await self.run_discovery(reason="startup")
        while not self._stop_event.is_set():
            await self.poll_once()
            delay = self.next_delay_seconds()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                continue

    async def run_discovery(
        self,
        *,
        reason: str = "manual",
        now: datetime | None = None,
    ) -> str | None:
        """Fetch official page HTML and extract `data-public-state-url`."""
        page_url = (self.settings.discovery_page_url or "").strip()
        if not page_url:
            return None

        client = self._client
        if client is None:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(10.0),
                headers={"User-Agent": "dai2-seiriken-monitor/1.0"},
                follow_redirects=True,
            )
            self._client = client

        self.last_discovery_at = now or datetime.now(timezone.utc)

        try:
            resp = await client.get(page_url)
        except httpx.HTTPError as exc:
            self._discovery_failed = True
            logger.warning(
                "Discovery fetch error (%s, reason=%s): %s; using known URL list %s",
                page_url,
                reason,
                exc,
                list(self.candidate_urls()),
            )
            return None

        if resp.status_code != 200:
            self._discovery_failed = True
            logger.warning(
                "Discovery fetch returned HTTP %d (%s, reason=%s); using known URL list %s",
                resp.status_code,
                page_url,
                reason,
                list(self.candidate_urls()),
            )
            return None

        extracted_url = extract_public_state_url(resp.text)
        if not extracted_url:
            self._discovery_failed = True
            logger.warning(
                "Discovery attribute data-public-state-url not found or invalid (%s, reason=%s); "
                "using known URL list %s",
                page_url,
                reason,
                list(self.candidate_urls()),
            )
            return None

        previous = self.discovery_url or self.last_source_url or self.settings.state_url
        self._discovery_failed = False
        self.discovery_url = extracted_url
        self.db.set_discovered_state_url(extracted_url)
        if extracted_url != previous:
            logger.info(
                "Discovery switched state source URL (%s): %s -> %s",
                reason,
                previous,
                extracted_url,
            )
        else:
            logger.info("Discovery confirmed state source URL (%s): %s", reason, extracted_url)
        return extracted_url

    def _record_failure(self, reason: str) -> None:
        self.consecutive_failures += 1
        self.last_error = reason
        if self.consecutive_failures >= ERROR_LOG_FAILURE_THRESHOLD:
            logger.error(
                "Poll failed %d consecutive times (next_delay=%ds): %s",
                self.consecutive_failures,
                self.next_delay_seconds(),
                reason,
            )
        else:
            logger.warning(
                "Poll failed (failures=%d, next_delay=%ds): %s",
                self.consecutive_failures,
                self.next_delay_seconds(),
                reason,
            )

    async def _commit_accepted_state(
        self,
        *,
        current: OfficialState | None,
        incoming: OfficialState,
        transition: StateTransition,
        now: datetime,
        source_url: str | None,
        new_etag: str | None,
        is_manual: bool,
    ) -> None:
        urls = tuple(dict.fromkeys((*self.candidate_urls(), *self.settings.state_urls)))
        self.db.save_state_update(
            incoming,
            changed_kinds=transition.changed_kinds,
            round_changed=transition.round_changed,
            recorded_at=now,
        )

        if is_manual:
            if current is None or transition.round_changed or transition.changed_kinds:
                for u in urls:
                    self.db.set_etag(None, url=u)
            self.last_manual_update_at = now
            self.db.set_last_manual_update_at(now)
            self.last_success_at = now
            self.last_source_url = "manual"
            logger.info(
                "Manual state update accepted (round=%d, reason=%s, changed=%s)",
                incoming.round,
                transition.reason,
                list(transition.changed_kinds),
            )
        else:
            self.db.set_etag(new_etag, url=source_url)
            if current is None or transition.round_changed or transition.changed_kinds:
                for other_url in urls:
                    if other_url != source_url:
                        self.db.set_etag(None, url=other_url)

            self.consecutive_failures = 0
            self.last_error = None
            self.last_success_at = now
            self.last_source_url = source_url
            self._retry_after_seconds = None
            if self.last_manual_update_at is not None:
                self.last_manual_update_at = None
                self.db.set_last_manual_update_at(None)

        if current is not None and (transition.called_changed_kinds or transition.round_changed):
            self.last_called_change_at = now

        if transition.round_changed:
            logger.info("New round detected: %d (previous subscriptions cleared)", incoming.round)

        # Trigger notifications / expiration for updated kinds (skip notifications on initial cold boot
        # or round change since round change already cleared prior subscriptions)
        if current is not None and not transition.round_changed:
            for kind in VALID_KINDS:
                ks = incoming.kinds[kind]
                called_changed = kind in transition.called_changed_kinds
                history = self.db.get_round_history(incoming.round, kind)
                est = estimate_progress(history, now)
                await self.notifier.process_kind_update(
                    round_num=incoming.round,
                    kind=kind,
                    kind_state=ks,
                    called_changed=called_changed,
                    estimate=est,
                )

    async def ingest_manual_state(
        self,
        payload: Any,
        *,
        now: datetime | None = None,
    ) -> tuple[OfficialState, StateTransition]:
        """Validate and ingest manually pushed state through the same transition/notification pipeline."""
        incoming = parse_official_state(payload, strict=True)
        ts = now or datetime.now(timezone.utc)
        async with self._ingest_lock:
            current = self.db.get_latest_state()
            transition = evaluate_state_transition(current, incoming)
            if not transition.accepted:
                logger.warning(
                    "Discarded manual rollback state (reason=%s, current_round=%s, incoming_round=%s)",
                    transition.reason,
                    current.round if current else None,
                    incoming.round,
                )
                return (current or incoming), transition

            await self._commit_accepted_state(
                current=current,
                incoming=incoming,
                transition=transition,
                now=ts,
                source_url=None,
                new_etag=None,
                is_manual=True,
            )
            return incoming, transition

    async def poll_once(self) -> bool:
        """Fetch official state once (discovery + primary + fallback & per-source ETag). Returns True on healthy check."""
        now = datetime.now(timezone.utc)
        self.last_attempt_at = now
        self._retry_after_seconds = None

        if self.settings.discovery_page_url:
            if self.last_discovery_at is None:
                await self.run_discovery(reason="startup", now=now)
            elif (now - self.last_discovery_at).total_seconds() >= DISCOVERY_INTERVAL_SECONDS:
                await self.run_discovery(reason="periodic", now=now)

        urls = self.candidate_urls()
        if not urls:
            self._record_failure("No state URLs configured")
            return False

        client = self._client
        if client is None:
            client = httpx.AsyncClient(timeout=httpx.Timeout(10.0), follow_redirects=True)
            self._client = client

        current = self.db.get_latest_state()
        errors: list[str] = []
        primary_rollback_reason: str | None = None

        for idx, url in enumerate(urls):
            headers: dict[str, str] = {}
            sent_etag: str | None = None
            if current is not None:
                etag = self.db.get_etag(url=url)
                if etag:
                    headers["If-None-Match"] = etag
                    sent_etag = etag

            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                reason = f"HTTP request error: {exc}"
                errors.append(f"{url}: {reason}")
                if idx + 1 < len(urls):
                    logger.warning("Source poll error (%s): %s; trying fallback", url, reason)
                continue

            if resp.status_code == 304 and sent_etag is not None:
                refreshed_etag = resp.headers.get("ETag")
                if refreshed_etag and refreshed_etag.strip():
                    self.db.set_etag(refreshed_etag.strip(), url=url)
                self.consecutive_failures = 0
                self.last_error = None
                self.last_success_at = now
                self.last_source_url = url
                self._retry_after_seconds = None
                self.db.set_last_fetch_ok_at(now)
                if self.last_manual_update_at is not None:
                    self.last_manual_update_at = None
                    self.db.set_last_manual_update_at(None)
                if idx > 0:
                    logger.info("Poll succeeded via fallback source (304 Not Modified): %s", url)
                return True

            if resp.status_code != 200:
                reason = f"Unexpected HTTP status {resp.status_code}"
                errors.append(f"{url}: {reason}")
                if resp.status_code == 429:
                    retry_after = parse_retry_after_seconds(
                        resp.headers.get("Retry-After"),
                        now=now,
                    )
                    self._retry_after_seconds = retry_after
                    logger.warning(
                        "Source poll received HTTP 429 (%s, Retry-After=%s); skipping fallback and backing off",
                        url,
                        retry_after if retry_after is not None else "none",
                    )
                    break
                if resp.status_code in NO_FALLBACK_STATUS_CODES:
                    logger.warning(
                        "Source poll received HTTP %d (%s); skipping fallback and backing off",
                        resp.status_code,
                        url,
                    )
                    break
                if idx + 1 < len(urls):
                    logger.warning("Source poll failed (%s): %s; trying fallback", url, reason)
                continue

            try:
                payload: Any = resp.json()
                incoming: OfficialState = parse_official_state(payload, strict=False, now=now)
            except (ValueError, StateParseError) as exc:
                reason = f"Invalid state payload: {exc}"
                errors.append(f"{url}: {reason}")
                if idx + 1 < len(urls):
                    logger.warning("Discarding invalid state payload from %s (%s); trying fallback", url, exc)
                else:
                    logger.warning("Discarding invalid state payload from %s (%s); keeping previous state", url, exc)
                continue

            raw_etag = resp.headers.get("ETag")
            new_etag = raw_etag.strip() if raw_etag and raw_etag.strip() else None

            async with self._ingest_lock:
                latest_current = self.db.get_latest_state()
                transition = evaluate_state_transition(latest_current, incoming)
                if not transition.accepted:
                    logger.warning(
                        "Discarded rollback state from %s (reason=%s, current_round=%s, incoming_round=%s)",
                        url,
                        transition.reason,
                        latest_current.round if latest_current else None,
                        incoming.round,
                    )
                    if idx == 0:
                        primary_rollback_reason = transition.reason
                    errors.append(f"{url}: rollback_discarded:{transition.reason}")
                    continue

                await self._commit_accepted_state(
                    current=latest_current,
                    incoming=incoming,
                    transition=transition,
                    now=now,
                    source_url=url,
                    new_etag=new_etag,
                    is_manual=False,
                )

            if idx > 0:
                logger.info("Poll succeeded via fallback source: %s", url)

            return True

        if primary_rollback_reason is not None:
            # Treat rollback on primary as a transient anomaly without overwriting valid state
            self.last_error = f"rollback_discarded:{primary_rollback_reason}"
            return False

        self._record_failure("; ".join(errors) if errors else "All state sources failed")
        if (
            self.settings.discovery_page_url
            and self.consecutive_failures >= DISCOVERY_FAILURE_RETRY_INTERVAL
            and self.consecutive_failures % DISCOVERY_FAILURE_RETRY_INTERVAL == 0
        ):
            await self.run_discovery(reason="consecutive_failures", now=now)
        return False
