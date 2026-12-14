"""Unit tests for queue progress rate and wait-time range estimation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3

from app.estimator import (
    HistoryPoint,
    estimate_progress,
    estimate_wait_range_minutes,
    format_wait_range_ja,
)
from scripts.evaluate_estimation import evaluate_db

BASE = datetime(2026, 12, 12, 3, 0, 0, tzinfo=timezone.utc)


def pts(pairs: list[tuple[int, float]]) -> list[HistoryPoint]:
    return [HistoryPoint(called_up_to=val, updated_at=BASE + timedelta(minutes=m)) for val, m in pairs]


def test_fewer_than_three_points_returns_measuring():
    points = pts([(0, 0), (10, 5), (20, 10)])  # called_up_to=0 ignored -> only 2 progress points
    res = estimate_progress(points, now=BASE + timedelta(minutes=12))
    assert res.status == "measuring"
    assert res.reason_text == "計測中"
    assert res.rate_per_min is None
    assert estimate_wait_range_minutes(res, 30) is None


def test_stalled_over_ten_minutes_returns_stalled():
    points = pts([(10, 0), (20, 5), (30, 10)])
    res = estimate_progress(points, now=BASE + timedelta(minutes=21))
    assert res.status == "stalled"
    assert res.reason_text == "進行が止まっています"
    assert format_wait_range_ja(res, 20) == "進行が止まっています"


def test_steady_linear_progress_estimates_accurately():
    # Constant 2 tickets/min over 20 minutes
    points = pts([(10, 0), (20, 5), (30, 10), (40, 15), (50, 20)])
    res = estimate_progress(points, now=BASE + timedelta(minutes=22))
    assert res.status == "ok"
    assert res.rate_per_min is not None
    assert abs(res.rate_per_min - 2.0) < 1e-6

    wait_range = estimate_wait_range_minutes(res, remaining=20)
    assert wait_range is not None
    low, high = wait_range
    assert low < 10 < high
    assert format_wait_range_ja(res, 20) == f"あと約{low}〜{high}分"


def test_blends_recent_30m_regression_and_overall_average():
    # Slow early phase (1/min for 60 min: 10 -> 70), then faster recent 30m (4/min: 70 -> 150 over 20 min)
    points = pts([
        (10, 0),
        (40, 30),
        (70, 60),
        (110, 70),
        (150, 80),
    ])
    now = BASE + timedelta(minutes=82)
    res = estimate_progress(points, now=now)
    assert res.status == "ok"
    assert res.overall_rate_per_min is not None
    assert res.recent_rate_per_min is not None
    assert res.rate_per_min is not None
    # Recent slope (~4.0/min) is higher than overall avg (140/80 = 1.75/min)
    assert res.overall_rate_per_min < res.rate_per_min < res.recent_rate_per_min


def test_high_variability_produces_wider_wait_range():
    steady = pts([(10, 0), (20, 5), (30, 10), (40, 15), (50, 20)])
    jittery = pts([(10, 0), (12, 5), (32, 10), (34, 15), (50, 20)])
    now = BASE + timedelta(minutes=21)

    est_steady = estimate_progress(steady, now=now)
    est_jittery = estimate_progress(jittery, now=now)
    r_steady = estimate_wait_range_minutes(est_steady, remaining=40)
    r_jittery = estimate_wait_range_minutes(est_jittery, remaining=40)

    assert r_steady is not None and r_jittery is not None
    assert (r_jittery[1] - r_jittery[0]) > (r_steady[1] - r_steady[0])


def test_duplicate_called_up_to_does_not_reset_stall_or_inflate_count():
    # Flag changed at t=25 without calledUpTo advancing from 30
    points = pts([(10, 0), (20, 5), (30, 10), (30, 25)])
    res = estimate_progress(points, now=BASE + timedelta(minutes=26))
    assert res.status == "stalled"


def test_called_wait_text():
    points = pts([(10, 0), (20, 5), (30, 10)])
    res = estimate_progress(points, now=BASE + timedelta(minutes=12))
    assert format_wait_range_ja(res, remaining=0) == "呼び出し中です"
    assert format_wait_range_ja(res, remaining=-5) == "呼び出し中です"


def test_estimate_progress_custom_blend_weights():
    # Slow early phase (1/min for 60m -> overall=1.75), faster recent 30m (4/min)
    points = pts([(10, 0), (40, 30), (70, 60), (110, 70), (150, 80)])
    now = BASE + timedelta(minutes=82)

    est_70_30 = estimate_progress(points, now=now, recent_weight=0.7, overall_weight=0.3)
    est_50_50 = estimate_progress(points, now=now, recent_weight=0.5, overall_weight=0.5)
    est_100_0 = estimate_progress(points, now=now, recent_weight=1.0, overall_weight=0.0)

    assert est_70_30.rate_per_min is not None
    assert est_50_50.rate_per_min is not None
    assert est_100_0.rate_per_min is not None
    assert est_50_50.rate_per_min < est_70_30.rate_per_min < est_100_0.rate_per_min


def test_evaluate_estimation_insufficient_data_keeps_current(tmp_path):
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round INTEGER NOT NULL,
            kind TEXT NOT NULL,
            called_up_to INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    report = evaluate_db(db_path, rounds=(9, 10, 11), min_samples=10)
    assert report["sufficient_data"] is False
    assert report["recommended"] == "70/30 (current)"
    assert report["raw_row_count"] == 0


def test_evaluate_estimation_compares_candidates_on_osaka_and_fukuoka_rounds(tmp_path):
    db_path = tmp_path / "eval.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round INTEGER NOT NULL,
            kind TEXT NOT NULL,
            called_up_to INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )

    # Round 9 (Osaka): slow early 1/min for 60m, then accelerates to steady 4/min for 30m
    osaka_points = [
        (10, 0), (20, 10), (30, 20), (40, 30), (50, 40), (60, 50), (70, 60),
        (90, 65), (110, 70), (130, 75), (150, 80), (170, 85), (190, 90),
    ]
    # Round 10 & 11 (Fukuoka): similar regime change where recent rate beats overall average
    fukuoka10_points = [
        (5, 0), (15, 10), (25, 20), (35, 30), (45, 40),
        (65, 45), (85, 50), (105, 55), (125, 60), (145, 65),
    ]
    fukuoka11_points = [
        (10, 0), (25, 10), (40, 20), (55, 30),
        (85, 36), (115, 42), (145, 48), (175, 54),
    ]

    for round_num, series in [(9, osaka_points), (10, fukuoka10_points), (11, fukuoka11_points)]:
        for called, mins in series:
            ts = (BASE + timedelta(minutes=mins)).isoformat().replace("+00:00", "Z")
            conn.execute(
                "INSERT INTO history (round, kind, called_up_to, updated_at) VALUES (?, ?, ?, ?)",
                (round_num, "lottery", called, ts),
            )
    conn.commit()
    conn.close()

    report = evaluate_db(db_path, rounds=(9, 10, 11), min_samples=10)
    assert report["sufficient_data"] is True
    assert len(report["results"]) == 3
    names = {r["name"] for r in report["results"]}
    assert names == {"70/30 (current)", "50/50", "100/0 (regression-only)"}
    for item in report["results"]:
        assert item["sample_count"] >= 10
        assert item["median_abs_error_min"] is not None
        assert item["p90_abs_error_min"] is not None
        for r in (9, 10, 11):
            assert item["per_round"][r]["sample_count"] > 0
    assert report["recommended"] in names
