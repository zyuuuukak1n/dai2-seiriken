"""Pure milestone evaluation and Web Push notification payload builder."""

from __future__ import annotations

from dataclasses import dataclass
from typing import AbstractSet, Any, Literal

from app.estimator import EstimateResult, format_wait_range_ja
from app.state_parser import KindName

Platform = Literal["android", "ios", "other"]

# Ordered from furthest to most urgent; 0 means called (number <= called_up_to)
MILESTONE_THRESHOLDS: tuple[int, ...] = (50, 20, 5, 0)

KIND_LABELS: dict[KindName, str] = {
    "goods": "グッズストア",
    "lottery": "インチキくじ",
}


@dataclass(frozen=True)
class NotificationDecision:
    should_send: bool
    milestone: int | None  # 50, 20, 5, 0 (called), or None for silent Android update
    newly_marked_milestones: tuple[int, ...]
    silent: bool
    renotify: bool
    tag: str
    title: str
    body: str
    remaining: int


def get_initial_passed_milestones(number: int, called_up_to: int) -> list[int]:
    """Milestones already reached at subscription time so we do not retroactively spam."""
    if called_up_to <= 0:
        return []
    remaining = number - called_up_to
    return [m for m in MILESTONE_THRESHOLDS if remaining <= m]


def evaluate_notification(
    *,
    kind: KindName,
    number: int,
    called_up_to: int,
    platform: Platform,
    sent_milestones: AbstractSet[int],
    called_changed: bool,
    estimate: EstimateResult,
) -> NotificationDecision:
    """Determine whether to send a push notification and build its content."""
    remaining = max(0, number - called_up_to) if called_up_to > 0 else number
    tag = f"dai2-seiriken-{kind}-{number}"
    kind_label = KIND_LABELS[kind]

    if called_up_to <= 0 or not called_changed:
        return NotificationDecision(
            should_send=False,
            milestone=None,
            newly_marked_milestones=(),
            silent=True,
            renotify=False,
            tag=tag,
            title="",
            body="",
            remaining=remaining,
        )

    raw_remaining = number - called_up_to
    reached_now = [m for m in MILESTONE_THRESHOLDS if raw_remaining <= m]
    unsent_reached = [m for m in reached_now if m not in sent_milestones]

    wait_text = format_wait_range_ja(estimate, raw_remaining)

    if unsent_reached:
        # Pick the most urgent newly reached milestone (smallest number, e.g. 0 beats 5)
        urgent = min(unsent_reached)
        if urgent == 0:
            title = f"🎉 {kind_label} 呼び出し中！（{number}番）"
            body = f"現在{called_up_to}番まで呼出中・あなたの番号（{number}番）が呼ばれました！"
        else:
            title = f"🔔 {kind_label} あと{remaining}番！（{number}番）"
            body = f"現在{called_up_to}番まで呼出中・{wait_text}"

        return NotificationDecision(
            should_send=True,
            milestone=urgent,
            newly_marked_milestones=tuple(unsent_reached),
            silent=False,
            renotify=True,
            tag=tag,
            title=title,
            body=body,
            remaining=remaining,
        )

    # No new milestone: Android receives silent in-place tag replacement while waiting
    if platform == "android" and raw_remaining > 0:
        title = f"{kind_label} あと{remaining}番（{number}番）"
        body = f"現在{called_up_to}番まで呼出中・{wait_text}"
        return NotificationDecision(
            should_send=True,
            milestone=None,
            newly_marked_milestones=(),
            silent=True,
            renotify=False,
            tag=tag,
            title=title,
            body=body,
            remaining=remaining,
        )

    # iOS/other (or Android already called with no new milestone): do not send
    return NotificationDecision(
        should_send=False,
        milestone=None,
        newly_marked_milestones=(),
        silent=True,
        renotify=False,
        tag=tag,
        title="",
        body="",
        remaining=remaining,
    )


def build_push_payload(
    decision: NotificationDecision,
    *,
    kind: KindName,
    number: int,
    called_up_to: int,
) -> dict[str, Any]:
    """JSON payload consumed by static/sw.js."""
    return {
        "title": decision.title,
        "body": decision.body,
        "tag": decision.tag,
        "silent": decision.silent,
        "renotify": decision.renotify,
        "remaining": decision.remaining,
        "kind": kind,
        "number": number,
        "calledUpTo": called_up_to,
        "milestone": decision.milestone,
        "url": f"./?k={kind}&n={number}",
    }


def build_end_notice_payload(
    *,
    kind: KindName,
    number: int,
    reason: Literal["guidance_ended", "sales_ended"],
    called_up_to: int = 0,
) -> dict[str, Any]:
    """Build a one-time push payload sent before expiring subscriptions on guidanceEnded / salesEnded."""
    kind_label = KIND_LABELS[kind]
    tag = f"dai2-seiriken-{kind}-{number}"
    if reason == "sales_ended":
        title = f"📢 {kind_label} 販売終了"
        body = f"本日の販売は終了しました。（{number}番の通知登録を自動解除しました）"
    else:
        title = f"🎉 {kind_label} 整理券なしで利用可能！"
        body = f"整理券なしで利用できるようになりました。（{number}番の通知登録を自動解除しました）"

    return {
        "title": title,
        "body": body,
        "tag": tag,
        "silent": False,
        "renotify": True,
        "remaining": 0,
        "kind": kind,
        "number": number,
        "calledUpTo": called_up_to,
        "milestone": None,
        "reason": reason,
        "url": f"./?k={kind}&n={number}",
    }
