"""Pure estimation logic for queue speed (tickets/min) and wait-time range."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Sequence

EstimateStatus = Literal["ok", "measuring", "stalled"]

MIN_DATA_POINTS = 3
STALL_THRESHOLD_MINUTES = 10.0
RECENT_WINDOW_MINUTES = 30.0
RECENT_BLEND_WEIGHT = 0.7
OVERALL_BLEND_WEIGHT = 0.3
MIN_SPREAD = 0.15
MAX_SPREAD = 0.60
DEFAULT_SPREAD = 0.25


@dataclass(frozen=True)
class HistoryPoint:
    called_up_to: int
    updated_at: datetime


@dataclass(frozen=True)
class EstimateResult:
    status: EstimateStatus
    reason_text: str
    rate_per_min: float | None = None
    rate_low_per_min: float | None = None
    rate_high_per_min: float | None = None
    overall_rate_per_min: float | None = None
    recent_rate_per_min: float | None = None
    sample_count: int = 0

    def to_api_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reasonText": self.reason_text,
            "ratePerMin": round(self.rate_per_min, 3) if self.rate_per_min is not None else None,
            "rateLowPerMin": round(self.rate_low_per_min, 3) if self.rate_low_per_min is not None else None,
            "rateHighPerMin": round(self.rate_high_per_min, 3) if self.rate_high_per_min is not None else None,
            "sampleCount": self.sample_count,
        }


def _extract_progress_points(points: Sequence[HistoryPoint]) -> list[HistoryPoint]:
    """Sort chronologically, drop pre-start (<= 0), and collapse duplicate called_up_to."""
    ordered = sorted(points, key=lambda p: p.updated_at)
    progress: list[HistoryPoint] = []
    for pt in ordered:
        if pt.called_up_to <= 0:
            continue
        if not progress or pt.called_up_to != progress[-1].called_up_to:
            progress.append(pt)
    return progress


def _ols_slope(points: Sequence[HistoryPoint]) -> float | None:
    """Compute OLS linear regression slope (tickets per minute)."""
    if len(points) < 2:
        return None
    t0 = points[0].updated_at
    xs = [(p.updated_at - t0).total_seconds() / 60.0 for p in points]
    ys = [float(p.called_up_to) for p in points]

    x_mean = sum(xs) / len(xs)
    y_mean = sum(ys) / len(ys)

    denom = sum((x - x_mean) ** 2 for x in xs)
    if denom <= 1e-9:
        return None
    numer = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    return numer / denom


def _compute_spread(points: Sequence[HistoryPoint]) -> float:
    """Estimate relative velocity variability (coefficient of variation clamped)."""
    interval_rates: list[float] = []
    for prev, curr in zip(points, points[1:]):
        dt_min = (curr.updated_at - prev.updated_at).total_seconds() / 60.0
        dy = curr.called_up_to - prev.called_up_to
        if dt_min > 1e-6 and dy > 0:
            interval_rates.append(dy / dt_min)

    if len(interval_rates) < 2:
        return DEFAULT_SPREAD

    mean_rate = statistics.fmean(interval_rates)
    if mean_rate <= 1e-9:
        return DEFAULT_SPREAD

    stdev_rate = statistics.stdev(interval_rates)
    cv = stdev_rate / mean_rate
    return max(MIN_SPREAD, min(MAX_SPREAD, cv))


def estimate_progress(
    points: Sequence[HistoryPoint],
    now: datetime,
    *,
    recent_weight: float = RECENT_BLEND_WEIGHT,
    overall_weight: float = OVERALL_BLEND_WEIGHT,
) -> EstimateResult:
    """Estimate queue progress rate by blending recent 30m linear regression with overall average."""
    progress = _extract_progress_points(points)
    sample_count = len(progress)

    if sample_count < MIN_DATA_POINTS:
        return EstimateResult(
            status="measuring",
            reason_text="計測中",
            sample_count=sample_count,
        )

    last_point = progress[-1]
    minutes_since_last = (now - last_point.updated_at).total_seconds() / 60.0
    if minutes_since_last >= STALL_THRESHOLD_MINUTES:
        return EstimateResult(
            status="stalled",
            reason_text="進行が止まっています",
            sample_count=sample_count,
        )

    first_point = progress[0]
    total_minutes = (last_point.updated_at - first_point.updated_at).total_seconds() / 60.0
    total_delta = last_point.called_up_to - first_point.called_up_to
    if total_minutes <= 1e-6 or total_delta <= 0:
        return EstimateResult(
            status="stalled",
            reason_text="進行が止まっています",
            sample_count=sample_count,
        )

    overall_rate = total_delta / total_minutes

    window_start = now - timedelta(minutes=RECENT_WINDOW_MINUTES)
    recent_points = [p for p in progress if p.updated_at >= window_start]
    recent_slope = _ols_slope(recent_points) if len(recent_points) >= 2 else None

    if recent_slope is not None and recent_slope > 0:
        blended_rate = (recent_weight * recent_slope) + (overall_weight * overall_rate)
    else:
        blended_rate = overall_rate
        recent_slope = None

    if blended_rate <= 1e-9:
        return EstimateResult(
            status="stalled",
            reason_text="進行が止まっています",
            sample_count=sample_count,
        )

    # Prefer recent points for variability when enough intervals exist; otherwise all progress points
    spread_source = recent_points if len(recent_points) >= 3 else progress
    spread = _compute_spread(spread_source)

    rate_high = blended_rate * (1.0 + spread)
    rate_low = blended_rate / (1.0 + spread)

    return EstimateResult(
        status="ok",
        reason_text="",
        rate_per_min=blended_rate,
        rate_low_per_min=rate_low,
        rate_high_per_min=rate_high,
        overall_rate_per_min=overall_rate,
        recent_rate_per_min=recent_slope,
        sample_count=sample_count,
    )


def estimate_wait_range_minutes(
    estimate: EstimateResult,
    remaining: int,
) -> tuple[int, int] | None:
    """Compute (min_minutes, max_minutes) for a positive remaining ticket count."""
    if remaining <= 0 or estimate.status != "ok":
        return None
    if not estimate.rate_low_per_min or not estimate.rate_high_per_min:
        return None

    min_wait = max(1, int(math.floor(remaining / estimate.rate_high_per_min)))
    max_wait = max(min_wait, int(math.ceil(remaining / estimate.rate_low_per_min)))
    if max_wait == min_wait:
        max_wait = min_wait + 1
    return (min_wait, max_wait)


def format_wait_range_ja(
    estimate: EstimateResult,
    remaining: int,
) -> str:
    """Format Japanese wait-time text such as 'あと約12〜18分'."""
    if remaining <= 0:
        return "呼び出し中です"
    wait_range = estimate_wait_range_minutes(estimate, remaining)
    if wait_range is None:
        return estimate.reason_text or "計測中"
    low, high = wait_range
    return f"あと約{low}〜{high}分"
