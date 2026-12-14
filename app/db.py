"""SQLite storage layer for state snapshots, history, and Web Push subscriptions."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from app.estimator import HistoryPoint
from app.milestones import Platform
from app.state_parser import (
    KindName,
    KindState,
    OfficialState,
    format_utc_iso,
    parse_iso_datetime,
    parse_official_state,
)


@dataclass(frozen=True)
class SubscriptionRecord:
    id: int
    endpoint: str
    kind: KindName
    number: int
    platform: Platform
    p256dh: str
    auth: str
    round: int
    sent_milestones: frozenset[int]


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout=5000;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    round INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    called_up_to INTEGER NOT NULL,
                    distribution_ended INTEGER NOT NULL,
                    guidance_ended INTEGER NOT NULL,
                    sales_ended INTEGER NOT NULL,
                    place TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_history_round_kind_updated
                    ON history (round, kind, updated_at);

                CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    endpoint TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    platform TEXT NOT NULL,
                    p256dh TEXT NOT NULL,
                    auth TEXT NOT NULL,
                    round INTEGER NOT NULL,
                    sent_milestones TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(endpoint, kind, number)
                );

                CREATE INDEX IF NOT EXISTS idx_subs_round_kind
                    ON subscriptions (round, kind);

                CREATE INDEX IF NOT EXISTS idx_subs_endpoint
                    ON subscriptions (endpoint);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ping(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1").fetchone()
            return row is not None and row[0] == 1

    # --- Meta helpers ---

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            """
            INSERT INTO meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def _get_meta(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    @staticmethod
    def _etag_meta_key(url: str | None) -> str:
        if url:
            return f"etag:{url}"
        return "etag"

    def get_etag(self, url: str | None = None) -> str | None:
        key = self._etag_meta_key(url)
        with self._lock:
            return self._get_meta(key)

    def set_etag(self, etag: str | None, url: str | None = None) -> None:
        key = self._etag_meta_key(url)
        with self._lock:
            if etag is None:
                self._conn.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                self._set_meta(key, etag)
            self._conn.commit()

    def get_last_fetch_ok_at(self) -> datetime | None:
        with self._lock:
            raw = self._get_meta("last_fetch_ok_at")
            if not raw:
                return None
            return parse_iso_datetime(raw, "last_fetch_ok_at")

    def set_last_fetch_ok_at(self, dt: datetime) -> None:
        with self._lock:
            self._set_meta("last_fetch_ok_at", format_utc_iso(dt))
            self._conn.commit()

    def get_last_manual_update_at(self) -> datetime | None:
        with self._lock:
            raw = self._get_meta("last_manual_update_at")
            if not raw:
                return None
            return parse_iso_datetime(raw, "last_manual_update_at")

    def set_last_manual_update_at(self, dt: datetime | None) -> None:
        with self._lock:
            if dt is None:
                self._conn.execute("DELETE FROM meta WHERE key = ?", ("last_manual_update_at",))
            else:
                self._set_meta("last_manual_update_at", format_utc_iso(dt))
            self._conn.commit()

    def get_discovered_state_url(self) -> str | None:
        with self._lock:
            raw = self._get_meta("discovered_state_url")
            if not raw:
                return None
            cleaned = raw.strip()
            return cleaned or None

    def set_discovered_state_url(self, url: str | None) -> None:
        with self._lock:
            if url is None or not url.strip():
                self._conn.execute("DELETE FROM meta WHERE key = ?", ("discovered_state_url",))
            else:
                self._set_meta("discovered_state_url", url.strip())
            self._conn.commit()

    def get_latest_state(self) -> OfficialState | None:
        with self._lock:
            raw = self._get_meta("latest_state_json")
            if not raw:
                return None
            return parse_official_state(json.loads(raw))

    def save_state_update(
        self,
        state: OfficialState,
        *,
        changed_kinds: Iterable[KindName],
        round_changed: bool,
        recorded_at: datetime,
    ) -> None:
        """Persist latest state, append changed kinds to history, and clear expired data on round change."""
        now_iso = format_utc_iso(recorded_at)
        with self._lock:
            if round_changed:
                # Reset old-round subscriptions so nobody receives stale notifications
                self._conn.execute("DELETE FROM subscriptions WHERE round < ?", (state.round,))

            self._set_meta("latest_state_json", json.dumps(state.to_api_dict(), ensure_ascii=False))
            self._set_meta("current_round", str(state.round))
            self._set_meta("last_fetch_ok_at", now_iso)

            for kind in changed_kinds:
                ks: KindState = state.kinds[kind]
                # Avoid exact duplicate consecutive rows for same round/kind/updated_at/called_up_to
                last_row = self._conn.execute(
                    """
                    SELECT called_up_to, distribution_ended, guidance_ended, sales_ended, updated_at
                    FROM history
                    WHERE round = ? AND kind = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (state.round, kind),
                ).fetchone()

                ks_updated_iso = format_utc_iso(ks.updated_at)
                if last_row and (
                    last_row["called_up_to"] == ks.called_up_to
                    and bool(last_row["distribution_ended"]) == ks.distribution_ended
                    and bool(last_row["guidance_ended"]) == ks.guidance_ended
                    and bool(last_row["sales_ended"]) == ks.sales_ended
                    and last_row["updated_at"] == ks_updated_iso
                ):
                    continue

                self._conn.execute(
                    """
                    INSERT INTO history (
                        round, kind, called_up_to,
                        distribution_ended, guidance_ended, sales_ended,
                        place, updated_at, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        state.round,
                        kind,
                        ks.called_up_to,
                        int(ks.distribution_ended),
                        int(ks.guidance_ended),
                        int(ks.sales_ended),
                        ks.place,
                        ks_updated_iso,
                        now_iso,
                    ),
                )

            self._conn.commit()

    # --- History queries ---

    def get_round_history(self, round_num: int, kind: KindName) -> list[HistoryPoint]:
        """Return all recorded history points for a given round and kind, ordered chronologically."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT called_up_to, updated_at
                FROM history
                WHERE round = ? AND kind = ?
                ORDER BY updated_at ASC, id ASC
                """,
                (round_num, kind),
            ).fetchall()
        return [
            HistoryPoint(
                called_up_to=int(r["called_up_to"]),
                updated_at=parse_iso_datetime(r["updated_at"], "history.updated_at"),
            )
            for r in rows
        ]

    def get_recent_chart_history(
        self,
        round_num: int,
        kind: KindName,
        now: datetime,
        hours: float = 2.0,
        max_points: int = 120,
    ) -> list[dict[str, object]]:
        """Return last N hours of history for charting, downsampled if needed."""
        all_pts = self.get_round_history(round_num, kind)
        cutoff = now - timedelta(hours=hours)
        recent = [p for p in all_pts if p.updated_at >= cutoff]
        if not recent and all_pts:
            # Keep the latest point so the chart still anchors current state if idle > 2h
            recent = [all_pts[-1]]

        if len(recent) > max_points:
            step = (len(recent) - 1) / (max_points - 1)
            indices = sorted({int(round(i * step)) for i in range(max_points - 1)} | {len(recent) - 1})
            recent = [recent[i] for i in indices]

        return [
            {"calledUpTo": p.called_up_to, "updatedAt": format_utc_iso(p.updated_at)}
            for p in recent
        ]

    # --- Subscriptions ---

    def upsert_subscription(
        self,
        *,
        endpoint: str,
        kind: KindName,
        number: int,
        platform: Platform,
        p256dh: str,
        auth: str,
        round_num: int,
        initial_sent_milestones: Iterable[int],
        now: datetime | None = None,
    ) -> None:
        ts = format_utc_iso(now or datetime.now(timezone.utc))
        sent_json = json.dumps(sorted(set(int(m) for m in initial_sent_milestones)))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO subscriptions (
                    endpoint, kind, number, platform, p256dh, auth,
                    round, sent_milestones, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(endpoint, kind, number) DO UPDATE SET
                    platform = excluded.platform,
                    p256dh = excluded.p256dh,
                    auth = excluded.auth,
                    round = excluded.round,
                    sent_milestones = excluded.sent_milestones,
                    updated_at = excluded.updated_at
                """,
                (endpoint, kind, number, platform, p256dh, auth, round_num, sent_json, ts, ts),
            )
            self._conn.commit()

    def delete_subscription_by_endpoint(
        self,
        endpoint: str,
        kind: KindName | None = None,
        number: int | None = None,
    ) -> int:
        with self._lock:
            if kind is not None and number is not None:
                cur = self._conn.execute(
                    "DELETE FROM subscriptions WHERE endpoint = ? AND kind = ? AND number = ?",
                    (endpoint, kind, number),
                )
            elif kind is not None:
                cur = self._conn.execute(
                    "DELETE FROM subscriptions WHERE endpoint = ? AND kind = ?",
                    (endpoint, kind),
                )
            else:
                cur = self._conn.execute(
                    "DELETE FROM subscriptions WHERE endpoint = ?",
                    (endpoint,),
                )
            self._conn.commit()
            return cur.rowcount

    def delete_subscription_by_id(self, sub_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
            self._conn.commit()

    def expire_subscriptions_for_kind(self, round_num: int, kind: KindName) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM subscriptions WHERE round = ? AND kind = ?",
                (round_num, kind),
            )
            self._conn.commit()
            return cur.rowcount

    @staticmethod
    def _row_to_subscription(r: sqlite3.Row) -> SubscriptionRecord:
        try:
            milestones = frozenset(int(x) for x in json.loads(r["sent_milestones"]))
        except (ValueError, TypeError):
            milestones = frozenset()
        return SubscriptionRecord(
            id=int(r["id"]),
            endpoint=str(r["endpoint"]),
            kind=r["kind"],
            number=int(r["number"]),
            platform=r["platform"],
            p256dh=str(r["p256dh"]),
            auth=str(r["auth"]),
            round=int(r["round"]),
            sent_milestones=milestones,
        )

    def get_subscription_by_endpoint(self, endpoint: str) -> SubscriptionRecord | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, endpoint, kind, number, platform, p256dh, auth, round, sent_milestones
                FROM subscriptions
                WHERE endpoint = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                """,
                (endpoint,),
            ).fetchone()
        if not row:
            return None
        return self._row_to_subscription(row)

    def list_subscriptions(self, round_num: int, kind: KindName) -> list[SubscriptionRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, endpoint, kind, number, platform, p256dh, auth, round, sent_milestones
                FROM subscriptions
                WHERE round = ? AND kind = ?
                """,
                (round_num, kind),
            ).fetchall()

        return [self._row_to_subscription(r) for r in rows]

    def add_sent_milestones(self, sub_id: int, new_milestones: Iterable[int]) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT sent_milestones FROM subscriptions WHERE id = ?",
                (sub_id,),
            ).fetchone()
            if not row:
                return
            try:
                existing = set(int(x) for x in json.loads(row["sent_milestones"]))
            except (ValueError, TypeError):
                existing = set()
            existing.update(int(m) for m in new_milestones)
            self._conn.execute(
                "UPDATE subscriptions SET sent_milestones = ?, updated_at = ? WHERE id = ?",
                (
                    json.dumps(sorted(existing)),
                    format_utc_iso(datetime.now(timezone.utc)),
                    sub_id,
                ),
            )
            self._conn.commit()
