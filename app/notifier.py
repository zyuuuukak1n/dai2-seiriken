"""Web Push delivery service using pywebpush."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Literal

from pywebpush import WebPushException, webpush

from app.config import Settings
from app.db import Database, SubscriptionRecord
from app.estimator import EstimateResult
from app.milestones import (
    KIND_LABELS,
    build_end_notice_payload,
    build_push_payload,
    evaluate_notification,
)
from app.state_parser import KindName, KindState

logger = logging.getLogger(__name__)

MAX_CONCURRENT_PUSHES = 10


class PushNotifier:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        sender: Callable[..., Any] | None = None,
        is_stale_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self._sender = sender or webpush
        self._is_stale_fn = is_stale_fn
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_PUSHES)

    def set_stale_check(self, is_stale_fn: Callable[[], bool] | None) -> None:
        """Attach a callback returning True when milestone push delivery should pause due to stale data."""
        self._is_stale_fn = is_stale_fn

    def _send_sync(self, sub: SubscriptionRecord, payload: dict[str, Any]) -> None:
        subscription_info = {
            "endpoint": sub.endpoint,
            "keys": {
                "p256dh": sub.p256dh,
                "auth": sub.auth,
            },
        }
        self._sender(
            subscription_info=subscription_info,
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=self.settings.vapid_private_key,
            vapid_claims={"sub": self.settings.vapid_subject},
            ttl=300,
        )

    async def _deliver_one(
        self,
        sub: SubscriptionRecord,
        payload: dict[str, Any],
        newly_marked_milestones: tuple[int, ...],
    ) -> bool:
        async with self._semaphore:
            try:
                await asyncio.to_thread(self._send_sync, sub, payload)
            except WebPushException as exc:
                status_code = getattr(exc.response, "status_code", None)
                if status_code in (404, 410):
                    logger.info(
                        "Removing expired push subscription id=%s status=%s",
                        sub.id,
                        status_code,
                    )
                    self.db.delete_subscription_by_id(sub.id)
                else:
                    logger.warning(
                        "WebPushException for sub id=%s status=%s: %s",
                        sub.id,
                        status_code,
                        exc,
                    )
                return False
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.warning("Unexpected push send error for sub id=%s: %s", sub.id, exc)
                return False

        if newly_marked_milestones:
            self.db.add_sent_milestones(sub.id, newly_marked_milestones)
        return True

    async def send_test_push(self, sub: SubscriptionRecord) -> str:
        """Send a single test push notification. Returns 'sent', 'expired', or 'failed'."""
        kind_label = KIND_LABELS.get(sub.kind, sub.kind)
        payload = {
            "title": f"🔔 テスト通知（{kind_label} #{sub.number}）",
            "body": "Web Push通知は正常に動作しています。順番が近づいたらお知らせします。",
            "tag": f"dai2-seiriken-test-{sub.kind}-{sub.number}",
            "silent": False,
            "renotify": True,
            "remaining": None,
            "kind": sub.kind,
            "number": sub.number,
            "url": f"./?k={sub.kind}&n={sub.number}",
        }
        async with self._semaphore:
            try:
                await asyncio.to_thread(self._send_sync, sub, payload)
                return "sent"
            except WebPushException as exc:
                status_code = getattr(exc.response, "status_code", None)
                if status_code in (404, 410):
                    logger.info(
                        "Removing expired push subscription on test push id=%s status=%s",
                        sub.id,
                        status_code,
                    )
                    self.db.delete_subscription_by_id(sub.id)
                    return "expired"
                logger.warning(
                    "WebPushException on test push for sub id=%s status=%s: %s",
                    sub.id,
                    status_code,
                    exc,
                )
                return "failed"
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.warning("Unexpected test push error for sub id=%s: %s", sub.id, exc)
                return "failed"

    async def process_kind_update(
        self,
        *,
        round_num: int,
        kind: KindName,
        kind_state: KindState,
        called_changed: bool,
        estimate: EstimateResult,
        suppress_milestones: bool = False,
    ) -> int:
        """Expire ended-kind subscriptions or deliver notifications for active ones."""
        if kind_state.sales_ended or kind_state.guidance_ended:
            reason: Literal["guidance_ended", "sales_ended"] = (
                "sales_ended" if kind_state.sales_ended else "guidance_ended"
            )
            subs = self.db.list_subscriptions(round_num, kind)
            sent_count = 0
            if subs and self.settings.push_enabled:
                tasks = [
                    self._deliver_one(
                        sub,
                        build_end_notice_payload(
                            kind=kind,
                            number=sub.number,
                            reason=reason,
                            called_up_to=kind_state.called_up_to,
                        ),
                        (),
                    )
                    for sub in subs
                ]
                results = await asyncio.gather(*tasks, return_exceptions=False)
                sent_count = sum(1 for ok in results if ok)

            expired = self.db.expire_subscriptions_for_kind(round_num, kind)
            if subs or expired:
                logger.info(
                    "Sent end notice (%d/%d) and expired %d subscriptions for round=%d kind=%s "
                    "(salesEnded=%s, guidanceEnded=%s)",
                    sent_count,
                    len(subs),
                    expired,
                    round_num,
                    kind,
                    kind_state.sales_ended,
                    kind_state.guidance_ended,
                )
            return sent_count

        if suppress_milestones or (self._is_stale_fn is not None and self._is_stale_fn()):
            logger.warning(
                "Skipping milestone Web Push notifications for round=%d kind=%s (no_fresh_data)",
                round_num,
                kind,
            )
            return 0

        if not called_changed or not self.settings.push_enabled:
            return 0

        subs = self.db.list_subscriptions(round_num, kind)
        if not subs:
            return 0

        tasks = []
        for sub in subs:
            decision = evaluate_notification(
                kind=kind,
                number=sub.number,
                called_up_to=kind_state.called_up_to,
                platform=sub.platform,
                sent_milestones=sub.sent_milestones,
                called_changed=True,
                estimate=estimate,
            )
            if not decision.should_send:
                continue
            payload = build_push_payload(
                decision,
                kind=kind,
                number=sub.number,
                called_up_to=kind_state.called_up_to,
            )
            tasks.append(self._deliver_one(sub, payload, decision.newly_marked_milestones))

        if not tasks:
            return 0

        results = await asyncio.gather(*tasks, return_exceptions=False)
        sent_count = sum(1 for ok in results if ok)
        logger.info(
            "Push notifications processed for round=%d kind=%s calledUpTo=%d: sent=%d/%d",
            round_num,
            kind,
            kind_state.called_up_to,
            sent_count,
            len(tasks),
        )
        return sent_count
