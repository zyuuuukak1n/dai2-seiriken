"""Pure validation and transition logic for official state.json."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Literal

VALID_KINDS: tuple[Literal["goods", "lottery"], ...] = ("goods", "lottery")
KindName = Literal["goods", "lottery"]
DIGITS_RE = re.compile(r"^[0-9]+$")


class StateParseError(ValueError):
    """Raised when official state.json violates schemaVersion or field types."""


@dataclass(frozen=True)
class KindState:
    called_up_to: int
    distribution_ended: bool
    guidance_ended: bool
    sales_ended: bool
    updated_at: datetime
    place: str = ""

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "calledUpTo": self.called_up_to,
            "distributionEnded": self.distribution_ended,
            "guidanceEnded": self.guidance_ended,
            "salesEnded": self.sales_ended,
            "updatedAt": format_utc_iso(self.updated_at),
            "place": self.place,
        }

    def has_meaningful_change(self, other: KindState) -> bool:
        return (
            self.called_up_to != other.called_up_to
            or self.distribution_ended != other.distribution_ended
            or self.guidance_ended != other.guidance_ended
            or self.sales_ended != other.sales_ended
            or self.updated_at != other.updated_at
            or self.place != other.place
        )


@dataclass(frozen=True)
class OfficialState:
    schema_version: int
    round: int
    kinds: dict[KindName, KindState]
    updated_at: datetime

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "round": self.round,
            "kinds": {k: v.to_api_dict() for k, v in self.kinds.items()},
            "updatedAt": format_utc_iso(self.updated_at),
        }


@dataclass(frozen=True)
class StateTransition:
    accepted: bool
    round_changed: bool
    reason: str
    changed_kinds: tuple[KindName, ...] = ()
    called_changed_kinds: tuple[KindName, ...] = ()


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _is_strict_bool(value: Any) -> bool:
    return type(value) is bool


def parse_iso_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise StateParseError(f"{field_name} must be a non-empty ISO-8601 string")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise StateParseError(f"{field_name} is not a valid ISO-8601 timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        raise StateParseError(f"{field_name} must include timezone offset")
    return dt.astimezone(timezone.utc)


def format_utc_iso(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_called_up_to(raw: dict[str, Any], kind: str, *, strict: bool) -> int:
    if "calledUpTo" not in raw:
        if strict:
            raise StateParseError(f"kinds.{kind}.calledUpTo must be a non-negative integer")
        return 0
    val = raw["calledUpTo"]
    if _is_strict_int(val) and val >= 0:
        return val
    if not strict and isinstance(val, str):
        cleaned = val.strip()
        if DIGITS_RE.match(cleaned):
            return int(cleaned)
    raise StateParseError(f"kinds.{kind}.calledUpTo must be a non-negative integer")


def _parse_flag(raw: dict[str, Any], kind: str, flag: str, *, strict: bool) -> bool:
    if flag not in raw or (not strict and raw.get(flag) is None):
        if strict:
            raise StateParseError(f"kinds.{kind}.{flag} must be a boolean")
        return False
    val = raw.get(flag)
    if _is_strict_bool(val):
        return val
    raise StateParseError(f"kinds.{kind}.{flag} must be a boolean")


def parse_kind_state(
    raw: Any,
    kind: str,
    *,
    strict: bool = False,
    fallback_updated_at: datetime | None = None,
) -> KindState:
    if not isinstance(raw, dict):
        raise StateParseError(f"kinds.{kind} must be an object")

    called_up_to = _parse_called_up_to(raw, kind, strict=strict)
    distribution_ended = _parse_flag(raw, kind, "distributionEnded", strict=strict)
    guidance_ended = _parse_flag(raw, kind, "guidanceEnded", strict=strict)
    sales_ended = _parse_flag(raw, kind, "salesEnded", strict=strict)

    raw_updated_at = raw.get("updatedAt")
    if raw_updated_at is None:
        if strict:
            updated_at = parse_iso_datetime(raw_updated_at, f"kinds.{kind}.updatedAt")
        else:
            updated_at = (fallback_updated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    else:
        updated_at = parse_iso_datetime(raw_updated_at, f"kinds.{kind}.updatedAt")

    place = raw.get("place", "")
    if place is None:
        place = ""
    if not isinstance(place, str):
        if strict:
            raise StateParseError(f"kinds.{kind}.place must be a string")
        place = ""

    return KindState(
        called_up_to=called_up_to,
        distribution_ended=distribution_ended,
        guidance_ended=guidance_ended,
        sales_ended=sales_ended,
        updated_at=updated_at,
        place=place,
    )


def parse_official_state(
    payload: Any,
    *,
    strict: bool = False,
    now: datetime | None = None,
) -> OfficialState:
    if not isinstance(payload, dict):
        raise StateParseError("Top-level state payload must be a JSON object")

    raw_schema_version = payload.get("schemaVersion")
    if strict:
        if not _is_strict_int(raw_schema_version) or raw_schema_version != 1:
            raise StateParseError(f"Unsupported schemaVersion: {raw_schema_version!r} (expected 1)")
        schema_version = raw_schema_version
    else:
        schema_version = (
            raw_schema_version
            if _is_strict_int(raw_schema_version) and raw_schema_version > 0
            else 1
        )

    round_num = payload.get("round")
    if not _is_strict_int(round_num) or round_num < 0:
        raise StateParseError(f"round must be a non-negative integer, got {round_num!r}")

    default_ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    raw_updated_at = payload.get("updatedAt")
    if raw_updated_at is None:
        if strict:
            top_updated_at = parse_iso_datetime(raw_updated_at, "updatedAt")
        else:
            top_updated_at = None
    else:
        top_updated_at = parse_iso_datetime(raw_updated_at, "updatedAt")

    raw_kinds = payload.get("kinds")
    if not isinstance(raw_kinds, dict):
        raise StateParseError("kinds must be an object")

    fallback_ts = top_updated_at or default_ts
    kinds: dict[KindName, KindState] = {}
    for kind in VALID_KINDS:
        if kind not in raw_kinds:
            raise StateParseError(f"Missing required kind: {kind}")
        kinds[kind] = parse_kind_state(
            raw_kinds[kind],
            kind,
            strict=strict,
            fallback_updated_at=fallback_ts,
        )

    if top_updated_at is None:
        top_updated_at = max(ks.updated_at for ks in kinds.values())

    return OfficialState(
        schema_version=schema_version,
        round=round_num,
        kinds=kinds,
        updated_at=top_updated_at,
    )


def evaluate_state_transition(
    current: OfficialState | None,
    incoming: OfficialState,
) -> StateTransition:
    """Decide whether to accept incoming state, rejecting rollbacks and detecting round changes."""
    if current is None:
        return StateTransition(
            accepted=True,
            round_changed=False,
            reason="initial",
            changed_kinds=VALID_KINDS,
            called_changed_kinds=VALID_KINDS,
        )

    if incoming.round > current.round:
        return StateTransition(
            accepted=True,
            round_changed=True,
            reason="round_increased",
            changed_kinds=VALID_KINDS,
            called_changed_kinds=VALID_KINDS,
        )

    if incoming.round < current.round:
        return StateTransition(
            accepted=False,
            round_changed=False,
            reason="round_rollback",
        )

    # Same round: guard against older updatedAt (e.g. stale CDN edge)
    if incoming.updated_at < current.updated_at:
        return StateTransition(
            accepted=False,
            round_changed=False,
            reason="updated_at_rollback",
        )

    for kind in VALID_KINDS:
        if incoming.kinds[kind].updated_at < current.kinds[kind].updated_at:
            return StateTransition(
                accepted=False,
                round_changed=False,
                reason=f"{kind}_updated_at_rollback",
            )

    changed: list[KindName] = []
    called_changed: list[KindName] = []
    for kind in VALID_KINDS:
        if incoming.kinds[kind].has_meaningful_change(current.kinds[kind]):
            changed.append(kind)
        if incoming.kinds[kind].called_up_to != current.kinds[kind].called_up_to:
            called_changed.append(kind)

    return StateTransition(
        accepted=True,
        round_changed=False,
        reason="updated" if changed else "unchanged",
        changed_kinds=tuple(changed),
        called_changed_kinds=tuple(called_changed),
    )
