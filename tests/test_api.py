"""API, poller, and push delivery integration tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import struct
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pywebpush import WebPushException

from app.config import Settings
from app.main import create_app
from app.state_parser import format_utc_iso, parse_official_state


def make_settings(
    tmp_path,
    *,
    push_enabled: bool = True,
    state_url: str = "https://example.invalid/state.json",
    state_fallback_url: str = "",
    discovery_page_url: str = "",
    poll_interval_sec: int = 60,
    admin_token: str = "",
) -> Settings:
    return Settings(
        state_url=state_url,
        state_fallback_url=state_fallback_url,
        discovery_page_url=discovery_page_url,
        poll_interval_sec=poll_interval_sec,
        db_path=str(tmp_path / "test.db"),
        root_path="",
        vapid_public_key="BTestPublicKey1234567890" if push_enabled else "",
        vapid_private_key="TestPrivateKey1234567890" if push_enabled else "",
        vapid_subject="mailto:test@example.com",
        log_level="WARNING",
        enable_poller=False,
        admin_token=admin_token,
    )


def make_state_json(
    *,
    round_num: int = 9,
    goods_called: int = 140,
    lottery_called: int = 100,
    goods_distribution_ended: bool = False,
    goods_guidance_ended: bool = False,
    goods_sales_ended: bool = False,
    lottery_distribution_ended: bool = False,
    lottery_guidance_ended: bool = False,
    lottery_sales_ended: bool = False,
    updated_at: datetime | None = None,
):
    ts = format_utc_iso(updated_at or datetime.now(timezone.utc))
    return {
        "schemaVersion": 1,
        "round": round_num,
        "kinds": {
            "goods": {
                "calledUpTo": goods_called,
                "distributionEnded": goods_distribution_ended,
                "guidanceEnded": goods_guidance_ended,
                "salesEnded": goods_sales_ended,
                "updatedAt": ts,
                "place": "",
            },
            "lottery": {
                "calledUpTo": lottery_called,
                "distributionEnded": lottery_distribution_ended,
                "guidanceEnded": lottery_guidance_ended,
                "salesEnded": lottery_sales_ended,
                "updatedAt": ts,
                "place": "",
            },
        },
        "updatedAt": ts,
    }


def seed_sample_state(app):
    now = datetime.now(timezone.utc)
    for i, (g, l) in enumerate([(100, 70), (120, 85), (140, 100)]):
        t = now - timedelta(minutes=(2 - i) * 5 + 1)
        st = parse_official_state(make_state_json(goods_called=g, lottery_called=l, updated_at=t))
        app.state.db.save_state_update(
            st,
            changed_kinds=("goods", "lottery"),
            round_changed=False,
            recorded_at=t,
        )
    app.state.poller.last_success_at = now


def test_healthz_and_status_endpoints(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    with TestClient(app) as client:
        h = client.get("/healthz")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"
        assert h.json()["hasData"] is True

        s = client.get("/api/status")
        assert s.status_code == 200
        body = s.json()
        assert body["ready"] is True
        assert body["round"] == 9
        assert body["stale"] is False
        assert body["kinds"]["goods"]["calledUpTo"] == 140
        assert body["kinds"]["lottery"]["calledUpTo"] == 100
        assert body["kinds"]["goods"]["estimate"]["status"] == "ok"
        assert len(body["kinds"]["goods"]["history"]) == 3

        v = client.get("/api/vapid-public-key")
        assert v.status_code == 200
        assert v.json()["enabled"] is True


def test_subscribe_validation_and_unsubscribe(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    valid_sub = {
        "kind": "lottery",
        "number": 176,
        "platform": "android",
        "subscription": {
            "endpoint": "https://fcm.googleapis.com/fcm/send/example-token-123456",
            "keys": {
                "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                "auth": "AuthSecret123456",
            },
        },
    }

    with TestClient(app) as client:
        # Valid subscribe
        r1 = client.post("/api/subscribe", json=valid_sub)
        assert r1.status_code == 200
        assert r1.json()["ok"] is True

        # Upsert same endpoint+kind+number overwrites cleanly (still 1 row)
        r2 = client.post("/api/subscribe", json={**valid_sub, "platform": "ios"})
        assert r2.status_code == 200
        subs = app.state.db.list_subscriptions(9, "lottery")
        assert len(subs) == 1
        assert subs[0].platform == "ios"

        # Invalid kind / out-of-range number / non-https endpoint rejected
        assert client.post("/api/subscribe", json={**valid_sub, "kind": "invalid"}).status_code == 422
        assert client.post("/api/subscribe", json={**valid_sub, "number": 0}).status_code == 422
        assert client.post("/api/subscribe", json={**valid_sub, "number": 100000}).status_code == 422
        bad_ep = {
            **valid_sub,
            "subscription": {**valid_sub["subscription"], "endpoint": "http://insecure.example/push"},
        }
        assert client.post("/api/subscribe", json=bad_ep).status_code == 422

        # Unsubscribe
        u = client.post("/api/unsubscribe", json={"endpoint": valid_sub["subscription"]["endpoint"]})
        assert u.status_code == 200
        assert u.json()["deleted"] == 1
        assert app.state.db.list_subscriptions(9, "lottery") == []


@pytest.mark.asyncio
async def test_poller_etag_stale_backoff_round_reset_and_410_cleanup(tmp_path):
    app = create_app(make_settings(tmp_path))
    now = datetime.now(timezone.utc)
    responses = [
        # 1. Initial 200 with ETag
        httpx.Response(
            200,
            json=make_state_json(round_num=9, lottery_called=100, updated_at=now - timedelta(minutes=2)),
            headers={"ETag": '"etag-1"'},
        ),
        # 2. Conditional GET returns 304 Not Modified
        httpx.Response(304),
        # 3. Invalid schemaVersion -> failure, backoff, keep last valid state
        httpx.Response(200, json={"schemaVersion": 99, "round": 9}),
        # 4. Valid update advancing lottery to 105 -> triggers push (mocked 410 removes dead sub)
        httpx.Response(
            200,
            json=make_state_json(round_num=9, lottery_called=105, updated_at=now - timedelta(minutes=1)),
            headers={"ETag": '"etag-2"'},
        ),
        # 5. Round increases to 10 -> resets subscriptions
        httpx.Response(
            200,
            json=make_state_json(round_num=10, lottery_called=0, goods_called=0, updated_at=now),
            headers={"ETag": '"etag-3"'},
        ),
    ]
    seen_etags: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_etags.append(request.headers.get("If-None-Match"))
        return responses.pop(0)

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    poller = app.state.poller
    poller.schedule_venues = []
    poller._client = client

    # Mock push sender: raise 410 for dead-sub, succeed for live-sub
    sent_endpoints: list[str] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        ep = subscription_info["endpoint"]
        if "dead" in ep:
            err = WebPushException("Gone")
            err.response = SimpleNamespace(status_code=410)
            raise err
        sent_endpoints.append(ep)

    app.state.notifier._sender = fake_webpush

    try:
        # 1. Initial fetch
        assert await poller.poll_once() is True
        assert seen_etags[-1] is None
        assert app.state.db.get_latest_state().kinds["lottery"].called_up_to == 100

        # Add two Android subscriptions on round 9
        app.state.db.upsert_subscription(
            endpoint="https://push.example/dead-sub",
            kind="lottery",
            number=125,
            platform="android",
            p256dh="BP256dhTestKeyValue0123456789ABCDEF",
            auth="AuthSecret123456",
            round_num=9,
            initial_sent_milestones=[50],
        )
        app.state.db.upsert_subscription(
            endpoint="https://push.example/live-sub",
            kind="lottery",
            number=125,
            platform="android",
            p256dh="BP256dhTestKeyValue0123456789ABCDEF",
            auth="AuthSecret123456",
            round_num=9,
            initial_sent_milestones=[50],
        )

        # 2. 304 Not Modified sends If-None-Match
        assert await poller.poll_once() is True
        assert seen_etags[-1] == '"etag-1"'
        assert poller.is_stale is False

        # 3. Invalid schemaVersion -> failure & stale, preserves last valid state
        assert await poller.poll_once() is False
        assert poller.is_stale is True
        assert poller.consecutive_failures == 1
        assert app.state.db.get_latest_state().kinds["lottery"].called_up_to == 100

        # Verify backoff progression (60 -> 120 -> 240 -> 300 -> 300...) and cap at 300s (5 minutes)
        backoff_delays = []
        for failures in (0, 1, 2, 3, 4, 10):
            poller.consecutive_failures = failures
            backoff_delays.append(poller.next_delay_seconds())
        assert backoff_delays == [60, 60, 120, 240, 300, 300]
        poller.consecutive_failures = 1

        # 4. Valid advance -> triggers milestone 20 (125 - 105 = 20); dead-sub deleted on 410
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert sent_endpoints == ["https://push.example/live-sub"]
        remaining_subs = app.state.db.list_subscriptions(9, "lottery")
        assert len(remaining_subs) == 1
        assert remaining_subs[0].endpoint == "https://push.example/live-sub"
        assert 20 in remaining_subs[0].sent_milestones

        # 5. Round increases to 10 -> clears round 9 subscriptions
        assert await poller.poll_once() is True
        assert app.state.db.get_latest_state().round == 10
        assert app.state.db.list_subscriptions(9, "lottery") == []
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_sales_ended_notifies_expires_subscriptions_and_blocks_new(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    sent_messages: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        sent_messages.append(
            {
                "endpoint": subscription_info["endpoint"],
                "payload": json.loads(data),
            }
        )

    app.state.notifier._sender = fake_webpush

    # Register an active goods subscription on round 9
    app.state.db.upsert_subscription(
        endpoint="https://push.example/goods-sub",
        kind="goods",
        number=180,
        platform="ios",
        p256dh="BP256dhTestKeyValue0123456789ABCDEF",
        auth="AuthSecret123456",
        round_num=9,
        initial_sent_milestones=[50],
    )
    assert len(app.state.db.list_subscriptions(9, "goods")) == 1

    # Poller receives salesEnded=True for goods (twice to ensure no duplicate notices)
    now = datetime.now(timezone.utc)
    responses = [
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=100,
                goods_sales_ended=True,
                updated_at=now,
            ),
        ),
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=100,
                goods_sales_ended=True,
                updated_at=now + timedelta(seconds=20),
            ),
        ),
    ]
    transport = httpx.MockTransport(lambda req: responses.pop(0))
    client = httpx.AsyncClient(transport=transport)
    app.state.poller._client = client

    try:
        assert await app.state.poller.poll_once() is True
        assert len(sent_messages) == 1
        assert sent_messages[0]["endpoint"] == "https://push.example/goods-sub"
        assert "本日の販売は終了しました" in sent_messages[0]["payload"]["body"]
        assert sent_messages[0]["payload"]["remaining"] == 0
        assert app.state.db.list_subscriptions(9, "goods") == []

        # Second poll with salesEnded=True sends nothing more
        assert await app.state.poller.poll_once() is True
        assert len(sent_messages) == 1

        with TestClient(app) as api_client:
            resp = api_client.post(
                "/api/subscribe",
                json={
                    "kind": "goods",
                    "number": 200,
                    "platform": "ios",
                    "subscription": {
                        "endpoint": "https://push.example/new-sub-12345",
                        "keys": {
                            "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                            "auth": "AuthSecret123456",
                        },
                    },
                },
            )
            assert resp.status_code == 400
            assert "販売" in resp.json()["detail"]
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_guidance_ended_notifies_free_entry_expires_and_blocks_subscribe(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    sent_messages: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        sent_messages.append(
            {
                "endpoint": subscription_info["endpoint"],
                "payload": json.loads(data),
            }
        )

    app.state.notifier._sender = fake_webpush

    # Register active subscriptions on both lottery and goods
    app.state.db.upsert_subscription(
        endpoint="https://push.example/lottery-sub-1",
        kind="lottery",
        number=150,
        platform="ios",
        p256dh="BP256dhTestKeyValue0123456789ABCDEF",
        auth="AuthSecret123456",
        round_num=9,
        initial_sent_milestones=[50],
    )
    app.state.db.upsert_subscription(
        endpoint="https://push.example/goods-sub-1",
        kind="goods",
        number=180,
        platform="android",
        p256dh="BP256dhTestKeyValue0123456789ABCDEF",
        auth="AuthSecret123456",
        round_num=9,
        initial_sent_milestones=[50],
    )

    now = datetime.now(timezone.utc)
    responses = [
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=100,
                lottery_guidance_ended=True,
                updated_at=now,
            ),
        ),
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=100,
                lottery_guidance_ended=True,
                updated_at=now + timedelta(seconds=20),
            ),
        ),
    ]
    transport = httpx.MockTransport(lambda req: responses.pop(0))
    client = httpx.AsyncClient(transport=transport)
    app.state.poller._client = client

    try:
        # First poll: lottery guidanceEnded=True -> sends 1 notification and expires lottery sub
        assert await app.state.poller.poll_once() is True
        assert len(sent_messages) == 1
        assert sent_messages[0]["endpoint"] == "https://push.example/lottery-sub-1"
        assert "整理券なしで利用できるようになりました" in sent_messages[0]["payload"]["body"]
        assert sent_messages[0]["payload"]["silent"] is False
        assert sent_messages[0]["payload"]["renotify"] is True
        assert sent_messages[0]["payload"]["remaining"] == 0
        assert app.state.db.list_subscriptions(9, "lottery") == []
        # Goods subscription must remain intact
        assert len(app.state.db.list_subscriptions(9, "goods")) == 1

        # Second poll: no duplicate notification sent
        assert await app.state.poller.poll_once() is True
        assert len(sent_messages) == 1

        # Subscribe to guidanceEnded kind -> 400 with "整理券なしで利用できるため通知登録は不要" message
        with TestClient(app) as api_client:
            resp = api_client.post(
                "/api/subscribe",
                json={
                    "kind": "lottery",
                    "number": 200,
                    "platform": "ios",
                    "subscription": {
                        "endpoint": "https://push.example/new-lottery-sub",
                        "keys": {
                            "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                            "auth": "AuthSecret123456",
                        },
                    },
                },
            )
            assert resp.status_code == 400
            detail = resp.json()["detail"]
            assert "整理券なしで利用できるため通知登録は不要" in detail
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_distribution_ended_continues_subscriptions_and_notifications(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    sent_messages: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        sent_messages.append(
            {
                "endpoint": subscription_info["endpoint"],
                "payload": json.loads(data),
            }
        )

    app.state.notifier._sender = fake_webpush

    now = datetime.now(timezone.utc)
    responses = [
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=100,
                lottery_distribution_ended=True,
                updated_at=now,
            ),
        ),
        httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=140,
                lottery_called=120,
                lottery_distribution_ended=True,
                updated_at=now + timedelta(seconds=20),
            ),
        ),
    ]
    transport = httpx.MockTransport(lambda req: responses.pop(0))
    client = httpx.AsyncClient(transport=transport)
    app.state.poller._client = client

    try:
        with TestClient(app) as api_client:
            # Poll 1: distributionEnded=True (guidanceEnded=False, salesEnded=False)
            assert await app.state.poller.poll_once() is True

            # New subscription is still allowed during distributionEnded
            r = api_client.post(
                "/api/subscribe",
                json={
                    "kind": "lottery",
                    "number": 140,
                    "platform": "ios",
                    "subscription": {
                        "endpoint": "https://push.example/dist-ended-sub",
                        "keys": {
                            "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                            "auth": "AuthSecret123456",
                        },
                    },
                },
            )
            assert r.status_code == 200
            assert r.json()["ok"] is True

            # Poll 2: calledUpTo advances from 100 -> 120 (remaining=20 triggers milestone 20)
            assert await app.state.poller.poll_once() is True
            assert len(sent_messages) == 1
            assert sent_messages[0]["payload"]["milestone"] == 20
            assert len(app.state.db.list_subscriptions(9, "lottery")) == 1
    finally:
        await client.aclose()


def test_schedule_json_static_endpoint(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        resp = client.get("/schedule.json")
        assert resp.status_code == 200
        body = resp.json()
        assert body["source"].startswith("https://x.com/dai2group/status/")
        assert len(body["venues"]) == 7
        osaka = next(v for v in body["venues"] if v["city"] == "大阪" and v["date"] == "2026-12-12")
        assert ["10:30-11:00", "会員先行くじ（全公演共通）"] in osaka["items"]
        assert ["11:00-11:10", "整理券配布（ランダム）"] in osaka["items"]
        assert ["17:00-17:45", "大阪2 上映後物販"] in osaka["items"]
        assert any(
            "上映後のインチキくじ" in note and "当日分が残っている場合のみ開催" in note
            for note in body["notes"]
        )


def test_test_push_success_404_rate_limit_and_410_cleanup(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    sent_calls: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        ep = subscription_info["endpoint"]
        if "expired" in ep:
            err = WebPushException("Gone")
            err.response = SimpleNamespace(status_code=410)
            raise err
        if "fail500" in ep:
            err = WebPushException("Server Error")
            err.response = SimpleNamespace(status_code=500)
            raise err
        sent_calls.append(
            {
                "endpoint": ep,
                "data": data,
                "vapid_claims": vapid_claims,
                "ttl": ttl,
            }
        )

    app.state.notifier._sender = fake_webpush

    ep_ok = "https://fcm.googleapis.com/fcm/send/test-ok-token-12345"
    ep_other = "https://fcm.googleapis.com/fcm/send/test-other-token-12345"
    ep_expired = "https://fcm.googleapis.com/fcm/send/test-expired-token-12345"
    ep_fail = "https://fcm.googleapis.com/fcm/send/test-fail500-token-12345"

    def sub_payload(endpoint: str, number: int = 176):
        return {
            "kind": "lottery",
            "number": number,
            "platform": "android",
            "subscription": {
                "endpoint": endpoint,
                "keys": {
                    "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                    "auth": "AuthSecret123456",
                },
            },
        }

    with TestClient(app) as client:
        # Unregistered endpoint -> 404
        r_missing = client.post("/api/test-push", json={"endpoint": ep_ok})
        assert r_missing.status_code == 404

        # Invalid endpoint format -> 422
        r_bad = client.post("/api/test-push", json={"endpoint": "http://insecure.example/123456"})
        assert r_bad.status_code == 422

        # Register subscriptions
        assert client.post("/api/subscribe", json=sub_payload(ep_ok, 176)).status_code == 200
        assert client.post("/api/subscribe", json=sub_payload(ep_other, 180)).status_code == 200
        assert client.post("/api/subscribe", json=sub_payload(ep_expired, 185)).status_code == 200
        assert client.post("/api/subscribe", json=sub_payload(ep_fail, 190)).status_code == 200

        before_milestones = app.state.db.get_subscription_by_endpoint(ep_ok).sent_milestones

        # First test push succeeds
        r1 = client.post("/api/test-push", json={"endpoint": ep_ok})
        assert r1.status_code == 200
        assert r1.json() == {"ok": True, "kind": "lottery", "number": 176}
        assert len(sent_calls) == 1
        assert sent_calls[0]["endpoint"] == ep_ok
        assert sent_calls[0]["vapid_claims"] == {"sub": "mailto:test@example.com"}
        assert "テスト通知" in sent_calls[0]["data"]
        # Milestones must remain untouched by test push
        assert app.state.db.get_subscription_by_endpoint(ep_ok).sent_milestones == before_milestones

        # Immediate second test push for SAME endpoint -> 429 rate limited
        r2 = client.post("/api/test-push", json={"endpoint": ep_ok})
        assert r2.status_code == 429

        # Different endpoint is not rate limited by ep_ok
        r_other = client.post("/api/test-push", json={"endpoint": ep_other})
        assert r_other.status_code == 200
        assert len(sent_calls) == 2

        # Expired (410) removes subscription from DB and returns 410
        r_exp = client.post("/api/test-push", json={"endpoint": ep_expired})
        assert r_exp.status_code == 410
        assert app.state.db.get_subscription_by_endpoint(ep_expired) is None

        # Upstream 500 returns 502 and keeps subscription
        r_fail = client.post("/api/test-push", json={"endpoint": ep_fail})
        assert r_fail.status_code == 502
        assert app.state.db.get_subscription_by_endpoint(ep_fail) is not None


def test_cache_control_headers_for_html_js_css_json_sw_and_images(tmp_path):
    app = create_app(make_settings(tmp_path))
    seed_sample_state(app)

    no_cache_paths = [
        "/",
        "/index.html",
        "/sw.js",
        "/app.js",
        "/app.js?v=22",
        "/queue-canvas.js",
        "/schedule-helper.js",
        "/share-card-layout.js",
        "/styles.css",
        "/styles.css?v=22",
        "/schedule.json",
        "/manifest.json",
        "/api/status",
        "/api/state",
        "/api/health",
        "/api/vapid-public-key",
        "/healthz",
    ]
    image_paths = [
        "/icon-180-v2.png",
        "/icon-192-v2.png",
        "/icon-512-v2.png",
        "/ogp.jpg",
        "/ogp.jpg?v=3",
    ]

    with TestClient(app) as client:
        for path in no_cache_paths:
            resp = client.get(path)
            assert resp.status_code == 200, f"Unexpected status for {path}: {resp.status_code}"
            assert resp.headers.get("cache-control") == "no-cache", (
                f"Expected Cache-Control: no-cache for {path}, got {resp.headers.get('cache-control')!r}"
            )

        # Conditional GET (304 Not Modified) for static JS/JSON also preserves Cache-Control: no-cache
        for path in ("/app.js", "/schedule.json"):
            initial = client.get(path)
            etag = initial.headers.get("etag")
            assert etag
            not_mod = client.get(path, headers={"If-None-Match": etag})
            assert not_mod.status_code == 304
            assert not_mod.headers.get("cache-control") == "no-cache"

        # Static images keep default behavior (no Cache-Control: no-cache forced)
        for path in image_paths:
            resp = client.get(path)
            assert resp.status_code == 200
            assert resp.headers.get("cache-control") is None


def test_index_html_asset_version_and_sw_update_via_cache(tmp_path, monkeypatch):
    import app.main as app_main

    app = create_app(make_settings(tmp_path))
    expected_v = app_main.ASSET_VERSION

    with TestClient(app) as client:
        for path in ("/", "/index.html"):
            resp = client.get(path)
            assert resp.status_code == 200
            html = resp.text
            assert "__ASSET_VERSION__" not in html
            for asset in (
                "manifest.json",
                "styles.css",
                "share-card-layout.js",
                "queue-canvas.js",
                "schedule-helper.js",
                "app.js",
            ):
                assert f"./{asset}?v={expected_v}" in html

        # Updating single constant ASSET_VERSION updates all script/link queries
        monkeypatch.setattr(app_main, "ASSET_VERSION", "99")
        resp_bumped = client.get("/")
        assert resp_bumped.status_code == 200
        assert "./styles.css?v=99" in resp_bumped.text
        assert "./app.js?v=99" in resp_bumped.text

        # Service Worker registration specifies updateViaCache: "none"
        sw_reg_js = client.get("/app.js").text
        assert 'updateViaCache: "none"' in sw_reg_js


def test_ogp_meta_tags_and_jpeg_asset(tmp_path):
    app = create_app(make_settings(tmp_path))

    with TestClient(app) as client:
        html = client.get("/").text
        assert (
            '<meta property="og:image" content="https://zyuuuukak1n.dev/dai2-seiriken/ogp.jpg?v=3">'
            in html
        )
        assert '<meta property="og:image:type" content="image/jpeg">' in html
        assert '<meta property="og:image:width" content="1200">' in html
        assert '<meta property="og:image:height" content="630">' in html
        assert (
            '<meta name="twitter:image" content="https://zyuuuukak1n.dev/dai2-seiriken/ogp.jpg?v=3">'
            in html
        )
        assert "ogp.png" not in html

        ogp_resp = client.get("/ogp.jpg?v=3")
        assert ogp_resp.status_code == 200
        assert ogp_resp.headers.get("content-type") == "image/jpeg"
        assert ogp_resp.content[:3] == b"\xff\xd8\xff"

        assert client.get("/ogp.png").status_code == 404


def test_pwa_icons_manifest_and_theme_colors(tmp_path):
    app = create_app(make_settings(tmp_path))

    with TestClient(app) as client:
        html = client.get("/").text
        assert '<meta name="theme-color" content="#0e241c">' in html
        assert '<link rel="icon" type="image/png" sizes="192x192" href="./icon-192-v2.png">' in html
        assert '<link rel="apple-touch-icon" sizes="180x180" href="./icon-180-v2.png">' in html
        assert "icon-192.png" not in html
        assert "icon-512.png" not in html

        manifest_resp = client.get("/manifest.json")
        assert manifest_resp.status_code == 200
        manifest = manifest_resp.json()
        assert manifest["theme_color"] == "#0e241c"
        assert manifest["background_color"] == "#0e241c"

        icons = manifest["icons"]
        icon_entries = {(item["src"], item["sizes"], item["type"], item["purpose"]) for item in icons}
        assert icon_entries == {
            ("./icon-192-v2.png", "192x192", "image/png", "any"),
            ("./icon-192-v2.png", "192x192", "image/png", "maskable"),
            ("./icon-512-v2.png", "512x512", "image/png", "any"),
            ("./icon-512-v2.png", "512x512", "image/png", "maskable"),
        }

        sw_js = client.get("/sw.js").text
        assert "icon-192-v2.png" in sw_js
        assert "icon-192.png" not in sw_js

        for path, expected_size in (
            ("/icon-180-v2.png", (180, 180)),
            ("/icon-192-v2.png", (192, 192)),
            ("/icon-512-v2.png", (512, 512)),
        ):
            resp = client.get(path)
            assert resp.status_code == 200
            assert resp.headers.get("content-type") == "image/png"
            assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"
            width, height = struct.unpack(">II", resp.content[16:24])
            assert (width, height) == expected_size

        assert client.get("/icon-192.png").status_code == 404
        assert client.get("/icon-512.png").status_code == 404


@pytest.mark.asyncio
async def test_poller_dual_source_primary_without_etag_uses_plain_get(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(tmp_path, state_url=primary_url, state_fallback_url=fallback_url)
    )
    now = datetime.now(timezone.utc)
    seen_requests: list[tuple[str, str | None]] = []
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        url_str = str(request.url)
        seen_requests.append((url_str, request.headers.get("If-None-Match")))
        assert url_str == primary_url, "Fallback must not be called when primary succeeds"
        call_count += 1
        return httpx.Response(
            200,
            json=make_state_json(
                round_num=9,
                goods_called=100 + call_count * 10,
                lottery_called=50 + call_count * 5,
                updated_at=now + timedelta(seconds=call_count * 20),
            ),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        assert await poller.poll_once() is True
        assert await poller.poll_once() is True
        assert seen_requests == [
            (primary_url, None),
            (primary_url, None),
        ]
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.last_source_url == primary_url
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 120
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_dual_source_fallback_on_non_200_timeout_and_invalid_payload(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(tmp_path, state_url=primary_url, state_fallback_url=fallback_url)
    )
    now = datetime.now(timezone.utc)
    step = 0
    seen_requests: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        seen_requests.append((url_str, request.headers.get("If-None-Match")))

        if step == 1:
            # Primary 500 -> fallback 200 with ETag
            if url_str == primary_url:
                return httpx.Response(500)
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=100, updated_at=now - timedelta(minutes=3)),
                headers={"ETag": '"fb-etag-1"'},
            )

        if step == 2:
            # Primary ReadTimeout -> fallback 304 using fallback ETag
            if url_str == primary_url:
                raise httpx.ReadTimeout("timed out")
            return httpx.Response(304)

        if step == 3:
            # Primary invalid schema -> fallback 200 with newer state & new ETag
            if url_str == primary_url:
                return httpx.Response(200, json={"schemaVersion": 999, "bad": True})
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=115, updated_at=now - timedelta(minutes=2)),
                headers={"ETag": '"fb-etag-2"'},
            )

        if step == 4:
            # Primary recovers (no ETag) -> must NOT receive fallback ETag; clears fallback ETag
            assert url_str == primary_url
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=130, updated_at=now - timedelta(minutes=1)),
            )

        if step == 5:
            # Primary 404 -> fallback gets plain GET (old ETag cleared after primary updated state)
            if url_str == primary_url:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=140, updated_at=now),
                headers={"ETag": '"fb-etag-3"'},
            )

        raise AssertionError(f"Unexpected step {step}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        step = 1
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.last_source_url == fallback_url
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 100

        step = 2
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert seen_requests[-1] == (fallback_url, '"fb-etag-1"')

        step = 3
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 115

        step = 4
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.last_source_url == primary_url
        assert seen_requests[-1] == (primary_url, None)
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 130

        step = 5
        assert await poller.poll_once() is True
        assert seen_requests[-1] == (fallback_url, None)
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 140
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_dual_source_both_fail_becomes_stale_and_backs_off(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(tmp_path, state_url=primary_url, state_fallback_url=fallback_url)
    )
    now = datetime.now(timezone.utc)
    mode = "ok_initial"

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if mode == "ok_initial":
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=120, updated_at=now - timedelta(minutes=2)),
            )
        if mode == "both_http_fail":
            if url_str == primary_url:
                return httpx.Response(503)
            return httpx.Response(404)
        if mode == "timeout_and_bad_json":
            if url_str == primary_url:
                raise httpx.ConnectTimeout("connect timeout")
            return httpx.Response(200, content=b"<html>error</html>", headers={"Content-Type": "text/html"})
        if mode == "recover":
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=125, updated_at=now),
            )
        raise AssertionError(mode)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller.schedule_venues = []
    poller._client = client

    try:
        assert await poller.poll_once() is True
        assert poller.is_stale is False

        mode = "both_http_fail"
        assert await poller.poll_once() is False
        assert poller.is_stale is True
        assert poller.consecutive_failures == 1
        assert poller.next_delay_seconds() == 60
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 120

        mode = "timeout_and_bad_json"
        assert await poller.poll_once() is False
        assert poller.is_stale is True
        assert poller.consecutive_failures == 2
        assert poller.next_delay_seconds() == 120
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 120

        mode = "recover"
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.next_delay_seconds() == 60
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 125
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_dual_source_rollback_protection_and_legacy_etag_isolation(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(tmp_path, state_url=primary_url, state_fallback_url=fallback_url)
    )
    # Seed a legacy global ETag from pre-dual-source DBs; must NOT be sent to primary
    app.state.db.set_etag('"legacy-gcs-etag"')

    now = datetime.now(timezone.utc)
    seen_etags: list[tuple[str, str | None]] = []
    phase = "init"

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        seen_etags.append((url_str, request.headers.get("If-None-Match")))

        if phase == "init":
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=50, updated_at=now - timedelta(minutes=3)),
                headers={"ETag": '"p-etag-1"'},
            )
        if phase == "primary_drops_etag":
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=55, updated_at=now - timedelta(minutes=2)),
            )
        if phase == "primary_plain_get_check":
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=55, updated_at=now - timedelta(minutes=2)),
            )
        if phase == "primary_rollback_fallback_404":
            if url_str == primary_url:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=9, goods_called=200, updated_at=now),
                )
            return httpx.Response(404)
        if phase == "primary_rollback_fallback_valid":
            if url_str == primary_url:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=9, goods_called=200, updated_at=now),
                )
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=60, updated_at=now - timedelta(minutes=1)),
            )
        if phase == "primary_500_fallback_rollback":
            if url_str == primary_url:
                return httpx.Response(500)
            return httpx.Response(
                200,
                json=make_state_json(round_num=9, goods_called=200, updated_at=now),
            )
        raise AssertionError(phase)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        # Legacy ETag is ignored on first request to primary
        phase = "init"
        assert await poller.poll_once() is True
        assert seen_etags[-1] == (primary_url, None)

        # Primary sent ETag "p-etag-1", so next poll uses it; response omits ETag -> cleared
        phase = "primary_drops_etag"
        assert await poller.poll_once() is True
        assert seen_etags[-1] == (primary_url, '"p-etag-1"')

        # After ETag omitted, next poll uses plain GET without If-None-Match
        phase = "primary_plain_get_check"
        assert await poller.poll_once() is True
        assert seen_etags[-1] == (primary_url, None)

        # Primary returns rolled-back round 9 & fallback is 404 -> discarded, state preserved
        phase = "primary_rollback_fallback_404"
        assert await poller.poll_once() is False
        assert poller.last_error == "rollback_discarded:round_rollback"
        assert app.state.db.get_latest_state().round == 10
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 55

        # Primary returns rolled-back round 9 & fallback returns valid round 10 -> accepted from fallback
        phase = "primary_rollback_fallback_valid"
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert app.state.db.get_latest_state().round == 10
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 60

        # Primary returns 500 & fallback returns stale rolled-back round 9 -> recorded as failure (stale)
        phase = "primary_500_fallback_rollback"
        assert await poller.poll_once() is False
        assert poller.is_stale is True
        assert poller.consecutive_failures == 1
        assert app.state.db.get_latest_state().round == 10
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 60
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_403_skips_fallback_backs_off_to_5min_and_recovers_to_60s(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(tmp_path, state_url=primary_url, state_fallback_url=fallback_url)
    )
    now = datetime.now(timezone.utc)
    mode = "init"
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        requested_urls.append(url_str)

        if mode == "init":
            assert url_str == primary_url
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=80,
                    lottery_called=40,
                    updated_at=now - timedelta(minutes=3),
                ),
            )

        if mode == "primary_403":
            assert url_str == primary_url, "Fallback must NOT be called when primary returns 403"
            return httpx.Response(403)

        if mode == "primary_recover":
            assert url_str == primary_url
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=90,
                    lottery_called=45,
                    updated_at=now - timedelta(minutes=1),
                ),
            )

        if mode == "primary_404_fallback_ok":
            if url_str == primary_url:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=95,
                    lottery_called=50,
                    updated_at=now,
                ),
            )

        raise AssertionError(f"Unexpected mode {mode}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller.schedule_venues = []
    poller._client = client

    try:
        # Initial success at normal 60s interval
        mode = "init"
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.next_delay_seconds() == 60
        assert requested_urls == [primary_url]

        # Consecutive 403s on primary: never hit fallback, exponential backoff capped at 300s (5m)
        mode = "primary_403"
        requested_urls.clear()
        observed_delays: list[int] = []
        for expected_failures in range(1, 6):
            assert await poller.poll_once() is False
            assert poller.is_stale is True
            assert poller.consecutive_failures == expected_failures
            assert "403" in (poller.last_error or "")
            observed_delays.append(poller.next_delay_seconds())

        assert observed_delays == [60, 120, 240, 300, 300]
        assert requested_urls == [primary_url] * 5
        assert fallback_url not in requested_urls
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 80

        # Primary recovers -> delay immediately returns to 60s
        mode = "primary_recover"
        requested_urls.clear()
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.next_delay_seconds() == 60
        assert poller.last_source_url == primary_url
        assert requested_urls == [primary_url]
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 90

        # Primary 404 still falls back to legacy URL
        mode = "primary_404_fallback_ok"
        requested_urls.clear()
        assert await poller.poll_once() is True
        assert poller.is_stale is False
        assert poller.consecutive_failures == 0
        assert poller.next_delay_seconds() == 60
        assert poller.last_source_url == fallback_url
        assert requested_urls == [primary_url, fallback_url]
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 95
    finally:
        await client.aclose()
        app.state.db.close()


def test_admin_state_disabled_when_token_unset(tmp_path):
    app = create_app(make_settings(tmp_path, admin_token=""))
    with TestClient(app) as client:
        resp = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=10, lottery_called=5),
            headers={"X-Admin-Token": "anything"},
        )
        assert resp.status_code == 404
        assert app.state.db.get_latest_state() is None


def test_admin_state_auth_rejection(tmp_path):
    app = create_app(make_settings(tmp_path, admin_token="valid-admin-token"))
    payload = make_state_json(round_num=10, goods_called=10, lottery_called=5)

    with TestClient(app) as client:
        # Missing header
        r_missing = client.post("/api/admin/state", json=payload)
        assert r_missing.status_code == 401

        # Wrong token
        r_wrong = client.post(
            "/api/admin/state",
            json=payload,
            headers={"X-Admin-Token": "wrong-token"},
        )
        assert r_wrong.status_code == 401

        # Empty token
        r_empty = client.post(
            "/api/admin/state",
            json=payload,
            headers={"X-Admin-Token": "   "},
        )
        assert r_empty.status_code == 401

        # Non-ASCII token bytes must return 401 cleanly (no TypeError in hmac.compare_digest)
        r_non_ascii = client.post(
            "/api/admin/state",
            content=json.dumps(payload).encode("utf-8"),
            headers={
                b"Content-Type": b"application/json",
                b"X-Admin-Token": "不正トークン".encode("utf-8"),
            },
        )
        assert r_non_ascii.status_code == 401

        assert app.state.db.get_latest_state() is None


def test_admin_state_invalid_payload_returns_400(tmp_path):
    app = create_app(make_settings(tmp_path, admin_token="valid-admin-token"))
    headers = {"X-Admin-Token": "valid-admin-token"}
    now = datetime.now(timezone.utc)

    with TestClient(app) as client:
        # Malformed JSON
        r_bad_json = client.post(
            "/api/admin/state",
            content=b"{not-valid-json",
            headers={**headers, "Content-Type": "application/json"},
        )
        assert r_bad_json.status_code == 400

        # Empty body
        r_empty = client.post("/api/admin/state", content=b"", headers=headers)
        assert r_empty.status_code == 400

        # Non-object JSON
        r_array = client.post("/api/admin/state", json=[1, 2, 3], headers=headers)
        assert r_array.status_code == 400

        # Unsupported schemaVersion
        bad_schema = make_state_json(round_num=10, updated_at=now)
        bad_schema["schemaVersion"] = 2
        assert client.post("/api/admin/state", json=bad_schema, headers=headers).status_code == 400

        # Missing required kind
        missing_kind = make_state_json(round_num=10, updated_at=now)
        del missing_kind["kinds"]["lottery"]
        assert client.post("/api/admin/state", json=missing_kind, headers=headers).status_code == 400

        # Invalid calledUpTo type / negative value
        bad_called_str = make_state_json(round_num=10, updated_at=now)
        bad_called_str["kinds"]["goods"]["calledUpTo"] = "100"
        assert client.post("/api/admin/state", json=bad_called_str, headers=headers).status_code == 400

        bad_called_neg = make_state_json(round_num=10, updated_at=now)
        bad_called_neg["kinds"]["goods"]["calledUpTo"] = -1
        assert client.post("/api/admin/state", json=bad_called_neg, headers=headers).status_code == 400

        # Non-bool flag
        bad_flag = make_state_json(round_num=10, updated_at=now)
        bad_flag["kinds"]["lottery"]["salesEnded"] = "false"
        assert client.post("/api/admin/state", json=bad_flag, headers=headers).status_code == 400

        # Naive timestamp without timezone offset
        bad_ts = make_state_json(round_num=10, updated_at=now)
        bad_ts["updatedAt"] = "2026-12-13T14:00:00"
        assert client.post("/api/admin/state", json=bad_ts, headers=headers).status_code == 400

        assert app.state.db.get_latest_state() is None


def test_admin_state_ingest_updates_status_estimate_history_rollback_and_notifications(tmp_path):
    app = create_app(make_settings(tmp_path, admin_token="valid-admin-token"))
    headers = {"X-Admin-Token": "valid-admin-token"}
    now = datetime.now(timezone.utc)

    sent_messages: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        sent_messages.append(
            {
                "endpoint": subscription_info["endpoint"],
                "payload": json.loads(data),
            }
        )

    app.state.notifier._sender = fake_webpush

    with TestClient(app) as client:
        # 1. Cold start via manual push -> ready: True, no notifications
        t1 = now - timedelta(minutes=6)
        r1 = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=100, lottery_called=50, updated_at=t1),
            headers=headers,
        )
        assert r1.status_code == 200
        assert r1.json()["ok"] is True
        assert r1.json()["accepted"] is True
        assert r1.json()["reason"] == "initial"
        assert r1.json()["round"] == 10
        assert sent_messages == []

        # Register lottery subscription at #100 and goods subscription at #200
        sub_lottery = {
            "kind": "lottery",
            "number": 100,
            "platform": "ios",
            "subscription": {
                "endpoint": "https://push.example/manual-lottery-sub",
                "keys": {
                    "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                    "auth": "AuthSecret123456",
                },
            },
        }
        sub_goods = {
            "kind": "goods",
            "number": 200,
            "platform": "android",
            "subscription": {
                "endpoint": "https://push.example/manual-goods-sub",
                "keys": {
                    "p256dh": "BP256dhTestKeyValue0123456789ABCDEF",
                    "auth": "AuthSecret123456",
                },
            },
        }
        assert client.post("/api/subscribe", json=sub_lottery).status_code == 200
        assert client.post("/api/subscribe", json=sub_goods).status_code == 200

        # 2. Advance lottery from 50 -> 80 (remaining = 20 -> iOS milestone 20)
        #    and goods from 100 -> 120 (Android silent live-update)
        t2 = now - timedelta(minutes=3)
        r2 = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=120, lottery_called=80, updated_at=t2),
            headers=headers,
        )
        assert r2.status_code == 200
        assert r2.json()["accepted"] is True
        assert set(r2.json()["changedKinds"]) == {"goods", "lottery"}
        assert len(sent_messages) == 2
        lottery_msgs = [m for m in sent_messages if m["endpoint"] == "https://push.example/manual-lottery-sub"]
        goods_msgs = [m for m in sent_messages if m["endpoint"] == "https://push.example/manual-goods-sub"]
        assert len(lottery_msgs) == 1
        assert lottery_msgs[0]["payload"]["milestone"] == 20
        assert len(goods_msgs) == 1
        assert goods_msgs[0]["payload"]["calledUpTo"] == 120
        assert goods_msgs[0]["payload"]["silent"] is True

        # 3. Third point -> /api/status computes estimate (status == "ok") and 3 history points
        t3 = now - timedelta(minutes=1)
        r3 = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=140, lottery_called=85, updated_at=t3),
            headers=headers,
        )
        assert r3.status_code == 200
        status_body = client.get("/api/status").json()
        assert status_body["ready"] is True
        assert status_body["round"] == 10
        assert status_body["stale"] is False
        assert status_body["staleReason"] is None
        assert status_body["kinds"]["goods"]["calledUpTo"] == 140
        assert status_body["kinds"]["lottery"]["calledUpTo"] == 85
        assert status_body["kinds"]["goods"]["estimate"]["status"] == "ok"
        assert len(status_body["kinds"]["goods"]["history"]) == 3

        # 4. Rollback (older updatedAt & lower round) must be rejected cleanly without overwriting DB
        sent_count_before_rollback = len(sent_messages)
        r_old_ts = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=10, lottery_called=10, updated_at=t2),
            headers=headers,
        )
        assert r_old_ts.status_code == 200
        assert r_old_ts.json()["accepted"] is False
        assert r_old_ts.json()["reason"] == "updated_at_rollback"
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 140
        assert len(sent_messages) == sent_count_before_rollback

        r_old_round = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=9, goods_called=999, lottery_called=999, updated_at=now),
            headers=headers,
        )
        assert r_old_round.status_code == 200
        assert r_old_round.json()["accepted"] is False
        assert r_old_round.json()["reason"] == "round_rollback"
        assert app.state.db.get_latest_state().round == 10

        # 5. salesEnded=True via manual push notifies and expires goods subscription
        t4 = now - timedelta(seconds=20)
        r4 = client.post(
            "/api/admin/state",
            json=make_state_json(
                round_num=10,
                goods_called=140,
                lottery_called=85,
                goods_sales_ended=True,
                updated_at=t4,
            ),
            headers=headers,
        )
        assert r4.status_code == 200
        assert r4.json()["accepted"] is True
        assert app.state.db.list_subscriptions(10, "goods") == []
        assert any(
            m["endpoint"] == "https://push.example/manual-goods-sub"
            and "本日の販売は終了しました" in m["payload"]["body"]
            for m in sent_messages
        )
        # Lottery subscription remains intact
        assert len(app.state.db.list_subscriptions(10, "lottery")) == 1

        # 6. Round increase via manual push clears old-round subscriptions
        r5 = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=11, goods_called=0, lottery_called=0, updated_at=now),
            headers=headers,
        )
        assert r5.status_code == 200
        assert r5.json()["accepted"] is True
        assert r5.json()["roundChanged"] is True
        assert app.state.db.get_latest_state().round == 11
        assert app.state.db.list_subscriptions(10, "lottery") == []


@pytest.mark.asyncio
async def test_admin_state_suppresses_stale_during_403_and_returns_to_official_on_recovery(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    app = create_app(
        make_settings(
            tmp_path,
            state_url=primary_url,
            state_fallback_url=fallback_url,
            admin_token="valid-admin-token",
        )
    )
    headers = {"X-Admin-Token": "valid-admin-token"}
    now = datetime.now(timezone.utc)
    mode = "init"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "init":
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=50,
                    lottery_called=25,
                    updated_at=now - timedelta(minutes=10),
                ),
            )
        if mode == "primary_403":
            return httpx.Response(403)
        if mode == "official_stale_rollback":
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=60,
                    lottery_called=30,
                    updated_at=now - timedelta(minutes=5),
                ),
            )
        if mode == "official_newer_recover":
            return httpx.Response(
                200,
                json=make_state_json(
                    round_num=10,
                    goods_called=120,
                    lottery_called=80,
                    updated_at=now - timedelta(minutes=1),
                ),
            )
        raise AssertionError(mode)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        # 1. Initial official poll succeeds
        mode = "init"
        assert await poller.poll_once() is True
        assert poller.is_stale is False

        # 2. Official source returns 403 -> stale=True with failure staleReason
        mode = "primary_403"
        assert await poller.poll_once() is False
        assert poller.is_stale is True
        assert poller.consecutive_failures == 1

        with TestClient(app) as api_client:
            s_before = api_client.get("/api/status").json()
            assert s_before["stale"] is True
            assert "失敗" in s_before["staleReason"]

            # 3. Manual update pushes newer data -> stale becomes False immediately
            manual_t = now - timedelta(minutes=3)
            r_manual = api_client.post(
                "/api/admin/state",
                json=make_state_json(
                    round_num=10,
                    goods_called=90,
                    lottery_called=60,
                    updated_at=manual_t,
                ),
                headers=headers,
            )
            assert r_manual.status_code == 200
            assert r_manual.json()["accepted"] is True
            assert poller.is_stale is False
            assert poller.consecutive_failures == 1  # Backoff counter preserved

            s_after_manual = api_client.get("/api/status").json()
            assert s_after_manual["stale"] is False
            assert s_after_manual["staleReason"] is None
            assert s_after_manual["kinds"]["goods"]["calledUpTo"] == 90

            # 4. Subsequent 403 poll keeps backoff incrementing while fresh manual update suppresses stale
            assert await poller.poll_once() is False
            assert poller.consecutive_failures == 2
            assert poller.is_stale is False
            assert api_client.get("/api/status").json()["stale"] is False

            # 5. If manual update becomes older than freshness window while 403 persists, stale resumes
            aged_manual_at = now - timedelta(minutes=10)
            poller.last_manual_update_at = aged_manual_at
            app.state.db.set_last_manual_update_at(aged_manual_at)
            assert poller.is_stale is True
            assert api_client.get("/api/status").json()["stale"] is True

            # Refresh manual update again before testing official recovery
            r_manual_2 = api_client.post(
                "/api/admin/state",
                json=make_state_json(
                    round_num=10,
                    goods_called=100,
                    lottery_called=65,
                    updated_at=now - timedelta(minutes=2),
                ),
                headers=headers,
            )
            assert r_manual_2.status_code == 200
            assert poller.is_stale is False

            # 6. Official returns 200 with OLDER updatedAt than manual -> discarded (manual data kept)
            mode = "official_stale_rollback"
            assert await poller.poll_once() is False
            assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 100
            assert poller.is_stale is False

            # 7. Official returns 200 with NEWER updatedAt -> accepted automatically & clears manual state
            mode = "official_newer_recover"
            assert await poller.poll_once() is True
            assert poller.consecutive_failures == 0
            assert poller.last_source_url == primary_url
            assert poller.last_manual_update_at is None
            assert app.state.db.get_last_manual_update_at() is None
            assert poller.is_stale is False
            assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 120
            assert api_client.get("/api/status").json()["kinds"]["goods"]["calledUpTo"] == 120
    finally:
        await client.aclose()
        app.state.db.close()


def test_extract_public_state_url_html_parsing():
    from app.poller import extract_public_state_url

    html_ok = '<html><body><div id="seiriken" data-public-state-url="https://cdn.example/v2/state.json?x=1&amp;y=2"></div></body></html>'
    assert extract_public_state_url(html_ok) == "https://cdn.example/v2/state.json?x=1&y=2"

    html_single = "<section DATA-PUBLIC-STATE-URL='  https://api.example/public/state  '></section>"
    assert extract_public_state_url(html_single) == "https://api.example/public/state"

    assert extract_public_state_url('<div data-public-state-url="http://insecure.example/state"></div>') is None
    assert extract_public_state_url('<div data-public-state-url="not a url"></div>') is None
    assert extract_public_state_url('<div data-other="https://example.com"></div>') is None
    assert extract_public_state_url("") is None


@pytest.mark.asyncio
async def test_poller_discovery_startup_switch_6h_3failures_fallback_and_403(tmp_path, caplog):
    import logging

    discovery_page = "https://dai2group.jp/pages/seiriken"
    disc_url_1 = "https://discovered-1.example/state"
    disc_url_2 = "https://discovered-2.example/state"
    state_url = "https://env-primary.example/state"
    fallback_url = "https://env-fallback.example/state.json"

    app = create_app(
        make_settings(
            tmp_path,
            state_url=state_url,
            state_fallback_url=fallback_url,
            discovery_page_url=discovery_page,
        )
    )
    now = datetime.now(timezone.utc)
    mode = "disc1_ok"
    requested_urls: list[str] = []
    seen_etags: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        requested_urls.append(url_str)
        seen_etags.append((url_str, request.headers.get("If-None-Match")))

        if url_str == discovery_page:
            if mode == "disc1_ok":
                return httpx.Response(200, text=f'<div data-public-state-url="{disc_url_1}"></div>')
            if mode == "disc2_ok":
                return httpx.Response(200, text=f'<div data-public-state-url="{disc_url_2}"></div>')
            if mode == "disc_fail_env_primary_ok":
                return httpx.Response(503, text="unavailable")
            if mode == "disc_fail_last_known_ok":
                return httpx.Response(200, text="<html><body>missing attr</body></html>")
            if mode in ("three_failures_recover_disc2",):
                return httpx.Response(200, text=f'<div data-public-state-url="{disc_url_2}"></div>')
            return httpx.Response(500)

        if mode == "disc1_ok":
            if url_str == disc_url_1:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=10, goods_called=50, updated_at=now - timedelta(minutes=8)),
                    headers={"ETag": '"d1-etag"'},
                )
            return httpx.Response(500)

        if mode == "disc2_ok":
            if url_str == disc_url_2:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=10, goods_called=60, updated_at=now - timedelta(minutes=6)),
                    headers={"ETag": '"d2-etag"'},
                )
            return httpx.Response(500)

        if mode == "disc_fail_env_primary_ok":
            if url_str == state_url:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=10, goods_called=70, updated_at=now - timedelta(minutes=4)),
                )
            return httpx.Response(500)

        if mode == "disc_fail_last_known_ok":
            if url_str in (state_url, fallback_url):
                return httpx.Response(404)
            if url_str == disc_url_2:
                return httpx.Response(
                    200,
                    json=make_state_json(round_num=10, goods_called=80, updated_at=now - timedelta(minutes=2)),
                )
            return httpx.Response(500)

        if mode == "disc2_403":
            if url_str == disc_url_2:
                return httpx.Response(403)
            raise AssertionError(f"403 must not fall back to {url_str}")

        if mode == "three_failures_recover_disc2":
            return httpx.Response(503)

        raise AssertionError(f"Unhandled mode={mode} url={url_str}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        # 1. Startup discovery finds disc_url_1 and polls it first
        with caplog.at_level(logging.INFO, logger="app.poller"):
            assert await poller.poll_once() is True
        assert poller.discovery_url == disc_url_1
        assert poller.last_source_url == disc_url_1
        assert app.state.db.get_discovered_state_url() == disc_url_1
        assert requested_urls == [discovery_page, disc_url_1]
        assert any("Discovery switched state source URL" in r.message for r in caplog.records)

        # 2. 6 hours later -> periodic discovery runs and switches to disc_url_2
        requested_urls.clear()
        caplog.clear()
        mode = "disc2_ok"
        poller.last_discovery_at = datetime.now(timezone.utc) - timedelta(hours=6, seconds=5)
        with caplog.at_level(logging.INFO, logger="app.poller"):
            assert await poller.poll_once() is True
        assert poller.discovery_url == disc_url_2
        assert poller.last_source_url == disc_url_2
        assert requested_urls == [discovery_page, disc_url_2]
        assert any(disc_url_2 in r.message and "switched" in r.message for r in caplog.records)

        # 2b. Next poll on disc_url_2 sends its URL-scoped ETag '"d2-etag"'
        seen_etags.clear()
        assert await poller.poll_once() is True
        assert (disc_url_2, '"d2-etag"') in seen_etags

        # 3. Discovery fails -> falls back to STATE_URL first (order: STATE_URL -> STATE_FALLBACK_URL -> last known discovery URL)
        requested_urls.clear()
        mode = "disc_fail_env_primary_ok"
        poller.last_discovery_at = datetime.now(timezone.utc) - timedelta(hours=6, seconds=5)
        assert await poller.poll_once() is True
        assert poller.last_source_url == state_url
        assert requested_urls == [discovery_page, state_url]
        # Last known discovery URL is preserved
        assert poller.discovery_url == disc_url_2

        # 4. Discovery fails AND STATE_URL/STATE_FALLBACK_URL fail -> falls back to last known discovery URL
        requested_urls.clear()
        mode = "disc_fail_last_known_ok"
        poller.last_discovery_at = datetime.now(timezone.utc) - timedelta(hours=6, seconds=5)
        assert await poller.poll_once() is True
        assert poller.last_source_url == disc_url_2
        assert requested_urls == [discovery_page, state_url, fallback_url, disc_url_2]

        # 5. Discovery succeeds again & disc_url_2 returns 403 -> respects 403 no-fallback & backoff up to 300s
        poller._discovery_failed = False
        requested_urls.clear()
        mode = "disc2_403"
        assert await poller.poll_once() is False
        assert poller.consecutive_failures == 1
        assert poller.next_delay_seconds() == 60
        assert requested_urls == [disc_url_2]

        # 6. Reach 3 consecutive failures -> logs ERROR and re-runs discovery
        caplog.clear()
        mode = "three_failures_recover_disc2"
        with caplog.at_level(logging.ERROR, logger="app.poller"):
            assert await poller.poll_once() is False  # failures = 2
            assert poller.consecutive_failures == 2
            assert not [r for r in caplog.records if r.levelno == logging.ERROR]
            requested_urls.clear()
            assert await poller.poll_once() is False  # failures = 3 -> ERROR log + discovery re-run
        assert poller.consecutive_failures == 3
        assert any(r.levelno == logging.ERROR and "3 consecutive" in r.message for r in caplog.records)
        assert discovery_page in requested_urls
        assert poller.next_delay_seconds() == 240
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_no_fresh_data_10min_safety_stop_and_auto_recovery(tmp_path):
    app = create_app(make_settings(tmp_path, admin_token="valid-admin-token"))
    now = datetime.now(timezone.utc)
    # Seed 3 points so estimate would normally be "ok"
    for idx, (mins_ago, called) in enumerate([(20, 60), (15, 80), (11, 100)]):
        ts = now - timedelta(minutes=mins_ago)
        st = parse_official_state(make_state_json(round_num=10, goods_called=called, lottery_called=called, updated_at=ts))
        app.state.db.save_state_update(
            st,
            changed_kinds=("goods", "lottery"),
            round_changed=False,
            recorded_at=ts,
        )

    old_ok = now - timedelta(minutes=10, seconds=30)
    app.state.poller.last_success_at = old_ok
    app.state.db.set_last_fetch_ok_at(old_ok)

    sent_messages: list[dict] = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl):
        sent_messages.append(json.loads(data))

    app.state.notifier._sender = fake_webpush

    app.state.db.upsert_subscription(
        endpoint="https://push.example/stale-check-sub",
        kind="lottery",
        number=120,
        platform="ios",
        p256dh="BP256dhTestKeyValue0123456789ABCDEF",
        auth="AuthSecret123456",
        round_num=10,
        initial_sent_milestones=[50],
    )

    with TestClient(app) as client:
        # 1. >10m without fresh data -> stale_reason="no_fresh_data", no numeric wait estimate
        s1 = client.get("/api/status").json()
        assert s1["stale"] is True
        assert s1["stale_reason"] == "no_fresh_data"
        est = s1["kinds"]["lottery"]["estimate"]
        assert est["status"] == "stale"
        assert est["reasonText"] == "情報が古い可能性があります"
        assert est["ratePerMin"] is None
        assert est["rateLowPerMin"] is None
        assert est["rateHighPerMin"] is None

        st1 = client.get("/api/state").json()
        assert st1["stale"] is True
        assert st1["stale_reason"] == "no_fresh_data"

        h1 = client.get("/api/health").json()
        assert h1["ok"] is False

        # 2. Milestone push notifications are suppressed while >10m stale
        await app.state.notifier.process_kind_update(
            round_num=10,
            kind="lottery",
            kind_state=app.state.db.get_latest_state().kinds["lottery"],
            called_changed=True,
            estimate=parse_official_state(make_state_json(round_num=10, updated_at=now)) and __import__("app.estimator", fromlist=["estimate_progress"]).estimate_progress(app.state.db.get_round_history(10, "lottery"), now),
        )
        assert sent_messages == []

        # 3. Fresh data arrives via manual update -> immediately recovers normal estimate & notifications
        fresh_ts = datetime.now(timezone.utc)
        r_manual = client.post(
            "/api/admin/state",
            json=make_state_json(round_num=10, goods_called=110, lottery_called=115, updated_at=fresh_ts),
            headers={"X-Admin-Token": "valid-admin-token"},
        )
        assert r_manual.status_code == 200
        assert r_manual.json()["accepted"] is True
        # remaining = 120 - 115 = 5 -> milestone 5 push sent on recovery
        assert len(sent_messages) == 1
        assert sent_messages[0]["milestone"] == 5

        s2 = client.get("/api/status").json()
        assert s2["stale"] is False
        assert s2["stale_reason"] is None
        assert s2["kinds"]["lottery"]["estimate"]["status"] == "ok"
        assert s2["kinds"]["lottery"]["estimate"]["ratePerMin"] is not None

        h2 = client.get("/api/health").json()
        assert h2["ok"] is True


def test_api_health_endpoint_fields_and_no_secrets(tmp_path):
    secret = "super-secret-admin-token-xyz"
    disc_url = "https://discovered.example/state"
    app = create_app(
        make_settings(
            tmp_path,
            state_url="https://primary.example/state",
            admin_token=secret,
        )
    )
    app.state.poller.discovery_url = disc_url
    app.state.db.set_discovered_state_url(disc_url)
    seed_sample_state(app)
    app.state.poller.last_source_url = disc_url

    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "ok",
            "last_success_at",
            "consecutive_failures",
            "current_source_url",
            "discovery_url",
        }
        assert body["ok"] is True
        assert body["last_success_at"] is not None
        assert body["consecutive_failures"] == 0
        assert body["current_source_url"] == disc_url
        assert body["discovery_url"] == disc_url
        assert secret not in resp.text

        # 3 consecutive failures -> ok becomes False
        app.state.poller.consecutive_failures = 3
        resp_fail = client.get("/api/health")
        assert resp_fail.status_code == 200
        assert resp_fail.json()["ok"] is False
        assert resp_fail.json()["consecutive_failures"] == 3


def test_admin_ui_routes_and_storage_isolation(tmp_path):
    from pathlib import Path

    # 1. When ADMIN_TOKEN is unset, /admin and /admin.js must return 404
    app_disabled = create_app(make_settings(tmp_path / "disabled", admin_token=""))
    with TestClient(app_disabled) as client_disabled:
        for path in ("/admin", "/admin/", "/admin.html", "/admin.js"):
            resp = client_disabled.get(path, follow_redirects=False)
            assert resp.status_code == 404, f"Expected 404 for {path} when ADMIN_TOKEN unset"

    # 2. When ADMIN_TOKEN is set, /admin and /admin.js are served with no-cache & noindex
    app_enabled = create_app(make_settings(tmp_path / "enabled", admin_token="my-secret-token"))
    seed_sample_state(app_enabled)
    with TestClient(app_enabled) as client_enabled:
        r_admin = client_enabled.get("/admin")
        assert r_admin.status_code == 200
        assert "no-cache" in (r_admin.headers.get("cache-control") or "")
        assert "noindex" in (r_admin.headers.get("x-robots-tag") or "")
        assert "X-Admin-Token" in r_admin.text
        assert "__ASSET_VERSION__" not in r_admin.text
        assert "./admin.js?v=22" in r_admin.text

        r_js = client_enabled.get("/admin.js")
        assert r_js.status_code == 200
        assert "localStorage" not in r_js.text
        assert "sessionStorage" not in r_js.text
        assert "document.cookie" not in r_js.text

        r_state = client_enabled.get("/api/state")
        assert r_state.status_code == 200
        st = r_state.json()
        assert st["ready"] is True
        assert st["round"] == 9
        assert st["kinds"]["goods"]["calledUpTo"] == 140
        assert st["kinds"]["lottery"]["calledUpTo"] == 100

    # 3. Public pages must contain no link to /admin
    static_dir = Path(__file__).resolve().parent.parent / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "/admin" not in index_html
    assert "/admin" not in app_js


@pytest.mark.asyncio
async def test_poller_adaptive_polling_intervals(tmp_path):
    from app.poller import JST

    app = create_app(make_settings(tmp_path))
    poller = app.state.poller

    try:
        # 1. Operating hours on Osaka day (2026-12-12 11:30 JST = 02:30 UTC), no recent change -> 60s
        t_operating_idle = datetime(2026, 12, 12, 11, 30, tzinfo=JST).astimezone(timezone.utc)
        assert poller.next_delay_seconds(now=t_operating_idle) == 60

        # 2. Operating hours with calledUpTo change within 10 minutes -> 30s
        poller.last_called_change_at = t_operating_idle - timedelta(minutes=5)
        assert poller.next_delay_seconds(now=t_operating_idle) == 30

        # 3. Operating hours with calledUpTo change older than 10 minutes -> 60s
        poller.last_called_change_at = t_operating_idle - timedelta(minutes=11)
        assert poller.next_delay_seconds(now=t_operating_idle) == 60

        # 4. Post-screening operating hours (2026-12-12 16:15 JST) + recent change -> 30s, idle -> 60s
        t_post = datetime(2026, 12, 12, 16, 15, tzinfo=JST).astimezone(timezone.utc)
        poller.last_called_change_at = t_post - timedelta(minutes=2)
        assert poller.next_delay_seconds(now=t_post) == 30
        poller.last_called_change_at = t_post - timedelta(minutes=15)
        assert poller.next_delay_seconds(now=t_post) == 60

        # 5. Non-operating windows on event day (member early / mid-day gap / after close) -> 300s
        t_member_early = datetime(2026, 12, 12, 10, 45, tzinfo=JST).astimezone(timezone.utc)
        t_mid_gap = datetime(2026, 12, 12, 14, 30, tzinfo=JST).astimezone(timezone.utc)
        t_after_close = datetime(2026, 12, 12, 19, 0, tzinfo=JST).astimezone(timezone.utc)
        for off_ts in (t_member_early, t_mid_gap, t_after_close):
            assert poller.next_delay_seconds(now=off_ts) == 300

        # 6. Non-event day -> 300s
        t_off_day = datetime(2026, 12, 14, 12, 0, tzinfo=JST).astimezone(timezone.utc)
        assert poller.next_delay_seconds(now=t_off_day) == 300
    finally:
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_429_respects_retry_after_and_falls_back_to_normal_backoff(tmp_path):
    primary_url = "https://primary.example/public/seiriken/state"
    fallback_url = "https://fallback.example/state.json"
    discovery_page = "https://dai2group.jp/pages/seiriken"
    app = create_app(
        make_settings(
            tmp_path,
            state_url=primary_url,
            state_fallback_url=fallback_url,
            discovery_page_url=discovery_page,
        )
    )
    now = datetime.now(timezone.utc)
    mode = "init"
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        requested_urls.append(url_str)
        if url_str == discovery_page:
            return httpx.Response(
                200,
                text=f'<div data-public-state-url="{primary_url}"></div>',
            )
        if mode == "init":
            return httpx.Response(200, json=make_state_json(round_num=10, goods_called=50, updated_at=now))
        if mode == "429_int":
            return httpx.Response(429, headers={"Retry-After": "90"})
        if mode == "429_date":
            from email.utils import format_datetime

            retry_at = datetime.now(timezone.utc) + timedelta(seconds=150)
            return httpx.Response(429, headers={"Retry-After": format_datetime(retry_at, usegmt=True)})
        if mode == "429_no_header":
            return httpx.Response(429)
        if mode == "429_bad_header":
            return httpx.Response(429, headers={"Retry-After": "not-a-valid-header"})
        if mode == "recover":
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=55, updated_at=datetime.now(timezone.utc)),
            )
        raise AssertionError(mode)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller.schedule_venues = []
    poller._client = client

    try:
        mode = "init"
        assert await poller.poll_once() is True

        # 1. 429 with integer Retry-After skips fallback & respects 90s
        mode = "429_int"
        requested_urls.clear()
        assert await poller.poll_once() is False
        assert requested_urls == [primary_url]
        assert poller.consecutive_failures == 1
        assert poller.next_delay_seconds() == 90

        # 2. 429 with HTTP-date Retry-After respects delta seconds (~150s)
        mode = "429_date"
        requested_urls.clear()
        assert await poller.poll_once() is False
        assert requested_urls == [primary_url]
        assert poller.consecutive_failures == 2
        delay_date = poller.next_delay_seconds()
        assert 145 <= delay_date <= 155

        # 3. 3rd consecutive failure -> triggers discovery re-run AND without Retry-After uses normal backoff (240s)
        mode = "429_no_header"
        requested_urls.clear()
        assert await poller.poll_once() is False
        assert poller.consecutive_failures == 3
        assert discovery_page in requested_urls
        assert poller.next_delay_seconds() == 240

        # 4. Invalid Retry-After falls back to normal backoff capped at 300s
        mode = "429_bad_header"
        assert await poller.poll_once() is False
        assert poller.consecutive_failures == 4
        assert poller.next_delay_seconds() == 300

        # 5. Recovery clears Retry-After and resumes normal interval
        mode = "recover"
        assert await poller.poll_once() is True
        assert poller.consecutive_failures == 0
        assert poller.next_delay_seconds() == 60
        assert app.state.db.get_latest_state().kinds["goods"].called_up_to == 55
    finally:
        await client.aclose()
        app.state.db.close()


@pytest.mark.asyncio
async def test_poller_tolerant_parsing_and_warn_on_required_field_missing(tmp_path, caplog):
    import logging

    app = create_app(make_settings(tmp_path))
    now = datetime.now(timezone.utc)
    mode = "init"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "init":
            return httpx.Response(
                200,
                json=make_state_json(round_num=10, goods_called=120, lottery_called=90, updated_at=now),
            )
        if mode == "tolerant":
            return httpx.Response(
                200,
                json={
                    "schemaVersion": 2,
                    "round": 10,
                    "extraField": "ignored",
                    "kinds": {
                        "goods": {
                            "calledUpTo": "150",
                            "unknownSubField": 123,
                            "updatedAt": format_utc_iso(now + timedelta(minutes=1)),
                        },
                        "lottery": {
                            "calledUpTo": "95",
                            "salesEnded": True,
                            "updatedAt": format_utc_iso(now + timedelta(minutes=1)),
                        },
                    },
                },
            )
        if mode == "missing_required":
            return httpx.Response(
                200,
                json={
                    "schemaVersion": 1,
                    # missing required "round"
                    "kinds": {
                        "goods": {"calledUpTo": 999},
                        "lottery": {"calledUpTo": 999},
                    },
                },
            )
        raise AssertionError(mode)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    poller = app.state.poller
    poller._client = client

    try:
        mode = "init"
        assert await poller.poll_once() is True

        mode = "tolerant"
        assert await poller.poll_once() is True
        latest = app.state.db.get_latest_state()
        assert latest is not None
        assert latest.kinds["goods"].called_up_to == 150
        assert latest.kinds["goods"].distribution_ended is False
        assert latest.kinds["goods"].guidance_ended is False
        assert latest.kinds["goods"].sales_ended is False
        assert latest.kinds["lottery"].called_up_to == 95
        assert latest.kinds["lottery"].sales_ended is True

        mode = "missing_required"
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="app.poller"):
            assert await poller.poll_once() is False

        assert any(
            r.levelno == logging.WARNING and "Discarding invalid state payload" in r.message
            for r in caplog.records
        )
        preserved = app.state.db.get_latest_state()
        assert preserved is not None
        assert preserved.kinds["goods"].called_up_to == 150
        assert preserved.kinds["lottery"].called_up_to == 95
    finally:
        await client.aclose()
        app.state.db.close()



