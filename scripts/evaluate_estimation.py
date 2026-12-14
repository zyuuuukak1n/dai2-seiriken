"""Evaluate wait-time estimation accuracy against historical SQLite call records."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import sqlite3
import statistics
import sys
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.estimator import (
    MIN_DATA_POINTS,
    HistoryPoint,
    _extract_progress_points,
    estimate_progress,
    estimate_wait_range_minutes,
)
from app.state_parser import parse_iso_datetime

DEFAULT_TARGET_ROUNDS: tuple[int, ...] = (9, 10, 11)  # round 9: Osaka, round 10/11: Fukuoka
DEFAULT_MIN_SAMPLES = 10
MAX_SEGMENT_GAP_MINUTES = 30.0


@dataclass(frozen=True)
class CandidateConfig:
    name: str
    recent_weight: float
    overall_weight: float


CANDIDATE_CONFIGS: tuple[CandidateConfig, ...] = (
    CandidateConfig(name="70/30 (current)", recent_weight=0.7, overall_weight=0.3),
    CandidateConfig(name="50/50", recent_weight=0.5, overall_weight=0.5),
    CandidateConfig(name="100/0 (regression-only)", recent_weight=1.0, overall_weight=0.0),
)


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """Compute linear-interpolated percentile (0..100) from sorted values."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * (q / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac)


def _split_active_segments(progress: Sequence[HistoryPoint]) -> list[list[HistoryPoint]]:
    """Split a chronological progress series whenever a >30m break occurs."""
    if not progress:
        return []
    segments: list[list[HistoryPoint]] = [[progress[0]]]
    for pt in progress[1:]:
        gap_min = (pt.updated_at - segments[-1][-1].updated_at).total_seconds() / 60.0
        if gap_min > MAX_SEGMENT_GAP_MINUTES:
            segments.append([pt])
        else:
            segments[-1].append(pt)
    return segments


def evaluate_series(
    points: Sequence[HistoryPoint],
    recent_weight: float,
    overall_weight: float,
) -> list[dict[str, float | bool]]:
    """Backtest wait-time estimation on every reachable future point in a round/kind series."""
    progress = _extract_progress_points(points)
    records: list[dict[str, float | bool]] = []

    for segment in _split_active_segments(progress):
        if len(segment) < MIN_DATA_POINTS + 1:
            continue
        for i in range(MIN_DATA_POINTS - 1, len(segment) - 1):
            t_i: datetime = segment[i].updated_at
            est = estimate_progress(
                segment[: i + 1],
                now=t_i,
                recent_weight=recent_weight,
                overall_weight=overall_weight,
            )
            if est.status != "ok" or not est.rate_per_min or est.rate_per_min <= 0:
                continue

            for j in range(i + 1, len(segment)):
                remaining = segment[j].called_up_to - segment[i].called_up_to
                actual_min = (segment[j].updated_at - t_i).total_seconds() / 60.0
                if remaining <= 0 or actual_min <= 0:
                    continue
                pred_min = remaining / est.rate_per_min
                abs_err = abs(pred_min - actual_min)
                wait_range = estimate_wait_range_minutes(est, remaining)
                in_range = bool(wait_range and wait_range[0] <= actual_min <= wait_range[1])
                records.append(
                    {
                        "abs_error_min": abs_err,
                        "signed_error_min": pred_min - actual_min,
                        "actual_min": actual_min,
                        "pred_min": pred_min,
                        "in_range": in_range,
                    }
                )
    return records


def _summarize_records(records: Sequence[dict[str, float | bool]]) -> dict[str, Any]:
    if not records:
        return {
            "sample_count": 0,
            "median_abs_error_min": None,
            "p90_abs_error_min": None,
            "mae_min": None,
            "range_coverage": None,
        }
    errors = sorted(float(r["abs_error_min"]) for r in records)
    in_range_count = sum(1 for r in records if r["in_range"])
    return {
        "sample_count": len(records),
        "median_abs_error_min": round(percentile(errors, 50.0), 3),
        "p90_abs_error_min": round(percentile(errors, 90.0), 3),
        "mae_min": round(statistics.fmean(errors), 3),
        "range_coverage": round(in_range_count / len(records), 4),
    }


def _load_round_series(
    db_path: Path,
    rounds: Sequence[int],
) -> tuple[dict[tuple[int, str], list[HistoryPoint]], int]:
    if not db_path.exists():
        return {}, 0
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        has_history = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history'"
        ).fetchone()
        if not has_history:
            return {}, 0
        placeholders = ",".join("?" for _ in rounds)
        rows = conn.execute(
            f"""
            SELECT round, kind, called_up_to, updated_at
            FROM history
            WHERE round IN ({placeholders})
            ORDER BY round ASC, kind ASC, updated_at ASC, id ASC
            """,
            tuple(int(r) for r in rounds),
        ).fetchall()
    finally:
        conn.close()

    series: dict[tuple[int, str], list[HistoryPoint]] = defaultdict(list)
    for row in rows:
        series[(int(row["round"]), str(row["kind"]))].append(
            HistoryPoint(
                called_up_to=int(row["called_up_to"]),
                updated_at=parse_iso_datetime(row["updated_at"], "history.updated_at"),
            )
        )
    return dict(series), len(rows)


def evaluate_db(
    db_path: str | Path,
    rounds: Sequence[int] = DEFAULT_TARGET_ROUNDS,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict[str, Any]:
    """Evaluate all candidate blend weights across the target rounds in SQLite history."""
    target_path = Path(db_path)
    target_rounds = tuple(int(r) for r in rounds)
    series_map, raw_row_count = _load_round_series(target_path, target_rounds)

    results: list[dict[str, Any]] = []
    for cfg in CANDIDATE_CONFIGS:
        all_records: list[dict[str, float | bool]] = []
        per_round_records: dict[int, list[dict[str, float | bool]]] = defaultdict(list)
        for (round_num, _kind), pts in sorted(series_map.items()):
            recs = evaluate_series(pts, cfg.recent_weight, cfg.overall_weight)
            all_records.extend(recs)
            per_round_records[round_num].extend(recs)

        overall_summary = _summarize_records(all_records)
        per_round_summary = {
            r: _summarize_records(per_round_records.get(r, [])) for r in target_rounds
        }
        results.append(
            {
                "name": cfg.name,
                "recent_weight": cfg.recent_weight,
                "overall_weight": cfg.overall_weight,
                **overall_summary,
                "per_round": per_round_summary,
            }
        )

    max_samples = max((r["sample_count"] for r in results), default=0)
    if max_samples < min_samples:
        recommended = CANDIDATE_CONFIGS[0].name
        sufficient_data = False
        reason = (
            f"評価サンプル不足のため現行設定（{recommended}）を維持"
            f"（必要: {min_samples}件以上, 実績: {max_samples}件, DB履歴行数: {raw_row_count}件）"
        )
    else:
        sufficient_data = True
        valid = [r for r in results if r["sample_count"] > 0]
        # Prefer smallest median error, then smallest p90 error, then current config on exact tie
        best = min(
            valid,
            key=lambda r: (
                float(r["median_abs_error_min"]),
                float(r["p90_abs_error_min"]),
                0 if r["name"] == CANDIDATE_CONFIGS[0].name else 1,
            ),
        )
        recommended = str(best["name"])
        reason = (
            f"誤差最小設定: {recommended}"
            f"（中央値誤差 {best['median_abs_error_min']:.2f}分, "
            f"90パーセンタイル誤差 {best['p90_abs_error_min']:.2f}分, n={best['sample_count']}）"
        )

    return {
        "db_path": str(target_path),
        "rounds": list(target_rounds),
        "raw_row_count": raw_row_count,
        "min_samples": min_samples,
        "sufficient_data": sufficient_data,
        "recommended": recommended,
        "reason": reason,
        "results": results,
    }


def format_report(report: dict[str, Any]) -> str:
    """Format evaluation dictionary as a readable plain-text report."""
    lines = [
        f"DB: {report['db_path']}",
        f"Target rounds: {report['rounds']} (raw history rows: {report['raw_row_count']})",
        "",
    ]
    for item in report["results"]:
        n = item["sample_count"]
        med = f"{item['median_abs_error_min']:.2f}m" if item["median_abs_error_min"] is not None else "N/A"
        p90 = f"{item['p90_abs_error_min']:.2f}m" if item["p90_abs_error_min"] is not None else "N/A"
        cov = f"{item['range_coverage'] * 100:.1f}%" if item["range_coverage"] is not None else "N/A"
        lines.append(
            f"- {item['name']} (recent={item['recent_weight']:.1f}, overall={item['overall_weight']:.1f}): "
            f"samples={n}, median_err={med}, p90_err={p90}, range_cov={cov}"
        )
        for rnd, rsum in item["per_round"].items():
            rmed = (
                f"{rsum['median_abs_error_min']:.2f}m"
                if rsum["median_abs_error_min"] is not None
                else "N/A"
            )
            rp90 = (
                f"{rsum['p90_abs_error_min']:.2f}m"
                if rsum["p90_abs_error_min"] is not None
                else "N/A"
            )
            lines.append(
                f"    round {rnd}: samples={rsum['sample_count']}, median_err={rmed}, p90_err={rp90}"
            )
    lines.append("")
    lines.append(f"Sufficient data: {report['sufficient_data']}")
    lines.append(f"Recommended: {report['recommended']}")
    lines.append(f"Conclusion: {report['reason']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate wait-time estimation accuracy on Osaka (round 9) and Fukuoka (round 10/11)."
    )
    parser.add_argument("--db", default="./data/seiriken.db", help="Path to SQLite database")
    parser.add_argument(
        "--rounds",
        default="9,10,11",
        help="Comma-separated round numbers to evaluate (default: 9,10,11)",
    )
    parser.add_argument(
        "--min-samples",
        type=int,
        default=DEFAULT_MIN_SAMPLES,
        help="Minimum prediction samples required to override current setting (default: 10)",
    )
    args = parser.parse_args(argv)
    rounds = [int(part.strip()) for part in args.rounds.split(",") if part.strip()]
    report = evaluate_db(args.db, rounds=rounds, min_samples=args.min_samples)
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
