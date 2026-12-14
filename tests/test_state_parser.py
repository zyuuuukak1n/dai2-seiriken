"""Unit tests for official state.json parsing, validation, and rollback protection."""

from __future__ import annotations

import copy
import pytest

from app.state_parser import (
    StateParseError,
    evaluate_state_transition,
    parse_official_state,
)


def make_payload(**overrides):
    base = {
        "schemaVersion": 1,
        "round": 9,
        "kinds": {
            "goods": {
                "calledUpTo": 140,
                "distributionEnded": False,
                "guidanceEnded": False,
                "salesEnded": False,
                "updatedAt": "2026-12-12T02:57:31.588Z",
                "place": "",
            },
            "lottery": {
                "calledUpTo": 100,
                "distributionEnded": False,
                "guidanceEnded": False,
                "salesEnded": False,
                "updatedAt": "2026-12-12T02:50:54.062Z",
                "place": "",
            },
        },
        "updatedAt": "2026-12-12T02:57:31.588Z",
    }
    base.update(overrides)
    return base


def test_parse_valid_state():
    state = parse_official_state(make_payload())
    assert state.schema_version == 1
    assert state.round == 9
    assert state.kinds["goods"].called_up_to == 140
    assert state.kinds["lottery"].called_up_to == 100
    assert state.kinds["goods"].sales_ended is False


@pytest.mark.parametrize("bad_version", [0, 2, "1", True, None])
def test_rejects_invalid_schema_version(bad_version):
    with pytest.raises(StateParseError):
        parse_official_state(make_payload(schemaVersion=bad_version), strict=True)


@pytest.mark.parametrize("bad_called", [-1, "abc", 140.5, True, None])
def test_rejects_invalid_called_up_to(bad_called):
    payload = make_payload()
    payload["kinds"]["goods"]["calledUpTo"] = bad_called
    with pytest.raises(StateParseError):
        parse_official_state(payload)


def test_rejects_missing_kind():
    payload = make_payload()
    del payload["kinds"]["lottery"]
    with pytest.raises(StateParseError):
        parse_official_state(payload)


def test_rejects_non_bool_flag():
    payload = make_payload()
    payload["kinds"]["lottery"]["salesEnded"] = "false"
    with pytest.raises(StateParseError):
        parse_official_state(payload)


def test_rejects_invalid_timestamp():
    payload = make_payload(updatedAt="not-a-date")
    with pytest.raises(StateParseError):
        parse_official_state(payload)


def test_rejects_older_updated_at_in_same_round():
    current = parse_official_state(make_payload())
    older = copy.deepcopy(make_payload())
    older["updatedAt"] = "2026-12-12T02:55:00.000Z"
    incoming = parse_official_state(older)

    tr = evaluate_state_transition(current, incoming)
    assert tr.accepted is False
    assert tr.reason == "updated_at_rollback"


def test_rejects_older_round():
    current = parse_official_state(make_payload(round=9))
    incoming = parse_official_state(make_payload(round=8))

    tr = evaluate_state_transition(current, incoming)
    assert tr.accepted is False
    assert tr.reason == "round_rollback"


def test_detects_round_increase():
    current = parse_official_state(make_payload(round=9))
    next_round = make_payload(round=10)
    next_round["kinds"]["goods"]["calledUpTo"] = 0
    next_round["kinds"]["lottery"]["calledUpTo"] = 0
    incoming = parse_official_state(next_round)

    tr = evaluate_state_transition(current, incoming)
    assert tr.accepted is True
    assert tr.round_changed is True


def test_detects_single_kind_change():
    current = parse_official_state(make_payload())
    updated = make_payload()
    updated["kinds"]["lottery"]["calledUpTo"] = 110
    updated["kinds"]["lottery"]["updatedAt"] = "2026-12-12T02:59:00.000Z"
    updated["updatedAt"] = "2026-12-12T02:59:00.000Z"
    incoming = parse_official_state(updated)

    tr = evaluate_state_transition(current, incoming)
    assert tr.accepted is True
    assert tr.round_changed is False
    assert tr.changed_kinds == ("lottery",)
    assert tr.called_changed_kinds == ("lottery",)


@pytest.mark.parametrize(("raw_val", "expected"), [("140", 140), ("0", 0), (" 42 ", 42)])
def test_tolerant_parses_numeric_string_called_up_to(raw_val, expected):
    payload = make_payload()
    payload["kinds"]["goods"]["calledUpTo"] = raw_val
    state = parse_official_state(payload)
    assert state.kinds["goods"].called_up_to == expected


def test_tolerant_defaults_missing_flags_to_false():
    payload = make_payload()
    for flag in ("distributionEnded", "guidanceEnded", "salesEnded"):
        del payload["kinds"]["goods"][flag]
    payload["kinds"]["lottery"]["distributionEnded"] = None
    del payload["kinds"]["lottery"]["guidanceEnded"]
    del payload["kinds"]["lottery"]["salesEnded"]

    state = parse_official_state(payload)
    for kind in ("goods", "lottery"):
        assert state.kinds[kind].distribution_ended is False
        assert state.kinds[kind].guidance_ended is False
        assert state.kinds[kind].sales_ended is False


def test_tolerant_ignores_unknown_fields_and_missing_optional_fields():
    payload = {
        "round": 11,
        "schemaVersion": 2,
        "extraTopField": {"nested": True},
        "kinds": {
            "goods": {
                "calledUpTo": "88",
                "unknownKindAttr": "ignored",
            },
            "lottery": {
                "calledUpTo": 45,
                "salesEnded": True,
                "anotherExtra": 123,
            },
            "vip": {
                "calledUpTo": 999,
            },
        },
    }
    state = parse_official_state(payload)
    assert state.round == 11
    assert state.schema_version == 2
    assert state.kinds["goods"].called_up_to == 88
    assert state.kinds["goods"].distribution_ended is False
    assert state.kinds["goods"].guidance_ended is False
    assert state.kinds["goods"].sales_ended is False
    assert state.kinds["lottery"].called_up_to == 45
    assert state.kinds["lottery"].sales_ended is True
    assert set(state.kinds.keys()) == {"goods", "lottery"}


@pytest.mark.parametrize(
    "mutator",
    [
        lambda p: p.pop("round"),
        lambda p: p.__setitem__("round", "9"),
        lambda p: p.__setitem__("round", True),
        lambda p: p.__setitem__("round", None),
        lambda p: p.__setitem__("round", -1),
        lambda p: p.__setitem__("round", 9.5),
        lambda p: p.pop("kinds"),
        lambda p: p.__setitem__("kinds", []),
        lambda p: p["kinds"].pop("goods"),
        lambda p: p["kinds"].pop("lottery"),
        lambda p: p["kinds"].__setitem__("goods", "invalid"),
    ],
)
def test_tolerant_rejects_missing_or_invalid_required_fields(mutator):
    payload = make_payload()
    mutator(payload)
    with pytest.raises(StateParseError):
        parse_official_state(payload)
