"""FastAPI application for dai2-seiriken unofficial monitor & Web Push notifier."""

from __future__ import annotations

import hmac
import json
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.config import Settings, load_settings
from app.db import Database
from app.estimator import estimate_progress
from app.milestones import Platform, get_initial_passed_milestones
from app.notifier import PushNotifier
from app.poller import StatePoller
from app.state_parser import VALID_KINDS, KindName, StateParseError, format_utc_iso

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
ASSET_VERSION = "22"

NO_CACHE_EXTENSIONS = frozenset({".html", ".htm", ".js", ".mjs", ".css", ".json"})
NO_CACHE_MEDIA_TYPES = frozenset(
    {
        "text/html",
        "text/javascript",
        "application/javascript",
        "application/x-javascript",
        "text/css",
        "application/json",
        "application/manifest+json",
    }
)


def _should_set_no_cache(path: str, content_type: str | None) -> bool:
    """Return True for HTML/JS/CSS/JSON responses that must always revalidate."""
    if Path(path).suffix.lower() in NO_CACHE_EXTENSIONS:
        return True
    if not content_type:
        return False
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in NO_CACHE_MEDIA_TYPES or media_type.endswith("+json")


def _render_html_template(filename: str) -> str:
    """Render an HTML template under static/ with the single-source ASSET_VERSION query value."""
    template = (STATIC_DIR / filename).read_text(encoding="utf-8")
    return template.replace("__ASSET_VERSION__", ASSET_VERSION)


def _render_index_html() -> str:
    """Render static/index.html with the single-source ASSET_VERSION query value."""
    return _render_html_template("index.html")


class RateLimiter:
    """Simple in-memory sliding-window rate limiter keyed by client IP."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True


class PushKeys(BaseModel):
    p256dh: str = Field(..., min_length=16, max_length=512)
    auth: str = Field(..., min_length=8, max_length=256)


class PushSubscriptionPayload(BaseModel):
    endpoint: str = Field(..., min_length=16, max_length=2048)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def validate_https_endpoint(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("https://"):
            raise ValueError("Push subscription endpoint must use https://")
        return cleaned


class SubscribeRequest(BaseModel):
    kind: Literal["goods", "lottery"]
    number: int = Field(..., ge=1, le=99999)
    platform: Platform = "other"
    subscription: PushSubscriptionPayload


class UnsubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=16, max_length=2048)
    kind: Literal["goods", "lottery"] | None = None
    number: int | None = Field(default=None, ge=1, le=99999)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("https://"):
            raise ValueError("endpoint must start with https://")
        return cleaned


class TestPushRequest(BaseModel):
    endpoint: str = Field(..., min_length=16, max_length=2048)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("https://"):
            raise ValueError("endpoint must start with https://")
        return cleaned


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    db = Database(cfg.db_path)
    notifier = PushNotifier(cfg, db)
    poller = StatePoller(cfg, db, notifier)
    notifier.set_stale_check(poller.is_no_fresh_data)
    write_limiter = RateLimiter(max_requests=25, window_seconds=60)
    test_push_limiter = RateLimiter(max_requests=1, window_seconds=60)
    admin_limiter = RateLimiter(max_requests=60, window_seconds=60)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        if cfg.enable_poller:
            await poller.start()
        try:
            yield
        finally:
            await poller.stop()
            db.close()

    app = FastAPI(
        title="だいにぐるーぷ先行上映会 整理券モニター（非公式）",
        version="1.0.0",
        root_path=cfg.root_path,
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.db = db
    app.state.notifier = notifier
    app.state.poller = poller
    app.state.rate_limiter = write_limiter
    app.state.test_push_limiter = test_push_limiter
    app.state.admin_limiter = admin_limiter

    @app.middleware("http")
    async def add_cache_control_header(request: Request, call_next):
        response = await call_next(request)
        if "cache-control" not in response.headers and _should_set_no_cache(
            request.url.path, response.headers.get("content-type")
        ):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        db_ok = db.ping()
        latest = db.get_latest_state()
        status_code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ok" if db_ok else "error",
                "db": "ok" if db_ok else "error",
                "pollerRunning": poller.running,
                "hasData": latest is not None,
                "stale": poller.is_stale,
                "consecutiveFailures": poller.consecutive_failures,
            },
        )

    @app.get("/api/health")
    async def api_health() -> JSONResponse:
        db_ok = db.ping()
        last_ok = poller.last_fresh_at or db.get_last_fetch_ok_at()
        no_fresh_data = poller.is_no_fresh_data()
        ok = bool(db_ok and poller.consecutive_failures < 3 and not no_fresh_data)
        status_code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=status_code,
            content={
                "ok": ok,
                "last_success_at": format_utc_iso(last_ok) if last_ok else None,
                "consecutive_failures": poller.consecutive_failures,
                "current_source_url": poller.current_source_url,
                "discovery_url": poller.discovery_url,
            },
        )

    @app.get("/api/status")
    async def get_status() -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        latest = db.get_latest_state()
        fetched_at = poller.last_fresh_at or db.get_last_fetch_ok_at()

        if latest is None:
            return {
                "ready": False,
                "round": None,
                "updatedAt": None,
                "fetchedAt": format_utc_iso(fetched_at) if fetched_at else None,
                "stale": True,
                "staleReason": poller.last_error or "初期データを取得中です",
                "stale_reason": None,
                "kinds": None,
                "pushEnabled": cfg.push_enabled,
            }

        no_fresh_data = poller.is_no_fresh_data(now)
        kinds_payload: dict[str, Any] = {}
        for kind in VALID_KINDS:
            ks = latest.kinds[kind]
            all_history = db.get_round_history(latest.round, kind)
            estimate = estimate_progress(all_history, now)
            if no_fresh_data:
                estimate_dict: dict[str, Any] = {
                    "status": "stale",
                    "reasonText": "情報が古い可能性があります",
                    "ratePerMin": None,
                    "rateLowPerMin": None,
                    "rateHighPerMin": None,
                    "sampleCount": estimate.sample_count,
                }
            else:
                estimate_dict = estimate.to_api_dict()
            chart_history = db.get_recent_chart_history(latest.round, kind, now, hours=2.0)
            kinds_payload[kind] = {
                **ks.to_api_dict(),
                "estimate": estimate_dict,
                "history": chart_history,
            }

        stale = poller.is_stale or no_fresh_data
        stale_reason_code = "no_fresh_data" if no_fresh_data else None
        stale_reason = None
        if stale:
            if poller.consecutive_failures > 0:
                stale_reason = "公式データの最新取得に失敗しているため、直近の正常データを表示しています"
            elif no_fresh_data:
                stale_reason = "最終取得から10分以上新しいデータがないため、情報が古い可能性があります"
            else:
                stale_reason = "データの最終取得から時間が経過しています"

        return {
            "ready": True,
            "round": latest.round,
            "updatedAt": format_utc_iso(latest.updated_at),
            "fetchedAt": format_utc_iso(fetched_at) if fetched_at else None,
            "stale": stale,
            "staleReason": stale_reason,
            "stale_reason": stale_reason_code,
            "kinds": kinds_payload,
            "pushEnabled": cfg.push_enabled,
        }

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        latest = db.get_latest_state()
        fetched_at = poller.last_fresh_at or db.get_last_fetch_ok_at()
        if latest is None:
            return {
                "ready": False,
                "schemaVersion": 1,
                "round": 0,
                "updatedAt": None,
                "fetchedAt": format_utc_iso(fetched_at) if fetched_at else None,
                "stale": True,
                "staleReason": poller.last_error or "初期データを取得中です",
                "stale_reason": None,
                "kinds": None,
            }

        no_fresh_data = poller.is_no_fresh_data(now)
        stale = poller.is_stale or no_fresh_data
        stale_reason_code = "no_fresh_data" if no_fresh_data else None
        stale_reason = None
        if stale:
            if poller.consecutive_failures > 0:
                stale_reason = "公式データの最新取得に失敗しているため、直近の正常データを表示しています"
            elif no_fresh_data:
                stale_reason = "最終取得から10分以上新しいデータがないため、情報が古い可能性があります"
            else:
                stale_reason = "データの最終取得から時間が経過しています"

        return {
            "ready": True,
            "schemaVersion": latest.schema_version,
            "round": latest.round,
            "updatedAt": format_utc_iso(latest.updated_at),
            "fetchedAt": format_utc_iso(fetched_at) if fetched_at else None,
            "stale": stale,
            "staleReason": stale_reason,
            "stale_reason": stale_reason_code,
            "kinds": {k: latest.kinds[k].to_api_dict() for k in VALID_KINDS},
        }

    @app.get("/api/vapid-public-key")
    async def get_vapid_public_key() -> dict[str, Any]:
        return {
            "enabled": cfg.push_enabled,
            "publicKey": cfg.vapid_public_key if cfg.push_enabled else "",
        }

    @app.post("/api/subscribe")
    async def subscribe(payload: SubscribeRequest, request: Request) -> dict[str, Any]:
        client_ip = _get_client_ip(request)
        if not write_limiter.check(client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="リクエストが多すぎます。少し時間をおいて再試行してください。",
            )

        if not cfg.push_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="現在Web Push通知はサーバー側で無効になっています（VAPID鍵未設定またはVAPID_SUBJECT形式エラー）。",
            )

        latest = db.get_latest_state()
        if latest is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="公式データの初回取得待ちです。数秒後に再試行してください。",
            )

        kind_state = latest.kinds[payload.kind]
        if kind_state.sales_ended:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="この種別は本日の販売が終了しているため、通知登録できません。",
            )
        if kind_state.guidance_ended:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="整理券の配布・案内は終了しており、整理券なしで利用できるため通知登録は不要です。",
            )

        initial_passed = get_initial_passed_milestones(payload.number, kind_state.called_up_to)
        db.upsert_subscription(
            endpoint=payload.subscription.endpoint,
            kind=payload.kind,
            number=payload.number,
            platform=payload.platform,
            p256dh=payload.subscription.keys.p256dh,
            auth=payload.subscription.keys.auth,
            round_num=latest.round,
            initial_sent_milestones=initial_passed,
        )

        already_called = kind_state.called_up_to > 0 and payload.number <= kind_state.called_up_to
        return {
            "ok": True,
            "round": latest.round,
            "kind": payload.kind,
            "number": payload.number,
            "platform": payload.platform,
            "alreadyCalled": already_called,
        }

    @app.post("/api/unsubscribe")
    async def unsubscribe(payload: UnsubscribeRequest, request: Request) -> dict[str, Any]:
        client_ip = _get_client_ip(request)
        if not write_limiter.check(client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="リクエストが多すぎます。少し時間をおいて再試行してください。",
            )

        deleted = db.delete_subscription_by_endpoint(
            endpoint=payload.endpoint,
            kind=payload.kind,
            number=payload.number,
        )
        return {"ok": True, "deleted": deleted}

    @app.post("/api/test-push")
    async def test_push(payload: TestPushRequest, request: Request) -> dict[str, Any]:
        client_ip = _get_client_ip(request)
        if not write_limiter.check(client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="リクエストが多すぎます。少し時間をおいて再試行してください。",
            )

        if not cfg.push_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="現在Web Push通知はサーバー側で無効になっています（VAPID鍵未設定またはVAPID_SUBJECT形式エラー）。",
            )

        sub = db.get_subscription_by_endpoint(payload.endpoint)
        if sub is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="登録済みの通知購読が見つかりません。先に通知をONにしてください。",
            )

        if not test_push_limiter.check(payload.endpoint):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="テスト通知は1分に1回まで送信できます。少し時間をおいて再試行してください。",
            )

        result = await notifier.send_test_push(sub)
        if result == "expired":
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="購読が失効していたため削除しました。もう一度通知をONにしてください。",
            )
        if result != "sent":
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="テスト通知の送信に失敗しました。時間をおいて再試行してください。",
            )

        return {
            "ok": True,
            "kind": sub.kind,
            "number": sub.number,
        }

    @app.post("/api/admin/state")
    async def admin_update_state(request: Request) -> dict[str, Any]:
        if not cfg.admin_enabled:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not Found",
            )

        client_ip = _get_client_ip(request)
        if not admin_limiter.check(client_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests",
            )

        provided_token = request.headers.get("X-Admin-Token")
        if not provided_token or not hmac.compare_digest(
            provided_token.strip().encode("utf-8"),
            cfg.admin_token.encode("utf-8"),
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
            )

        raw_body = await request.body()
        if len(raw_body) > 65536:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Payload too large",
            )

        try:
            payload = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid JSON payload",
            ) from exc

        try:
            state, transition = await poller.ingest_manual_state(payload)
        except StateParseError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        return {
            "ok": True,
            "accepted": transition.accepted,
            "reason": transition.reason,
            "round": state.round,
            "updatedAt": format_utc_iso(state.updated_at),
            "changedKinds": list(transition.changed_kinds),
            "roundChanged": transition.round_changed,
        }

    # Serve Service Worker with no-cache header so updates take effect cleanly
    @app.get("/sw.js")
    async def service_worker() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    async def web_manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    def _index_response() -> HTMLResponse:
        return HTMLResponse(
            content=_render_index_html(),
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/")
    async def index() -> HTMLResponse:
        return _index_response()

    @app.get("/index.html")
    async def index_html() -> HTMLResponse:
        return _index_response()

    def _require_admin_enabled() -> None:
        if not cfg.admin_enabled:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not Found",
            )

    def _admin_html_response() -> HTMLResponse:
        _require_admin_enabled()
        return HTMLResponse(
            content=_render_html_template("admin.html"),
            headers={
                "Cache-Control": "no-cache",
                "X-Robots-Tag": "noindex, nofollow",
            },
        )

    @app.get("/admin")
    async def admin_page() -> HTMLResponse:
        return _admin_html_response()

    @app.get("/admin.html")
    async def admin_html_page() -> HTMLResponse:
        return _admin_html_response()

    @app.get("/admin/")
    async def admin_page_slash() -> RedirectResponse:
        _require_admin_enabled()
        return RedirectResponse(url="../admin", status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    @app.get("/admin.js")
    async def admin_script() -> FileResponse:
        _require_admin_enabled()
        return FileResponse(
            STATIC_DIR / "admin.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    return app


app = create_app()
