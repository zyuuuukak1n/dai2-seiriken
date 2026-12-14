"""Unit tests for milestone triggers and Android vs iOS notification behavior."""

from __future__ import annotations

from app.estimator import EstimateResult
from app.milestones import (
    build_end_notice_payload,
    build_push_payload,
    evaluate_notification,
    get_initial_passed_milestones,
)


def ok_estimate() -> EstimateResult:
    return EstimateResult(
        status="ok",
        reason_text="",
        rate_per_min=2.0,
        rate_low_per_min=1.5,
        rate_high_per_min=2.5,
        sample_count=5,
    )


def test_initial_passed_milestones():
    assert get_initial_passed_milestones(200, 100) == []
    assert get_initial_passed_milestones(140, 100) == [50]
    assert get_initial_passed_milestones(115, 100) == [50, 20]
    assert get_initial_passed_milestones(103, 100) == [50, 20, 5]
    assert get_initial_passed_milestones(100, 100) == [50, 20, 5, 0]
    assert get_initial_passed_milestones(10, 0) == []


def test_android_silent_replace_between_milestones():
    decision = evaluate_notification(
        kind="lottery",
        number=200,
        called_up_to=110,
        platform="android",
        sent_milestones=frozenset(),
        called_changed=True,
        estimate=ok_estimate(),
    )
    assert decision.should_send is True
    assert decision.milestone is None
    assert decision.silent is True
    assert decision.renotify is False
    assert decision.tag == "dai2-seiriken-lottery-200"
    assert "現在110番まで呼出中" in decision.body
    assert "あと約" in decision.body


def test_ios_skips_non_milestone_updates():
    decision = evaluate_notification(
        kind="lottery",
        number=200,
        called_up_to=110,
        platform="ios",
        sent_milestones=frozenset(),
        called_changed=True,
        estimate=ok_estimate(),
    )
    assert decision.should_send is False


def test_milestone_triggers_once_with_renotify():
    # Crossing remaining=50
    d1 = evaluate_notification(
        kind="goods",
        number=150,
        called_up_to=100,
        platform="ios",
        sent_milestones=frozenset(),
        called_changed=True,
        estimate=ok_estimate(),
    )
    assert d1.should_send is True
    assert d1.milestone == 50
    assert d1.newly_marked_milestones == (50,)
    assert d1.silent is False
    assert d1.renotify is True
    assert "現在100番まで呼出中" in d1.body
    assert "あと約" in d1.body

    # Next update at remaining=45 (already sent 50) -> iOS silent/skipped
    d2 = evaluate_notification(
        kind="goods",
        number=150,
        called_up_to=105,
        platform="ios",
        sent_milestones=frozenset({50}),
        called_changed=True,
        estimate=ok_estimate(),
    )
    assert d2.should_send is False


def test_jumping_multiple_milestones_sends_most_urgent_only():
    # Jumps directly from remaining=30 to called (remaining=0)
    d = evaluate_notification(
        kind="lottery",
        number=150,
        called_up_to=155,
        platform="android",
        sent_milestones=frozenset({50}),
        called_changed=True,
        estimate=ok_estimate(),
    )
    assert d.should_send is True
    assert d.milestone == 0
    assert set(d.newly_marked_milestones) == {20, 5, 0}
    assert d.renotify is True
    assert d.silent is False
    assert "呼び出し中" in d.title

    payload = build_push_payload(d, kind="lottery", number=150, called_up_to=155)
    assert payload["remaining"] == 0
    assert payload["url"] == "./?k=lottery&n=150"


def test_build_end_notice_payload_guidance_and_sales_ended():
    guidance_payload = build_end_notice_payload(
        kind="lottery",
        number=176,
        reason="guidance_ended",
        called_up_to=150,
    )
    assert "整理券なしで利用できるようになりました" in guidance_payload["body"]
    assert guidance_payload["silent"] is False
    assert guidance_payload["renotify"] is True
    assert guidance_payload["remaining"] == 0
    assert guidance_payload["reason"] == "guidance_ended"
    assert guidance_payload["url"] == "./?k=lottery&n=176"

    sales_payload = build_end_notice_payload(
        kind="goods",
        number=210,
        reason="sales_ended",
        called_up_to=180,
    )
    assert "本日の販売は終了しました" in sales_payload["body"]
    assert sales_payload["silent"] is False
    assert sales_payload["renotify"] is True
    assert sales_payload["remaining"] == 0
    assert sales_payload["reason"] == "sales_ended"
    assert sales_payload["url"] == "./?k=goods&n=210"
