"""Tests for pure JS share-card aspect-ratio layout and multi-row queue layout."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
SHARE_LAYOUT_JS = STATIC_DIR / "share-card-layout.js"
QUEUE_CANVAS_JS = STATIC_DIR / "queue-canvas.js"
SCHEDULE_HELPER_JS = STATIC_DIR / "schedule-helper.js"
SCHEDULE_JSON = STATIC_DIR / "schedule.json"

NODE_BIN = shutil.which("node")


def _run_node_json(script: str):
    assert NODE_BIN is not None, "node executable is required for frontend layout tests"
    proc = subprocess.run(
        [NODE_BIN, "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node script failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout)


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
@pytest.mark.parametrize(
    ("src_w", "src_h"),
    [
        (640, 448),   # Mobile DPR=2 (~1.43)
        (1236, 448),  # Desktop DPR=2 (~2.76)
        (1902, 448),  # Share card export canvas (~4.25)
        (2000, 200),  # Ultra-wide (10.0)
        (300, 300),   # Square (1.0)
    ],
)
def test_share_card_layout_preserves_aspect_ratio(src_w: int, src_h: int):
    script = f"""
    const layout = require({json.dumps(str(SHARE_LAYOUT_JS))});
    const res = layout.computeShareCardLayout({src_w}, {src_h}, 1200, 630);
    console.log(JSON.stringify(res));
    """
    res = _run_node_json(script)
    frame = res["canvasFrame"]
    draw = res["canvasDrawRect"]

    src_ratio = src_w / src_h
    draw_ratio = draw["width"] / draw["height"]
    assert abs(draw_ratio - src_ratio) < 1e-6

    # Drawn rectangle must fit completely inside canvasFrame
    assert draw["x"] >= frame["x"] - 1e-6
    assert draw["y"] >= frame["y"] - 1e-6
    assert draw["x"] + draw["width"] <= frame["x"] + frame["width"] + 1e-6
    assert draw["y"] + draw["height"] <= frame["y"] + frame["height"] + 1e-6

    # Centered inside frame
    frame_cx = frame["x"] + frame["width"] / 2
    frame_cy = frame["y"] + frame["height"] / 2
    draw_cx = draw["x"] + draw["width"] / 2
    draw_cy = draw["y"] + draw["height"] / 2
    assert abs(draw_cx - frame_cx) < 1e-6
    assert abs(draw_cy - frame_cy) < 1e-6


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_share_card_export_canvas_size_matches_slot_aspect():
    script = f"""
    const layout = require({json.dumps(str(SHARE_LAYOUT_JS))});
    const exp = layout.computeExportCanvasSize(layout.DEFAULT_SLOT, 224);
    const res = layout.computeShareCardLayout(exp.width * 2, exp.height * 2, 1200, 630);
    console.log(JSON.stringify({{ exp, res }}));
    """
    data = _run_node_json(script)
    frame = data["res"]["canvasFrame"]
    draw = data["res"]["canvasDrawRect"]

    # Export canvas fills virtually the entire slot while keeping 1:1 aspect ratio
    assert abs(draw["width"] - frame["width"]) <= 3.0
    assert abs(draw["height"] - frame["height"]) <= 1.0


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_queue_layout_shows_all_ahead_up_to_60_and_compresses_above_60():
    script = f"""
    const {{ QueueLayout }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const cases = {{
      rem26Desktop: QueueLayout.computeQueuePlan({{ width: 618, height: 224, calledUpTo: 100, myNumber: 126 }}),
      rem26Mobile: QueueLayout.computeQueuePlan({{ width: 320, height: 224, calledUpTo: 100, myNumber: 126 }}),
      rem60Desktop: QueueLayout.computeQueuePlan({{ width: 618, height: 224, calledUpTo: 100, myNumber: 160 }}),
      rem60Mobile: QueueLayout.computeQueuePlan({{ width: 300, height: 224, calledUpTo: 100, myNumber: 160 }}),
      rem61Desktop: QueueLayout.computeQueuePlan({{ width: 618, height: 224, calledUpTo: 100, myNumber: 161 }}),
      rem120Desktop: QueueLayout.computeQueuePlan({{ width: 618, height: 224, calledUpTo: 100, myNumber: 220 }}),
      calledDesktop: QueueLayout.computeQueuePlan({{ width: 618, height: 224, calledUpTo: 130, myNumber: 126 }}),
    }};
    console.log(JSON.stringify(cases));
    """
    cases = _run_node_json(script)

    # remaining=26: 25 ahead + self = 26 (1:1, uncompressed)
    for key in ("rem26Desktop", "rem26Mobile"):
        p = cases[key]
        assert p["aheadCount"] == 25
        assert p["aheadFigures"] == 25
        assert p["isCompressed"] is False
        assert p["compressionLabel"] is None
        self_figs = [f for f in p["figures"] if f["isSelf"]]
        assert len(self_figs) == 1
        assert self_figs[0]["ticketNum"] == 126

    # remaining=60: 59 ahead + self = 60 (1:1, uncompressed, multi-row snake queue)
    for key in ("rem60Desktop", "rem60Mobile"):
        p = cases[key]
        assert p["aheadCount"] == 59
        assert p["aheadFigures"] == 59
        assert p["isCompressed"] is False
        assert p["numRows"] >= 2
        assert len(p["barriers"]) == p["numRows"] - 1
        assert p["shopX"] > p["queueRightX"]
        for fig in p["figures"]:
            assert 0 < fig["x"] < p["shopX"]
            assert 40 < fig["y"] < p["height"]

    # remaining=61: compressed to 60 figures (59 ahead + self), explicit label (not "1体=約1人")
    p61 = cases["rem61Desktop"]
    assert p61["isCompressed"] is True
    assert p61["aheadFigures"] == 59
    assert "1体=約1.1人" in p61["compressionLabel"]

    # remaining=120: compressed to 60 figures, 1体=約2人
    p120 = cases["rem120Desktop"]
    assert p120["isCompressed"] is True
    assert p120["aheadFigures"] == 59
    assert "1体=約2人" in p120["compressionLabel"]
    assert "前に119人" in p120["compressionLabel"]

    # called state: user is at slot 0 in front of the shop
    p_called = cases["calledDesktop"]
    assert p_called["isCalled"] is True
    assert p_called["mode"] == "called"
    self_called = [f for f in p_called["figures"] if f["isSelf"]]
    assert len(self_called) == 1
    assert self_called[0]["slot"] == 0


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_queue_layout_free_entry_mode_for_guidance_ended():
    script = f"""
    const {{ QueueLayout }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const cases = {{
      freeWithNum: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 140, myNumber: 200,
        guidanceEnded: true, salesEnded: false
      }}),
      freeNoNum: QueueLayout.computeQueuePlan({{
        width: 320, height: 224, calledUpTo: 140, myNumber: null,
        guidanceEnded: true, salesEnded: false
      }}),
      salesEndedOverridesGuidance: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 140, myNumber: 200,
        guidanceEnded: true, salesEnded: true
      }}),
    }};
    console.log(JSON.stringify(cases));
    """
    cases = _run_node_json(script)

    for key in ("freeWithNum", "freeNoNum"):
        p = cases[key]
        assert p["mode"] == "free-entry"
        assert p["isFreeEntry"] is True
        assert p["isCalled"] is False
        assert p["barriers"] == []
        assert p["isCompressed"] is False
        assert p["compressionLabel"] is None
        assert len(p["figures"]) >= 4
        for fig in p["figures"]:
            assert 0 < fig["x"] < p["shopX"]
            assert 40 < fig["y"] < p["height"]

    assert len([f for f in cases["freeWithNum"]["figures"] if f["isSelf"]]) == 1
    assert len([f for f in cases["freeNoNum"]["figures"] if f["isSelf"]]) == 0

    # salesEnded takes precedence over guidanceEnded
    assert cases["salesEndedOverridesGuidance"]["mode"] != "free-entry"
    assert cases["salesEndedOverridesGuidance"]["isFreeEntry"] is False


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_schedule_helper_tokyo_partition_and_highlighting():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const osaka = data.venues.find((v) => v.date === "2026-12-12");

    const out = {{
      tokyoMidnight: helper.getTokyoNowParts(new Date("2026-12-11T15:30:00Z")),
      partToday: helper.partitionVenues(data.venues, "2026-12-12"),
      partOffDay: helper.partitionVenues(data.venues, "2026-12-15"),
      dateJa: helper.formatDateJa("2026-12-12"),
      at0930: helper.classifyScheduleItems(osaka.items, 9 * 60 + 30),
      at1105: helper.classifyScheduleItems(osaka.items, 11 * 60 + 5),
      at1655: helper.classifyScheduleItems(osaka.items, 16 * 60 + 55),
      at1800: helper.classifyScheduleItems(osaka.items, 18 * 60),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # Asia/Tokyo conversion across UTC day boundary
    assert out["tokyoMidnight"]["dateStr"] == "2026-12-12"
    assert out["tokyoMidnight"]["minutes"] == 30
    assert out["tokyoMidnight"]["timeLabel"] == "00:30"
    assert out["dateJa"] == "12/12(土)"

    # Venue partitioning
    assert len(out["partToday"]["todayVenues"]) == 1
    assert out["partToday"]["todayVenues"][0]["city"] == "大阪"
    assert len(out["partToday"]["otherVenues"]) == 6
    assert len(out["partOffDay"]["todayVenues"]) == 0
    assert len(out["partOffDay"]["otherVenues"]) == 7

    # 09:30 -> before first items: highlights both 10:30-starting items as nearest upcoming
    hl_0930 = [r for r in out["at0930"] if r["highlight"] != "none"]
    assert {r["time"] for r in hl_0930} == {"10:30-11:00", "10:30-13:30"}
    assert all(r["highlight"] == "nearest" and r["badgeText"] == "次の予定" for r in hl_0930)

    # 11:05 -> overlapping active items: 10:30-13:30, 11:00-11:10, 11:00-13:50 are all ongoing
    hl_1105 = [r for r in out["at1105"] if r["highlight"] != "none"]
    assert {r["time"] for r in hl_1105} == {"10:30-13:30", "11:00-11:10", "11:00-13:50"}
    assert all(r["highlight"] == "active" and r["badgeText"] == "進行中" for r in hl_1105)

    # 16:55 -> equidistant between 14:00-16:50 (past, 5m) and 17:00-17:45 (upcoming, 5m): prefers upcoming
    hl_1655 = [r for r in out["at1655"] if r["highlight"] != "none"]
    assert len(hl_1655) == 1
    assert hl_1655[0]["time"] == "17:00-17:45"
    assert hl_1655[0]["highlight"] == "nearest"
    assert hl_1655[0]["badgeText"] == "次の予定"

    # 18:00 -> after all items: highlights 17:00-17:45 as nearest past
    hl_1800 = [r for r in out["at1800"] if r["highlight"] != "none"]
    assert len(hl_1800) == 1
    assert hl_1800[0]["time"] == "17:00-17:45"
    assert hl_1800[0]["highlight"] == "nearest"
    assert hl_1800[0]["badgeText"] == "直近"


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_schedule_kind_operating_status_all_phases():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const evalAt = (dateStr, hh, mm, kind) =>
      helper.evaluateKindScheduleStatus(venues, kind, {{ dateStr, minutes: hh * 60 + mm }});

    const out = {{
      // 1. 開始前 (Osaka 2026-12-12 09:30)
      beforeStartLottery: evalAt("2026-12-12", 9, 30, "lottery"),
      beforeStartGoods: evalAt("2026-12-12", 9, 30, "goods"),

      // 2. 会員先行くじ (Osaka 10:45 -> lottery member_early, goods paused; Fukuoka 13:15 -> member_early)
      earlyLottery: evalAt("2026-12-12", 10, 45, "lottery"),
      earlyGoods: evalAt("2026-12-12", 10, 45, "goods"),
      fukuokaEarlyLottery: evalAt("2026-12-13", 13, 15, "lottery"),
      fukuokaEarlyGoods: evalAt("2026-12-13", 13, 15, "goods"),

      // 3. 上映前物販・くじ (Osaka 11:30 -> both active)
      preScreenLottery: evalAt("2026-12-12", 11, 30, "lottery"),
      preScreenGoods: evalAt("2026-12-12", 11, 30, "goods"),

      // 4. 上映中 (Osaka 14:30 via UTC Date -> 2026-12-12T05:30:00Z)
      duringScreenLottery: helper.evaluateKindScheduleStatus(
        venues, "lottery", new Date("2026-12-12T05:30:00Z")
      ),
      duringScreenGoods: helper.evaluateKindScheduleStatus(
        venues, "goods", new Date("2026-12-12T05:30:00Z")
      ),

      // 5. 上映後物販1 (Osaka 16:15 -> both goods and lottery active; lottery includes post-screening note)
      post1Lottery: evalAt("2026-12-12", 16, 15, "lottery"),
      post1Goods: evalAt("2026-12-12", 16, 15, "goods"),

      // 5b. 上映後物販の合間 (Osaka 16:45 -> both paused until Osaka 2)
      betweenPostLottery: evalAt("2026-12-12", 16, 45, "lottery"),
      betweenPostGoods: evalAt("2026-12-12", 16, 45, "goods"),

      // 5c. 上映後物販2 (Osaka 17:20 -> both active)
      post2Lottery: evalAt("2026-12-12", 17, 20, "lottery"),
      post2Goods: evalAt("2026-12-12", 17, 20, "goods"),

      // 6. 終了後 (Osaka 18:00 -> both ended for day)
      afterEndLottery: evalAt("2026-12-12", 18, 0, "lottery"),
      afterEndGoods: evalAt("2026-12-12", 18, 0, "goods"),

      // 7. 開催日以外 (2026-12-15 12:00 -> off_day with next venue Chiba 12/19)
      offDayLottery: evalAt("2026-12-15", 12, 0, "lottery"),
      offDayGoods: evalAt("2026-12-15", 12, 0, "goods"),

      // 7b. 全日程終了後 (2026-12-28 12:00 -> all_ended)
      allEndedLottery: evalAt("2026-12-28", 12, 0, "lottery"),
      allEndedGoods: evalAt("2026-12-28", 12, 0, "goods"),

      // 8. Back-to-back boundary on Tokyo 12/27 (15:59 vs 16:00)
      tokyo1559Goods: evalAt("2026-12-27", 15, 59, "goods"),
      tokyo1600Goods: evalAt("2026-12-27", 16, 0, "goods"),
      tokyo1600Lottery: evalAt("2026-12-27", 16, 0, "lottery"),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # 1. 開始前
    assert out["beforeStartLottery"]["linked"] is True
    assert out["beforeStartLottery"]["status"] == "paused"
    assert out["beforeStartLottery"]["isPaused"] is True
    assert out["beforeStartLottery"]["isBeforeStart"] is True
    assert out["beforeStartLottery"]["isEndedForDay"] is False
    assert out["beforeStartLottery"]["pillLabel"] == "開始前"
    assert out["beforeStartLottery"]["summaryText"] == "開始前 — 次は10:30〜 会員先行くじ（全公演共通）"

    assert out["beforeStartGoods"]["linked"] is True
    assert out["beforeStartGoods"]["status"] == "paused"
    assert out["beforeStartGoods"]["isBeforeStart"] is True
    assert out["beforeStartGoods"]["pillLabel"] == "開始前"
    assert out["beforeStartGoods"]["summaryText"] == "開始前 — 次は11:00〜 上映前物販・くじ"

    # 2. 会員先行くじ（整理券運用開始前の事前購入制: くじは会員先行中、物販は開始前）
    assert out["earlyLottery"]["status"] == "member_early"
    assert out["earlyLottery"]["isActive"] is False
    assert out["earlyLottery"]["isPaused"] is True
    assert out["earlyLottery"]["isMemberEarly"] is True
    assert out["earlyLottery"]["isBeforeStart"] is True
    assert out["earlyLottery"]["pillLabel"] == "会員先行中"
    assert (
        out["earlyLottery"]["summaryText"]
        == "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は11:00の上映前物販・くじから始まります"
    )
    assert out["earlyLottery"]["activeSlotText"] == ""
    assert out["earlyLottery"]["slotNoteText"] == ""
    assert out["earlyLottery"]["nextSlot"]["startTime"] == "11:00"
    assert out["earlyLottery"]["nextSlot"]["label"] == "上映前物販・くじ"

    assert out["earlyGoods"]["status"] == "paused"
    assert out["earlyGoods"]["isPaused"] is True
    assert out["earlyGoods"]["isMemberEarly"] is False
    assert out["earlyGoods"]["isBeforeStart"] is True
    assert out["earlyGoods"]["pillLabel"] == "開始前"
    assert out["earlyGoods"]["summaryText"] == "開始前 — 次は11:00〜 上映前物販・くじ"
    assert out["earlyGoods"]["slotNoteText"] == ""

    assert out["fukuokaEarlyLottery"]["status"] == "member_early"
    assert out["fukuokaEarlyLottery"]["isMemberEarly"] is True
    assert out["fukuokaEarlyLottery"]["pillLabel"] == "会員先行中"
    assert (
        out["fukuokaEarlyLottery"]["summaryText"]
        == "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は13:30の上映前物販・くじから始まります"
    )
    assert out["fukuokaEarlyGoods"]["status"] == "paused"
    assert out["fukuokaEarlyGoods"]["isBeforeStart"] is True
    assert out["fukuokaEarlyGoods"]["pillLabel"] == "開始前"
    assert out["fukuokaEarlyGoods"]["summaryText"] == "開始前 — 次は13:30〜 上映前物販・くじ"

    # 3. 上映前物販・くじ
    for key in ("preScreenLottery", "preScreenGoods"):
        assert out[key]["status"] == "active"
        assert out[key]["isActive"] is True
        assert out[key]["isPaused"] is False
        assert out[key]["activeSlotText"] == "上映前物販・くじ 11:00〜13:50"
        assert out[key]["slotNoteText"] == ""

    # 4. 上映中 (Asia/Tokyo conversion from UTC Date -> both pause until 上映後物販)
    for key in ("duringScreenLottery", "duringScreenGoods"):
        assert out[key]["status"] == "paused"
        assert out[key]["isPaused"] is True
        assert out[key]["isEndedForDay"] is False
        assert out[key]["summaryText"] == "休止中 — 次は16:00〜 大阪1 上映後物販"
        assert out[key]["slotNoteText"] == ""

    # 5. 上映後物販（物販・インチキくじ両方とも稼働中、整理券なし運用注記＋くじは当日分残存注記）
    assert out["post1Lottery"]["status"] == "active"
    assert out["post1Lottery"]["isActive"] is True
    assert out["post1Lottery"]["isPaused"] is False
    assert out["post1Lottery"]["activeSlotText"] == "大阪1 上映後物販 16:00〜16:30"
    assert "上映後は整理券なしの通常整列です" in out["post1Lottery"]["slotNoteText"]
    assert "当日分が残っている場合のみ開催" in out["post1Lottery"]["slotNoteText"]

    assert out["post1Goods"]["status"] == "active"
    assert out["post1Goods"]["activeSlotText"] == "大阪1 上映後物販 16:00〜16:30"
    assert "上映後は整理券なしの通常整列です" in out["post1Goods"]["slotNoteText"]

    for key in ("betweenPostLottery", "betweenPostGoods"):
        assert out[key]["status"] == "paused"
        assert out[key]["summaryText"] == "休止中 — 次は17:00〜 大阪2 上映後物販"
        assert out[key]["slotNoteText"] == ""

    assert out["post2Lottery"]["status"] == "active"
    assert out["post2Lottery"]["activeSlotText"] == "大阪2 上映後物販 17:00〜17:45"
    assert "上映後は整理券なしの通常整列です" in out["post2Lottery"]["slotNoteText"]
    assert "当日分が残っている場合のみ開催" in out["post2Lottery"]["slotNoteText"]

    assert out["post2Goods"]["status"] == "active"
    assert out["post2Goods"]["activeSlotText"] == "大阪2 上映後物販 17:00〜17:45"
    assert "上映後は整理券なしの通常整列です" in out["post2Goods"]["slotNoteText"]

    # 6. 終了後
    for key in ("afterEndLottery", "afterEndGoods"):
        assert out[key]["status"] == "ended"
        assert out[key]["isPaused"] is True
        assert out[key]["isEndedForDay"] is True
        assert out[key]["summaryText"] == "本日の受付は終了しました"

    # 7. 開催日以外（次回開催あり）
    for key in ("offDayLottery", "offDayGoods"):
        assert out[key]["linked"] is True
        assert out[key]["status"] == "off_day"
        assert out[key]["isActive"] is False
        assert out[key]["isPaused"] is True
        assert out[key]["isOffDay"] is True
        assert out[key]["isAllEnded"] is False
        assert out[key]["isEndedForDay"] is False
        assert out[key]["summaryText"] == "休止中 — 次回は12/19（土）千葉"
        assert out[key]["nextVenue"]["date"] == "2026-12-19"
        assert out[key]["nextVenue"]["city"] == "千葉"

    # 7b. 全日程終了後
    for key in ("allEndedLottery", "allEndedGoods"):
        assert out[key]["linked"] is True
        assert out[key]["status"] == "all_ended"
        assert out[key]["isActive"] is False
        assert out[key]["isPaused"] is True
        assert out[key]["isOffDay"] is True
        assert out[key]["isAllEnded"] is True
        assert out[key]["isEndedForDay"] is True
        assert out[key]["summaryText"] == "全公演が終了しました"
        assert out[key]["pillLabel"] == "全公演終了"
        assert out[key]["nextVenue"] is None

    # 8. Back-to-back boundary (15:59 vs 16:00)
    assert out["tokyo1559Goods"]["status"] == "active"
    assert out["tokyo1559Goods"]["activeSlotText"] == "上映前物販・くじ 11:00〜16:00"
    assert out["tokyo1600Goods"]["status"] == "active"
    assert out["tokyo1600Goods"]["activeSlotText"] == "東京3 上映後物販 16:00〜16:30"
    assert "上映後は整理券なしの通常整列です" in out["tokyo1600Goods"]["slotNoteText"]
    assert out["tokyo1600Lottery"]["status"] == "active"
    assert out["tokyo1600Lottery"]["activeSlotText"] == "東京3 上映後物販 16:00〜16:30"
    assert "上映後は整理券なしの通常整列です" in out["tokyo1600Lottery"]["slotNoteText"]
    assert "当日分が残っている場合のみ開催" in out["tokyo1600Lottery"]["slotNoteText"]


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_resolve_kind_display_mode_schedule_priority_over_official_flags():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const freshTs = "2026-12-12T04:50:00.000Z"; // 2026-12-12 13:50 JST (same day)
    const stalePrevTs = "2026-12-11T12:00:00.000Z"; // 2026-12-11 21:00 JST (previous day)
    const beforeStartSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 9 * 60 + 30
    }});
    const memberEarlyLotterySchedule = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-12", minutes: 10 * 60 + 45
    }});
    const memberEarlyGoodsSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 10 * 60 + 45
    }});
    const pausedSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 14 * 60 + 30
    }});
    const activeSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 11 * 60 + 30
    }});
    const endedSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 18 * 60
    }});
    const offDaySchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-15", minutes: 14 * 60 + 30
    }});
    const allEndedSchedule = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-28", minutes: 12 * 60
    }});

    const noFlags = {{ calledUpTo: 140, salesEnded: false, guidanceEnded: false, distributionEnded: false, updatedAt: freshTs }};
    const guidanceFlags = {{ calledUpTo: 140, salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: freshTs }};
    const salesFlags = {{ calledUpTo: 140, salesEnded: true, guidanceEnded: false, distributionEnded: true, updatedAt: freshTs }};
    const distFlags = {{ calledUpTo: 140, salesEnded: false, guidanceEnded: false, distributionEnded: true, updatedAt: freshTs }};
    const staleGuidanceFlags = {{ calledUpTo: 420, salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: stalePrevTs }};

    const wrap = (kd, sched) => {{
      const mode = helper.resolveKindDisplayMode(kd, sched);
      return {{ mode, tabBadge: helper.getTabBadgeText(mode, kd) }};
    }};

    const out = {{
      normalPaused: wrap(noFlags, pausedSchedule),
      normalActive: wrap(noFlags, activeSchedule),
      beforeStartGuidance: wrap(guidanceFlags, beforeStartSchedule),
      memberEarlyNoFlags: wrap(noFlags, memberEarlyLotterySchedule),
      memberEarlyGuidance: wrap(guidanceFlags, memberEarlyLotterySchedule),
      memberEarlySalesEnded: wrap(salesFlags, memberEarlyLotterySchedule),
      memberEarlyDistEnded: wrap(distFlags, memberEarlyLotterySchedule),
      memberEarlyStaleGuidance: wrap(staleGuidanceFlags, memberEarlyLotterySchedule),
      memberEarlyGoodsGuidance: wrap(guidanceFlags, memberEarlyGoodsSchedule),
      pausedGuidance: wrap(guidanceFlags, pausedSchedule),
      pausedSalesEnded: wrap(salesFlags, pausedSchedule),
      pausedDistEnded: wrap(distFlags, pausedSchedule),
      endedGuidance: wrap(guidanceFlags, endedSchedule),
      endedSalesEnded: wrap(salesFlags, endedSchedule),
      offDayGuidance: wrap(guidanceFlags, offDaySchedule),
      allEndedSalesEnded: wrap(salesFlags, allEndedSchedule),
      activeGuidance: wrap(guidanceFlags, activeSchedule),
      activeSalesEnded: wrap(salesFlags, activeSchedule),
      activeDistEnded: wrap(distFlags, activeSchedule),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # Normal paused & active
    assert out["normalPaused"]["mode"]["isSchedulePaused"] is True
    assert out["normalPaused"]["mode"]["pauseSummaryText"] == "休止中 — 次は16:00〜 大阪1 上映後物販"
    assert out["normalPaused"]["mode"]["activeSlotText"] == ""
    assert out["normalPaused"]["mode"]["pushDisabled"] is False
    assert out["normalPaused"]["tabBadge"] == "休止中"

    assert out["normalActive"]["mode"]["isSchedulePaused"] is False
    assert out["normalActive"]["mode"]["activeSlotText"] == "上映前物販・くじ 11:00〜13:50"
    assert out["normalActive"]["mode"]["pushDisabled"] is False
    assert out["normalActive"]["tabBadge"] == "#140"

    # 会員先行くじ（公式フラグ有無・前日データ問わず「会員先行中」表示、公式フラグ抑止、列アニメ休止中、通知事前登録可）
    for key in (
        "memberEarlyNoFlags",
        "memberEarlyGuidance",
        "memberEarlySalesEnded",
        "memberEarlyDistEnded",
        "memberEarlyStaleGuidance",
    ):
        m = out[key]["mode"]
        assert m["isMemberEarly"] is True
        assert m["isSchedulePaused"] is True
        assert m["isScheduleEndedForDay"] is False
        assert m["isFreeEntry"] is False
        assert m["isSalesEnded"] is False
        assert m["isDistributionEndedOnly"] is False
        assert m["hasOfficialFlag"] is False
        assert m["activeSlotText"] == ""
        assert m["pausePillLabel"] == "会員先行中"
        assert (
            m["pauseSummaryText"]
            == "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は11:00の上映前物販・くじから始まります"
        )
        assert m["pushDisabled"] is False
        assert m["nextSlot"]["startTime"] == "11:00"
        assert m["nextSlot"]["label"] == "上映前物販・くじ"
        assert out[key]["tabBadge"] == "会員先行中"

    assert out["memberEarlyStaleGuidance"]["mode"]["isStaleOfficialData"] is True
    assert out["memberEarlyGuidance"]["mode"]["isStaleOfficialData"] is False

    # 会員先行くじ時間帯の物販タブは「開始前 — 次は11:00〜 上映前物販・くじ」
    meg = out["memberEarlyGoodsGuidance"]["mode"]
    assert meg["isMemberEarly"] is False
    assert meg["isBeforeStart"] is True
    assert meg["isSchedulePaused"] is True
    assert meg["isFreeEntry"] is False
    assert meg["pausePillLabel"] == "開始前"
    assert meg["pauseSummaryText"] == "開始前 — 次は11:00〜 上映前物販・くじ"
    assert out["memberEarlyGoodsGuidance"]["tabBadge"] == "開始前"

    # 休止中 (mid-day pause) + guidanceEnded/salesEnded/distributionEnded -> schedule pause wins, pre-reg allowed
    for key in ("pausedGuidance", "pausedSalesEnded", "pausedDistEnded"):
        m = out[key]["mode"]
        assert m["isSchedulePaused"] is True
        assert m["isScheduleEndedForDay"] is False
        assert m["isBeforeStart"] is False
        assert m["isFreeEntry"] is False
        assert m["isSalesEnded"] is False
        assert m["isDistributionEndedOnly"] is False
        assert m["hasOfficialFlag"] is False
        assert m["activeSlotText"] == ""
        assert m["pausePillLabel"] == "休止中"
        assert m["pauseSummaryText"] == "休止中 — 次は16:00〜 大阪1 上映後物販"
        assert m["pushDisabled"] is False
        assert out[key]["tabBadge"] == "休止中"

    # 開始前 + guidanceEnded=true -> 開始前, push disabled, badge "開始前"
    bs = out["beforeStartGuidance"]["mode"]
    assert bs["isSchedulePaused"] is True
    assert bs["isBeforeStart"] is True
    assert bs["isFreeEntry"] is False
    assert bs["pushDisabled"] is True
    assert bs["pausePillLabel"] == "開始前"
    assert bs["pauseSummaryText"] == "開始前 — 次は11:00〜 上映前物販・くじ"
    assert out["beforeStartGuidance"]["tabBadge"] == "開始前"

    # 本日終了 + guidanceEnded=true / salesEnded=true -> 本日終了, push disabled, badge "本日終了"
    for key in ("endedGuidance", "endedSalesEnded"):
        m = out[key]["mode"]
        assert m["isSchedulePaused"] is True
        assert m["isScheduleEndedForDay"] is True
        assert m["isFreeEntry"] is False
        assert m["isSalesEnded"] is False
        assert m["pushDisabled"] is True
        assert m["pauseSummaryText"] == "本日の受付は終了しました"
        assert out[key]["tabBadge"] == "本日終了"

    # 開催日以外 + guidanceEnded=true -> 休止中, push disabled, badge "休止中"
    od = out["offDayGuidance"]["mode"]
    assert od["isSchedulePaused"] is True
    assert od["isOffDay"] is True
    assert od["isFreeEntry"] is False
    assert od["pushDisabled"] is True
    assert od["pauseSummaryText"] == "休止中 — 次回は12/19（土）千葉"
    assert out["offDayGuidance"]["tabBadge"] == "休止中"

    # 全公演終了 + salesEnded=true -> 全公演終了, push disabled, badge "公演終了"
    ae = out["allEndedSalesEnded"]["mode"]
    assert ae["isSchedulePaused"] is True
    assert ae["isAllEnded"] is True
    assert ae["isSalesEnded"] is False
    assert ae["pushDisabled"] is True
    assert out["allEndedSalesEnded"]["tabBadge"] == "公演終了"

    # 稼働中 + guidanceEnded=true -> 券なし表示 & 券なしOKバッジ
    ag = out["activeGuidance"]["mode"]
    assert ag["isSchedulePaused"] is False
    assert ag["isFreeEntry"] is True
    assert ag["isSalesEnded"] is False
    assert ag["pushDisabled"] is True
    assert ag["activeSlotText"] == "上映前物販・くじ 11:00〜13:50"
    assert out["activeGuidance"]["tabBadge"] == "券なしOK"

    # 稼働中 + salesEnded=true -> 販売終了表示 & 販売終了バッジ
    asales = out["activeSalesEnded"]["mode"]
    assert asales["isSchedulePaused"] is False
    assert asales["isSalesEnded"] is True
    assert asales["isFreeEntry"] is False
    assert asales["pushDisabled"] is True
    assert asales["activeSlotText"] == ""
    assert out["activeSalesEnded"]["tabBadge"] == "販売終了"

    # 稼働中 + distributionEnded=true -> 配布終了表示（券は有効）& 呼出番号バッジ
    adist = out["activeDistEnded"]["mode"]
    assert adist["isSchedulePaused"] is False
    assert adist["isDistributionEndedOnly"] is True
    assert adist["pushDisabled"] is False
    assert adist["activeSlotText"] == "上映前物販・くじ 11:00〜13:50"
    assert out["activeDistEnded"]["tabBadge"] == "#140"


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_queue_layout_paused_mode_takes_priority_over_official_flags():
    script = f"""
    const {{ QueueLayout }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const cases = {{
      pausedWithNum: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 100, myNumber: 120,
        schedulePaused: true, scheduleEnded: false
      }}),
      endedForDay: QueueLayout.computeQueuePlan({{
        width: 320, height: 224, calledUpTo: 100, myNumber: 80,
        schedulePaused: true, scheduleEnded: true
      }}),
      pausedOverridesGuidance: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 100, myNumber: 120,
        guidanceEnded: true, schedulePaused: true
      }}),
      pausedOverridesSales: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 100, myNumber: 120,
        salesEnded: true, schedulePaused: true
      }}),
      activeGuidanceFreeEntry: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 100, myNumber: 120,
        guidanceEnded: true, schedulePaused: false
      }}),
    }};
    console.log(JSON.stringify(cases));
    """
    cases = _run_node_json(script)

    p = cases["pausedWithNum"]
    assert p["mode"] == "paused"
    assert p["isPaused"] is True
    assert p["isEndedForDay"] is False
    assert p["isCalled"] is False
    assert p["figures"] == []
    assert p["barriers"] == []

    pe = cases["endedForDay"]
    assert pe["mode"] == "paused"
    assert pe["isPaused"] is True
    assert pe["isEndedForDay"] is True
    assert pe["isCalled"] is False
    assert pe["figures"] == []

    # Schedule pause (shutter scene) takes priority over guidanceEnded and salesEnded
    for key in ("pausedOverridesGuidance", "pausedOverridesSales"):
        c = cases[key]
        assert c["mode"] == "paused"
        assert c["isPaused"] is True
        assert c["isFreeEntry"] is False
        assert c["isCalled"] is False
        assert c["figures"] == []

    # During active window (schedulePaused=false), guidanceEnded renders free-entry scene
    ag = cases["activeGuidanceFreeEntry"]
    assert ag["mode"] == "free-entry"
    assert ag["isPaused"] is False
    assert ag["isFreeEntry"] is True
    assert len(ag["figures"]) >= 4


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_off_day_all_ended_and_stale_before_start_override_official_flags():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const {{ QueueLayout }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const prevGuidanceEnded = {{
      calledUpTo: 420,
      salesEnded: false,
      guidanceEnded: true,
      distributionEnded: true,
      updatedAt: "2026-12-12T08:45:00.000Z", // 2026-12-12 17:45 JST
    }};
    const prevSalesEnded = {{
      calledUpTo: 420,
      salesEnded: true,
      guidanceEnded: false,
      distributionEnded: true,
      updatedAt: "2026-12-12T08:45:00.000Z",
    }};

    // 1. 開催日以外（次回は12/19（土）千葉）で guidanceEnded=true でも休止中
    const offDay15GoodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-15", minutes: 14 * 60
    }});
    const offDay15LotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-15", minutes: 14 * 60
    }});

    // 1b. 次回が 12/13（日）福岡 になるケース（例: 12/12 が非開催の構成）
    const venuesWithoutOsaka = venues.filter((v) => v.date !== "2026-12-12");
    const offDayNextFukuokaSched = helper.evaluateKindScheduleStatus(venuesWithoutOsaka, "goods", {{
      dateStr: "2026-12-12", minutes: 12 * 60
    }});

    // 1c. 初日（12/11 名古屋）より前の日
    const beforeTourSched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-10", minutes: 18 * 60
    }});

    // 2. 全日程終了後（2026-12-28）で guidanceEnded=true / salesEnded=true でも全公演終了
    const allEndedGoodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-28", minutes: 12 * 60
    }});
    const allEndedLotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-28", minutes: 12 * 60
    }});

    // 3. 開催日（福岡 2026-12-13, 会員先行くじ 13:00〜）で前日データ（guidanceEnded=true）が残っている場合
    // UTC 2026-12-12T23:00:00Z = JST 2026-12-13 08:00（UTC日付境界またぎも検証）
    const fukuokaMorningLotterySched = helper.evaluateKindScheduleStatus(
      venues, "lottery", new Date("2026-12-12T23:00:00Z")
    );
    const fukuokaMorningGoodsSched = helper.evaluateKindScheduleStatus(
      venues, "goods", new Date("2026-12-12T23:00:00Z")
    );
    // 会員先行くじ中（13:15 JST）は前日データでも当日データでも会員先行中（公式フラグ非表示・通知予約可）
    const fukuokaMemberEarlyLotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-13", minutes: 13 * 60 + 15
    }});
    const fukuokaEarlyFreshGuidance = {{
      calledUpTo: 180,
      salesEnded: false,
      guidanceEnded: true,
      distributionEnded: true,
      updatedAt: "2026-12-13T04:05:00.000Z", // 2026-12-13 13:05 JST
    }};
    // 上映前物販・くじ開始後（13:45 JST）に前日データのままなら休止中（開始前）
    const fukuokaActiveLotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-13", minutes: 13 * 60 + 45
    }});
    // 当日データ（13:35 JST 更新）が来れば上映前物販・くじ中に公式フラグが有効化される
    const fukuokaFreshGuidance = {{
      calledUpTo: 180,
      salesEnded: false,
      guidanceEnded: true,
      distributionEnded: true,
      updatedAt: "2026-12-13T04:35:00.000Z", // 2026-12-13 13:35 JST
    }};
    // 当日朝（09:00 JST 更新・フラグなし）の開始前 -> 休止中 & 通知登録無効
    const fukuokaFreshBeforeStart = {{
      calledUpTo: 0,
      salesEnded: false,
      guidanceEnded: false,
      distributionEnded: false,
      updatedAt: "2026-12-13T00:00:00.000Z", // 2026-12-13 09:00 JST
    }};
    // 開催日終了後（19:30 JST）に前日データ guidanceEnded=true のまま -> 本日終了
    const fukuokaAfterEndGoodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-13", minutes: 19 * 60 + 30
    }});
    // 当日の合間休止（大阪 14:30 上映中・当日更新済み）-> 通知登録は予約可（pushDisabled=false）
    const osakaMidBreakGoodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 14 * 60 + 30
    }});
    const osakaFreshMidDay = {{
      calledUpTo: 200,
      salesEnded: false,
      guidanceEnded: false,
      distributionEnded: false,
      updatedAt: "2026-12-12T04:50:00.000Z", // 2026-12-12 13:50 JST
    }};

    const out = {{
      offDayGoodsGuidance: helper.resolveKindDisplayMode(prevGuidanceEnded, offDay15GoodsSched),
      offDayLotteryGuidance: helper.resolveKindDisplayMode(prevGuidanceEnded, offDay15LotterySched),
      offDayGoodsSalesEnded: helper.resolveKindDisplayMode(prevSalesEnded, offDay15GoodsSched),
      offDayNextFukuoka: helper.resolveKindDisplayMode(prevGuidanceEnded, offDayNextFukuokaSched),
      beforeTour: helper.resolveKindDisplayMode(prevGuidanceEnded, beforeTourSched),
      allEndedGoods: helper.resolveKindDisplayMode(prevGuidanceEnded, allEndedGoodsSched),
      allEndedLottery: helper.resolveKindDisplayMode(prevSalesEnded, allEndedLotterySched),
      fukuokaStaleMorningLottery: helper.resolveKindDisplayMode(prevGuidanceEnded, fukuokaMorningLotterySched),
      fukuokaStaleMorningGoods: helper.resolveKindDisplayMode(prevGuidanceEnded, fukuokaMorningGoodsSched),
      fukuokaStaleMorningSalesEnded: helper.resolveKindDisplayMode(prevSalesEnded, fukuokaMorningGoodsSched),
      fukuokaStaleMemberEarlyLottery: helper.resolveKindDisplayMode(prevGuidanceEnded, fukuokaMemberEarlyLotterySched),
      fukuokaFreshMemberEarlyGuidance: helper.resolveKindDisplayMode(fukuokaEarlyFreshGuidance, fukuokaMemberEarlyLotterySched),
      fukuokaStaleActiveLottery: helper.resolveKindDisplayMode(prevGuidanceEnded, fukuokaActiveLotterySched),
      fukuokaFreshActiveGuidance: helper.resolveKindDisplayMode(fukuokaFreshGuidance, fukuokaActiveLotterySched),
      fukuokaFreshMorningLottery: helper.resolveKindDisplayMode(fukuokaFreshBeforeStart, fukuokaMorningLotterySched),
      fukuokaStaleAfterEndGoods: helper.resolveKindDisplayMode(prevGuidanceEnded, fukuokaAfterEndGoodsSched),
      osakaFreshMidBreakGoods: helper.resolveKindDisplayMode(osakaFreshMidDay, osakaMidBreakGoodsSched),
      canvasAllEnded: QueueLayout.computeQueuePlan({{
        width: 618, height: 224, calledUpTo: 420, myNumber: 100,
        salesEnded: false, guidanceEnded: false,
        schedulePaused: true, scheduleEnded: true, scheduleAllEnded: true,
      }}),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # 1. 開催日以外で guidanceEnded=true / salesEnded=true でも休止中（公式フラグ無効・通知無効）
    for key in ("offDayGoodsGuidance", "offDayLotteryGuidance", "offDayGoodsSalesEnded"):
        m = out[key]
        assert m["isSchedulePaused"] is True
        assert m["isOffDay"] is True
        assert m["isAllEnded"] is False
        assert m["isFreeEntry"] is False
        assert m["isSalesEnded"] is False
        assert m["isDistributionEndedOnly"] is False
        assert m["hasOfficialFlag"] is False
        assert m["pushDisabled"] is True
        assert m["pausePillLabel"] == "休止中"
        assert m["pauseSummaryText"] == "休止中 — 次回は12/19（土）千葉"

    # 1b. 次回開催表示（福岡・名古屋）
    assert out["offDayNextFukuoka"]["pauseSummaryText"] == "休止中 — 次回は12/13（日）福岡"
    assert out["offDayNextFukuoka"]["isFreeEntry"] is False
    assert out["offDayNextFukuoka"]["pushDisabled"] is True
    assert out["beforeTour"]["pauseSummaryText"] == "休止中 — 次回は12/11（金）名古屋"

    # 2. 全日程終了後
    for key in ("allEndedGoods", "allEndedLottery"):
        m = out[key]
        assert m["isSchedulePaused"] is True
        assert m["isOffDay"] is True
        assert m["isAllEnded"] is True
        assert m["isScheduleEndedForDay"] is True
        assert m["isFreeEntry"] is False
        assert m["isSalesEnded"] is False
        assert m["pushDisabled"] is True
        assert m["pausePillLabel"] == "全公演終了"
        assert m["pauseSummaryText"] == "全公演が終了しました"

    # 3. 開催日でも前日データ（updatedAtが前日以前）は「開始前」を優先
    sm_lot = out["fukuokaStaleMorningLottery"]
    assert sm_lot["isStaleOfficialData"] is True
    assert sm_lot["isBeforeStart"] is True
    assert sm_lot["isSchedulePaused"] is True
    assert sm_lot["isFreeEntry"] is False
    assert sm_lot["pushDisabled"] is True
    assert sm_lot["pausePillLabel"] == "開始前"
    assert sm_lot["pauseSummaryText"] == "開始前 — 次は13:00〜 会員先行くじ"

    sm_goods = out["fukuokaStaleMorningGoods"]
    assert sm_goods["isStaleOfficialData"] is True
    assert sm_goods["isBeforeStart"] is True
    assert sm_goods["isFreeEntry"] is False
    assert sm_goods["pushDisabled"] is True
    assert sm_goods["pausePillLabel"] == "開始前"
    assert sm_goods["pauseSummaryText"] == "開始前 — 次は13:30〜 上映前物販・くじ"

    assert out["fukuokaStaleMorningSalesEnded"]["isSalesEnded"] is False
    assert out["fukuokaStaleMorningSalesEnded"]["isSchedulePaused"] is True
    assert out["fukuokaStaleMorningSalesEnded"]["pushDisabled"] is True

    # 会員先行くじ中（13:15 JST）は前日データ・当日データ問わず公式フラグ抑止・会員先行中表示・通知事前登録可
    for key, expect_stale in (
        ("fukuokaStaleMemberEarlyLottery", True),
        ("fukuokaFreshMemberEarlyGuidance", False),
    ):
        me = out[key]
        assert me["isMemberEarly"] is True
        assert me["isSchedulePaused"] is True
        assert me["isStaleOfficialData"] is expect_stale
        assert me["isFreeEntry"] is False
        assert me["isSalesEnded"] is False
        assert me["pushDisabled"] is False
        assert me["pausePillLabel"] == "会員先行中"
        assert (
            me["pauseSummaryText"]
            == "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は13:30の上映前物販・くじから始まります"
        )

    # 上映前物販・くじ開始後（13:45 JST）でも前日データのままなら更新待ちの「開始前」
    sa_lot = out["fukuokaStaleActiveLottery"]
    assert sa_lot["isStaleOfficialData"] is True
    assert sa_lot["isBeforeStart"] is True
    assert sa_lot["isFreeEntry"] is False
    assert sa_lot["pushDisabled"] is True
    assert sa_lot["pausePillLabel"] == "開始前"
    assert sa_lot["pauseSummaryText"] == "開始前 — 本日の公式データ更新待ち"

    # 当日更新済みなら公式フラグ guidanceEnded=true が反映される
    fa_lot = out["fukuokaFreshActiveGuidance"]
    assert fa_lot["isStaleOfficialData"] is False
    assert fa_lot["isFreeEntry"] is True
    assert fa_lot["isSchedulePaused"] is False
    assert fa_lot["pushDisabled"] is True

    # 当日朝更新済み（フラグなし）の開始前 -> 開始前 & 通知登録無効
    fm_lot = out["fukuokaFreshMorningLottery"]
    assert fm_lot["isStaleOfficialData"] is False
    assert fm_lot["isBeforeStart"] is True
    assert fm_lot["isSchedulePaused"] is True
    assert fm_lot["pausePillLabel"] == "開始前"
    assert fm_lot["pauseSummaryText"] == "開始前 — 次は13:00〜 会員先行くじ"
    assert fm_lot["pushDisabled"] is True

    # 終了後に前日データ guidanceEnded=true のまま -> 本日終了
    ae_goods = out["fukuokaStaleAfterEndGoods"]
    assert ae_goods["isFreeEntry"] is False
    assert ae_goods["isScheduleEndedForDay"] is True
    assert ae_goods["pauseSummaryText"] == "本日の受付は終了しました"
    assert ae_goods["pushDisabled"] is True

    # 当日の上映中休止（開始後・当日更新済み） -> 通知の事前予約は有効
    mb_goods = out["osakaFreshMidBreakGoods"]
    assert mb_goods["isSchedulePaused"] is True
    assert mb_goods["isBeforeStart"] is False
    assert mb_goods["pushDisabled"] is False

    # Canvas all-ended paused mode
    c_all = out["canvasAllEnded"]
    assert c_all["mode"] == "paused"
    assert c_all["isPaused"] is True
    assert c_all["isAllEnded"] is True
    assert c_all["figures"] == []


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_post_screening_lottery_note_and_guidance_ended_visibility():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const postLotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-12", minutes: 16 * 60 + 15
    }});
    const postGoodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
      dateStr: "2026-12-12", minutes: 16 * 60 + 15
    }});
    const preLotterySched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
      dateStr: "2026-12-12", minutes: 11 * 60 + 30
    }});

    const freshTs = "2026-12-12T07:10:00.000Z"; // 2026-12-12 16:10 JST
    const staleTs = "2026-12-11T12:00:00.000Z"; // 2026-12-11 21:00 JST

    const out = {{
      noTicketConstant: helper.POST_SCREENING_NO_TICKET_NOTE,
      noteConstant: helper.POST_SCREENING_LOTTERY_NOTE,
      scheduleNotes: data.notes,
      postLotteryNormal: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: false, distributionEnded: false, updatedAt: freshTs }},
        postLotterySched
      ),
      postLotteryGuidanceEnded: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: freshTs }},
        postLotterySched
      ),
      postLotteryDistEnded: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: false, distributionEnded: true, updatedAt: freshTs }},
        postLotterySched
      ),
      postLotterySalesEnded: helper.resolveKindDisplayMode(
        {{ salesEnded: true, guidanceEnded: false, distributionEnded: true, updatedAt: freshTs }},
        postLotterySched
      ),
      postLotteryStale: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: staleTs }},
        postLotterySched
      ),
      postGoodsGuidanceEnded: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: freshTs }},
        postGoodsSched
      ),
      preLotteryGuidanceEnded: helper.resolveKindDisplayMode(
        {{ salesEnded: false, guidanceEnded: true, distributionEnded: true, updatedAt: freshTs }},
        preLotterySched
      ),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    no_ticket_note = out["noTicketConstant"]
    note = out["noteConstant"]
    assert "上映後は整理券なしの通常整列です" in no_ticket_note
    assert "上映後のインチキくじ" in note
    assert "当日分が残っている場合のみ開催" in note

    # schedule.json notes also contains the same guidance, and schedule.json was not mutated with afterScreeningNoTicket
    assert any(
        "上映後のインチキくじ" in n and "当日分が残っている場合のみ開催" in n
        for n in out["scheduleNotes"]
    )
    assert "afterScreeningNoTicket" not in SCHEDULE_JSON.read_text(encoding="utf-8")

    # Normal, distributionEnded, and guidanceEnded during 上映後物販 all show no-ticket mode & combined lottery note
    for key in ("postLotteryNormal", "postLotteryGuidanceEnded", "postLotteryDistEnded"):
        m = out[key]
        assert m["activeSlotText"] == "大阪1 上映後物販 16:00〜16:30"
        assert no_ticket_note in m["slotNoteText"]
        assert note in m["slotNoteText"]
        assert m["isFreeEntry"] is True
        assert m["isAfterScreeningNoTicket"] is True

    # Goods during 上映後物販 also enables no-ticket mode regardless of official guidanceEnded/distributionEnded flags
    mg = out["postGoodsGuidanceEnded"]
    assert mg["activeSlotText"] == "大阪1 上映後物販 16:00〜16:30"
    assert mg["slotNoteText"] == no_ticket_note
    assert mg["isFreeEntry"] is True
    assert mg["isAfterScreeningNoTicket"] is True

    # salesEnded takes priority over after-screening no-ticket mode; stale data & pre-screening hide the note
    assert out["postLotterySalesEnded"]["isSalesEnded"] is True
    assert out["postLotterySalesEnded"]["isFreeEntry"] is False
    assert out["postLotterySalesEnded"]["isAfterScreeningNoTicket"] is False
    assert out["postLotterySalesEnded"]["slotNoteText"] == ""
    assert out["postLotteryStale"]["slotNoteText"] == ""
    assert out["preLotteryGuidanceEnded"]["isAfterScreeningNoTicket"] is False
    assert out["preLotteryGuidanceEnded"]["slotNoteText"] == ""

    # DOM placement check: #schedule-slot-note is inside #status-card, right near #schedule-slot-bar,
    # and outside #kpi-grid so it remains visible when guidanceEnded hides queue metrics
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    idx_card = html.index('id="status-card"')
    idx_bar = html.index('id="schedule-slot-bar"')
    idx_note = html.index('id="schedule-slot-note"')
    idx_kpi = html.index('id="kpi-grid"')
    assert idx_card < idx_bar < idx_note < idx_kpi


def _extract_css_block(css_text: str, selector: str) -> str:
    """Return concatenated declaration bodies for top-level rules matching exact selector."""
    import re

    # Remove comments and @media blocks so we inspect base declarations cleanly
    no_comments = re.sub(r"/\*[\s\S]*?\*/", "", css_text)
    stripped = re.sub(r"@media[^{]+\{(?:[^{}]|\{[^{}]*\})*\}", "", no_comments)
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(stripped)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def test_mobile_css_prevents_mid_word_wrapping_on_tabs_badges_and_short_labels():
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    # 1. Segmented control tabs, labels, and badges must prevent mid-word breaks
    for selector in (".segment-btn", ".segment-label", ".segment-pill"):
        block = _extract_css_block(css, selector)
        assert "white-space: nowrap;" in block
        assert "word-break: keep-all;" in block
        assert "line-break: strict;" in block
        assert "overflow-wrap: normal;" in block

    # Fluid sizing & spacing with clamp() so tabs fit cleanly on mobile (incl. 券なしOK / 本日終了 / 休止中)
    seg_ctrl = _extract_css_block(css, ".segmented-control")
    assert "clamp(" in seg_ctrl

    seg_btn = _extract_css_block(css, ".segment-btn")
    assert "min-width: 0;" in seg_btn
    assert "clamp(" in seg_btn

    seg_pill = _extract_css_block(css, ".segment-pill")
    assert "flex-shrink: 0;" in seg_pill
    assert "clamp(" in seg_pill

    # Narrow-screen (<360px, e.g. 320px width) fallback layout prevents overflow without mid-word breaks
    assert "@media (max-width: 359px)" in css

    # 2. Other short UI labels, pills, buttons, and badges also apply nowrap + keep-all
    short_label_selectors = (
        ".unofficial-badge",
        ".official-link-btn",
        ".input-label",
        ".text-btn",
        ".meta-pill",
        ".status-pill",
        ".updated-time",
        ".kpi-label",
        ".kpi-value",
        ".kpi-unit",
        ".eta-label",
        ".speed-badge",
        ".secondary-btn",
        ".muted-meta",
        ".schedule-today-title",
        ".schedule-table th",
        ".schedule-time-cell",
        ".schedule-badge",
        ".schedule-summary-date",
        ".gauge-labels > span:first-child,\n.gauge-labels > span:last-child",
    )
    for selector in short_label_selectors:
        block = _extract_css_block(css, selector)
        assert "white-space: nowrap;" in block, f"Missing white-space: nowrap on {selector}"
        assert "word-break: keep-all;" in block, f"Missing word-break: keep-all on {selector}"

    # Card headers wrap cleanly when right-side pill/button is wide on 320px screens
    card_head = _extract_css_block(css, ".card-head")
    assert "flex-wrap: wrap;" in card_head

    # Headings use modern Japanese typography balance + auto-phrase (and are not forced to keep-all)
    for selector in (".title-block h1", ".card-title"):
        block = _extract_css_block(css, selector)
        assert "text-wrap: balance;" in block
        assert "word-break: auto-phrase;" in block
        assert "word-break: keep-all;" not in block
        assert "line-break: strict;" in block

    primary_btn = _extract_css_block(css, ".primary-btn")
    assert "word-break: keep-all;" in primary_btn
    assert "line-break: strict;" in primary_btn

    # Table cells & short notes apply keep-all without forcing nowrap
    for short_wrap_selector in (
        ".schedule-table th,\n.schedule-table td",
        ".schedule-label-cell",
        ".schedule-slot-note",
        ".canvas-caption",
        ".schedule-notes",
        ".schedule-source",
    ):
        block = _extract_css_block(css, short_wrap_selector)
        assert "word-break: keep-all;" in block, f"Missing word-break: keep-all on {short_wrap_selector}"
        assert "white-space: nowrap;" not in block

    # 3. Long body text / notices / disclaimers must remain naturally wrappable (no nowrap, no keep-all)
    for body_selector in (
        ".alert-banner",
        ".push-desc",
        ".push-feedback",
        ".micro-disclaimer",
        ".status-notice",
        ".schedule-empty-today",
        ".app-footer",
    ):
        block = _extract_css_block(css, body_selector)
        assert "white-space: nowrap;" not in block
        assert "word-break: keep-all;" not in block


def test_japanese_typography_css_applied_globally():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    # lang="ja" is required on <html> for word-break: auto-phrase
    assert '<html lang="ja">' in html

    # :root applies global Japanese typography defaults
    root_block = _extract_css_block(css, ":root")
    assert "text-autospace: normal;" in root_block
    assert "text-spacing-trim: trim-start;" in root_block
    assert "line-break: strict;" in root_block
    assert "overflow-wrap: anywhere;" in root_block

    # pre / time / form inputs disable text-autospace; pre disables punctuation trimming
    no_auto_block = _extract_css_block(
        css, "pre,\ntime,\ninput,\ntextarea,\n[contenteditable]"
    )
    assert "text-autospace: no-autospace;" in no_auto_block

    pre_block = _extract_css_block(css, "pre")
    assert "text-spacing-trim: space-all;" in pre_block

    # Headings (h1-h6 and heading-equivalent elements) use balance + auto-phrase
    heading_block = _extract_css_block(
        css, "h1,\nh2,\nh3,\nh4,\nh5,\nh6,\n.ios-guide-title"
    )
    assert "text-wrap: balance;" in heading_block
    assert "word-break: auto-phrase;" in heading_block


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_queue_canvas_all_drawn_texts_fit_within_frames_including_320px():
    script = f"""
    const {{ QueueLayout, QueueCanvasRenderer }} = require({json.dumps(str(QUEUE_CANVAS_JS))});

    function createRecordingCtx(cjkFactor = 1.05, asciiFactor = 0.62) {{
      const stateStack = [];
      let state = {{ font: "10px sans-serif", textAlign: "left", textBaseline: "alphabetic" }};
      let currentPathBounds = null;
      const drawnBoxes = [];
      const drawnTexts = [];
      let measureCount = 0;

      function parseFontSize(fontStr) {{
        const m = String(fontStr || "").match(/(\\d+(?:\\.\\d+)?)px/);
        return m ? parseFloat(m[1]) : 10;
      }}

      function measureWidth(str, fontStr) {{
        const size = parseFontSize(fontStr);
        let w = 0;
        for (const ch of String(str || "")) {{
          const code = ch.charCodeAt(0);
          w += code > 0x7f ? size * cjkFactor : size * asciiFactor;
        }}
        return w;
      }}

      function addPoint(x, y) {{
        if (!Number.isFinite(x) || !Number.isFinite(y)) return;
        if (!currentPathBounds) {{
          currentPathBounds = {{ minX: x, maxX: x, minY: y, maxY: y }};
        }} else {{
          currentPathBounds.minX = Math.min(currentPathBounds.minX, x);
          currentPathBounds.maxX = Math.max(currentPathBounds.maxX, x);
          currentPathBounds.minY = Math.min(currentPathBounds.minY, y);
          currentPathBounds.maxY = Math.max(currentPathBounds.maxY, y);
        }}
      }}

      const ctx = {{
        get font() {{ return state.font; }},
        set font(v) {{ state.font = v; }},
        get textAlign() {{ return state.textAlign; }},
        set textAlign(v) {{ state.textAlign = v; }},
        get textBaseline() {{ return state.textBaseline; }},
        set textBaseline(v) {{ state.textBaseline = v; }},
        fillStyle: "#000",
        strokeStyle: "#000",
        lineWidth: 1,
        lineCap: "butt",
        globalAlpha: 1,
        save() {{ stateStack.push({{ ...state }}); }},
        restore() {{ if (stateStack.length) state = stateStack.pop(); }},
        scale() {{}},
        translate() {{}},
        rotate() {{}},
        createLinearGradient() {{ return {{ addColorStop() {{}} }}; }},
        setLineDash() {{}},
        fillRect(x, y, w, h) {{
          drawnBoxes.push({{ left: x, right: x + w, top: y, bottom: y + h }});
        }},
        strokeRect() {{}},
        beginPath() {{ currentPathBounds = null; }},
        closePath() {{}},
        moveTo(x, y) {{ addPoint(x, y); }},
        lineTo(x, y) {{ addPoint(x, y); }},
        arcTo(x1, y1, x2, y2) {{ addPoint(x1, y1); addPoint(x2, y2); }},
        arc() {{}},
        ellipse() {{}},
        fill() {{
          if (currentPathBounds) {{
            drawnBoxes.push({{
              left: currentPathBounds.minX,
              right: currentPathBounds.maxX,
              top: currentPathBounds.minY,
              bottom: currentPathBounds.maxY,
            }});
          }}
        }},
        stroke() {{}},
        measureText(str) {{
          measureCount += 1;
          return {{ width: measureWidth(str, state.font) }};
        }},
        fillText(text, x, y) {{
          const width = measureWidth(text, state.font);
          const fontSize = parseFontSize(state.font);
          let left = x;
          let right = x + width;
          if (state.textAlign === "center") {{
            left = x - width / 2;
            right = x + width / 2;
          }} else if (state.textAlign === "right") {{
            left = x - width;
            right = x;
          }}
          // Find the most recently drawn enclosing box covering vertical position y
          let enclosingBox = null;
          for (let i = drawnBoxes.length - 1; i >= 0; i--) {{
            const b = drawnBoxes[i];
            if (b.top <= y + 1 && b.bottom >= y - 1 && (b.right - b.left) >= 12 && (b.right - b.left) < 1000) {{
              enclosingBox = b;
              break;
            }}
          }}
          drawnTexts.push({{
            text,
            x,
            y,
            left,
            right,
            width,
            fontSize,
            enclosingBox,
            measuredBeforeDraw: measureCount > 0,
          }});
        }},
      }};
      return {{ ctx, drawnTexts }};
    }}

    const scenarios = [
      {{ name: "waiting_normal", kind: "lottery", calledUpTo: 100, myNumber: 126 }},
      {{ name: "waiting_compressed", kind: "lottery", calledUpTo: 100, myNumber: 260 }},
      {{ name: "waiting_big_num", kind: "goods", calledUpTo: 99950, myNumber: 99999 }},
      {{ name: "called", kind: "goods", calledUpTo: 12350, myNumber: 12345 }},
      {{ name: "free_entry_lottery", kind: "lottery", calledUpTo: 140, myNumber: 200, guidanceEnded: true }},
      {{ name: "free_entry_goods", kind: "goods", calledUpTo: 140, myNumber: 200, guidanceEnded: true }},
      {{ name: "sales_ended", kind: "goods", calledUpTo: 140, myNumber: 200, salesEnded: true }},
      {{
        name: "paused_before_start",
        kind: "goods",
        calledUpTo: 0,
        myNumber: 200,
        schedulePaused: true,
        scheduleBeforeStart: true,
        pauseNotice: "開始前 — 次は13:30〜 上映前物販・くじ",
      }},
      {{
        name: "paused_before_start_long_notice",
        kind: "lottery",
        calledUpTo: 140,
        myNumber: 200,
        schedulePaused: true,
        scheduleBeforeStart: true,
        pauseNotice: "開始前 — 次は10:30〜 会員先行くじ（全公演共通）",
      }},
      {{
        name: "paused_member_early",
        kind: "lottery",
        calledUpTo: 0,
        myNumber: 200,
        schedulePaused: true,
        scheduleMemberEarly: true,
        pauseNotice: "会員先行中 — 整理券は13:30〜 上映前物販・くじ",
      }},
      {{
        name: "paused_mid_day_break",
        kind: "goods",
        calledUpTo: 140,
        myNumber: 200,
        schedulePaused: true,
        pauseNotice: "休止中 — 次は16:00〜 大阪1 上映後物販",
      }},
      {{
        name: "paused_ended_day",
        kind: "goods",
        calledUpTo: 140,
        myNumber: 200,
        schedulePaused: true,
        scheduleEnded: true,
      }},
      {{
        name: "paused_all_ended",
        kind: "lottery",
        calledUpTo: 140,
        myNumber: 200,
        schedulePaused: true,
        scheduleEnded: true,
        scheduleAllEnded: true,
      }},
    ];

    const widths = [280, 300, 320, 618, 951];
    const results = [];

    for (const width of widths) {{
      for (const sc of scenarios) {{
        const {{ ctx, drawnTexts }} = createRecordingCtx(1.08, 0.64);
        const renderer = Object.create(QueueCanvasRenderer.prototype);
        renderer.width = width;
        renderer.height = 224;
        renderer.elapsed = 0;
        renderer.reducedMotion = true;
        renderer.enteringPeople = [];
        renderer.exitingPeople = [];
        renderer.confetti = [];
        renderer.state = {{
          kind: sc.kind,
          calledUpTo: sc.calledUpTo || 0,
          myNumber: sc.myNumber ?? null,
          salesEnded: Boolean(sc.salesEnded),
          guidanceEnded: Boolean(sc.guidanceEnded),
          schedulePaused: Boolean(sc.schedulePaused),
          scheduleEnded: Boolean(sc.scheduleEnded),
          scheduleAllEnded: Boolean(sc.scheduleAllEnded),
          scheduleBeforeStart: Boolean(sc.scheduleBeforeStart),
          scheduleMemberEarly: Boolean(sc.scheduleMemberEarly),
          pauseNotice: sc.pauseNotice || "",
        }};

        renderer._renderSceneToContext(ctx, width, 224, 1, 0, false);
        results.push({{ width, name: sc.name, texts: drawnTexts }});
      }}
    }}

    // Also test direct fitTextToWidth shrink + ellipsis fallback
    const {{ ctx: fitCtx }} = createRecordingCtx(1.0, 0.6);
    const fitShrunk = QueueLayout.fitTextToWidth(fitCtx, "OPEN 券なしOK", {{
      maxWidth: 66, baseSize: 10, minSize: 6
    }});
    const fitExtreme = QueueLayout.fitTextToWidth(fitCtx, "あ".repeat(120), {{
      maxWidth: 120, baseSize: 10.5, minSize: 6.5
    }});

    console.log(JSON.stringify({{ results, fitShrunk, fitExtreme }}));
    """
    data = _run_node_json(script)

    assert data["fitShrunk"]["width"] <= 66.0 + 1e-6
    assert data["fitShrunk"]["text"] == "OPEN 券なしOK"
    assert data["fitShrunk"]["fontSize"] < 10.0

    assert data["fitExtreme"]["width"] <= 120.0 + 1e-6
    assert data["fitExtreme"]["text"].endswith("…")

    total_texts_checked = 0
    for entry in data["results"]:
        w = entry["width"]
        name = entry["name"]
        assert len(entry["texts"]) >= 2, f"Expected texts drawn for {name} at width={w}"
        for t in entry["texts"]:
            total_texts_checked += 1
            assert t["measuredBeforeDraw"] is True, f"Text {t['text']!r} not measured before draw"
            assert t["left"] >= 0 - 1e-6, f"Left overflow for {t['text']!r} ({name} @ {w}px): {t}"
            assert t["right"] <= w + 1e-6, f"Right overflow for {t['text']!r} ({name} @ {w}px): {t}"
            box = t["enclosingBox"]
            assert box is not None, f"No enclosing box found for {t['text']!r} ({name} @ {w}px)"
            assert t["left"] >= box["left"] - 1e-6, (
                f"Text {t['text']!r} overflows left of box in {name} @ {w}px: text={t}, box={box}"
            )
            assert t["right"] <= box["right"] + 1e-6, (
                f"Text {t['text']!r} overflows right of box in {name} @ {w}px: text={t}, box={box}"
            )

    assert total_texts_checked >= 150


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_share_card_text_layout_fits_all_boxes_without_overflow_or_overlap():
    script = f"""
    const layout = require({json.dumps(str(SHARE_LAYOUT_JS))});

    function makeMockCtx(cjkFactor, asciiFactor) {{
      let currentFont = "16px sans-serif";
      return {{
        get font() {{ return currentFont; }},
        set font(v) {{ currentFont = v; }},
        measureText(str) {{
          const m = String(currentFont).match(/(\\d+(?:\\.\\d+)?)px/);
          const size = m ? parseFloat(m[1]) : 16;
          let w = 0;
          for (const ch of String(str || "")) {{
            w += ch.charCodeAt(0) > 0x7f ? size * cjkFactor : size * asciiFactor;
          }}
          return {{ width: w }};
        }},
      }};
    }}

    const cases = [
      {{
        name: "normal_waiting",
        cjk: 1.05,
        ascii: 0.62,
        params: {{
          kindLabel: "インチキくじ",
          metaLabel: "第9回 / 12:34:56",
          headline: "あと 123 番！",
          statsText: "あなたの番号: #12345　｜　現在呼出: 12222番まで　｜　あと約 120〜180 分",
        }},
      }},
      {{
        name: "long_reason_and_called",
        cjk: 1.12,
        ascii: 0.66,
        params: {{
          kindLabel: "グッズストア",
          metaLabel: "第123回 / 23:59:59",
          headline: "呼び出し中！（#99999）",
          statsText: "あなたの番号: #99999　｜　現在呼出: 99999番まで　｜　呼び出しが停滞しているため推定できません",
        }},
      }},
      {{
        name: "paused_before_start_long_summary_wide_font",
        cjk: 1.25,
        ascii: 0.72,
        params: {{
          kindLabel: "グッズストア",
          metaLabel: "第10回 / 09:30:00",
          headline: "開始前",
          statsText: "開始前 — 次は10:30〜 会員先行くじ（全公演共通）",
        }},
      }},
      {{
        name: "member_early_lottery_wide_font",
        cjk: 1.25,
        ascii: 0.72,
        params: {{
          kindLabel: "インチキくじ",
          metaLabel: "第10回 / 13:15:00",
          headline: "会員先行くじ実施中",
          statsText: "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は13:30の上映前物販・くじから始まります",
        }},
      }},
      {{
        name: "free_entry_wide_font",
        cjk: 1.2,
        ascii: 0.7,
        params: {{
          kindLabel: "インチキくじ",
          metaLabel: "第9回 / 16:15:00",
          headline: "整理券なしで利用できます",
          statsText: "整理券の配布・案内は終了しました　｜　そのまま利用できます",
        }},
      }},
    ];

    const out = cases.map((c) => {{
      const ctx = makeMockCtx(c.cjk, c.ascii);
      return {{
        name: c.name,
        layout: layout.computeShareCardTextLayout(ctx, c.params),
      }};
    }});
    console.log(JSON.stringify(out));
    """
    results = _run_node_json(script)

    for item in results:
        name = item["name"]
        ly = item["layout"]
        cw = ly["cardWidth"]
        mx = ly["marginX"]
        content_w = ly["contentWidth"]

        up = ly["unofficialPill"]
        kp = ly["kindPill"]
        mt = ly["metaText"]
        hl = ly["headline"]
        sb = ly["statsBox"]
        st = ly["statsText"]
        fd = ly["footerDisclaimer"]
        fu = ly["footerUrl"]

        # Unofficial & kind pills fit their own text cleanly without colliding
        assert up["width"] == up["boxWidth"], name
        assert up["textWidth"] <= up["width"] - up["padX"] * 2 + 1e-6, name
        assert kp["x"] >= up["x"] + up["width"] + 10, name
        assert kp["width"] == kp["boxWidth"], name
        assert kp["textWidth"] <= kp["width"] - kp["padX"] * 2 + 1e-6, name

        # Meta text never overlaps kind pill and stays inside right margin
        assert mt["x"] <= cw - mx + 1e-6, name
        assert mt["x"] - mt["width"] >= kp["x"] + kp["width"] + 12, name

        # Headline stays within card horizontal content area
        assert hl["x"] >= mx - 1e-6, name
        assert hl["width"] <= content_w + 1e-6, name

        # Sub-stats text fits strictly inside sub-stats box with horizontal padding
        assert st["width"] <= sb["width"] - sb["padX"] * 2 + 1e-6, name
        assert st["x"] >= sb["x"] + sb["padX"] - 1e-6, name
        assert st["x"] + st["width"] <= sb["x"] + sb["width"] - sb["padX"] + 1e-6, name

        # Footer disclaimer (left) and URL (right) stay within margins and never collide
        assert fd["x"] >= mx - 1e-6, name
        assert fu["x"] <= cw - mx + 1e-6, name
        assert fd["x"] + fd["width"] + 16 <= fu["x"] - fu["width"] + 1e-6, name


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_should_suppress_stale_banner_before_start_and_off_day_only():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const checkAt = (dateStr, hh, mm) =>
      helper.shouldSuppressStaleBanner(venues, {{ dateStr, minutes: hh * 60 + mm }});

    const out = {{
      // Off-days & all-ended -> suppress
      beforeTour: checkAt("2026-12-10", 18, 0),
      offDay: checkAt("2026-12-15", 12, 0),
      allEnded: checkAt("2026-12-28", 12, 0),

      // Event day strictly before 上映前物販・くじ (incl. 会員先行くじ window) -> suppress
      // Fukuoka 2026-12-13: 会員先行くじ 13:00-13:30, 上映前物販・くじ 13:30-14:50
      fukuokaBeforeStartMorning: checkAt("2026-12-13", 9, 0),
      fukuokaBeforeStart1259: checkAt("2026-12-13", 12, 59),
      // UTC day-boundary crossing: 2026-12-12T23:00:00Z == 2026-12-13 08:00 JST
      fukuokaBeforeStartUtcDate: helper.shouldSuppressStaleBanner(
        venues, new Date("2026-12-12T23:00:00Z")
      ),
      fukuokaMemberEarlyStart1300: checkAt("2026-12-13", 13, 0),
      fukuokaDuringEarlyLottery1315: checkAt("2026-12-13", 13, 15),
      fukuokaBeforePreScreen1329: checkAt("2026-12-13", 13, 29),
      // Osaka 2026-12-12: 会員先行くじ 10:30-11:00, 上映前物販・くじ 11:00-13:50
      osakaBeforeStart1029: checkAt("2026-12-12", 10, 29),
      osakaMemberEarlyStart1030: checkAt("2026-12-12", 10, 30),
      osakaDuringEarlyLottery1045: checkAt("2026-12-12", 10, 45),
      osakaBeforePreScreen1059: checkAt("2026-12-12", 10, 59),

      // Event day at/after 上映前物販・くじ start -> do NOT suppress
      fukuokaPreScreenStart1330: checkAt("2026-12-13", 13, 30),
      fukuokaDuringPreScreen1400: checkAt("2026-12-13", 14, 0),
      fukuokaMidDayPause1600: checkAt("2026-12-13", 16, 0),
      fukuokaPostScreen1815: checkAt("2026-12-13", 18, 15),
      fukuokaAfterEnd1900: checkAt("2026-12-13", 19, 0),
      osakaPreScreenStart1100: checkAt("2026-12-12", 11, 0),

      // Missing / empty schedule -> do NOT suppress (safe fallback)
      emptyVenues: helper.shouldSuppressStaleBanner([], {{ dateStr: "2026-12-13", minutes: 12 * 60 }}),
      nullVenues: helper.shouldSuppressStaleBanner(null, {{ dateStr: "2026-12-13", minutes: 12 * 60 }}),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # Off-days, before start, and during 会員先行くじ -> suppressed
    assert out["beforeTour"] is True
    assert out["offDay"] is True
    assert out["allEnded"] is True
    assert out["fukuokaBeforeStartMorning"] is True
    assert out["fukuokaBeforeStart1259"] is True
    assert out["fukuokaBeforeStartUtcDate"] is True
    assert out["fukuokaMemberEarlyStart1300"] is True
    assert out["fukuokaDuringEarlyLottery1315"] is True
    assert out["fukuokaBeforePreScreen1329"] is True
    assert out["osakaBeforeStart1029"] is True
    assert out["osakaMemberEarlyStart1030"] is True
    assert out["osakaDuringEarlyLottery1045"] is True
    assert out["osakaBeforePreScreen1059"] is True

    # At 上映前物販・くじ start, during operating windows, mid-day break after start, and after day's end -> NOT suppressed
    assert out["fukuokaPreScreenStart1330"] is False
    assert out["fukuokaDuringPreScreen1400"] is False
    assert out["fukuokaMidDayPause1600"] is False
    assert out["fukuokaPostScreen1815"] is False
    assert out["fukuokaAfterEnd1900"] is False
    assert out["osakaPreScreenStart1100"] is False

    # Missing schedule -> NOT suppressed
    assert out["emptyVenues"] is False
    assert out["nullVenues"] is False

    # Verify app.js wires shouldSuppressStaleBanner for API stale while preserving fetchError banner
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "shouldSuppressStaleBanner(state.scheduleData.venues, nowTokyo)" in app_js
    assert "const showStale = state.fetchError || showApiStale;" in app_js


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_member_early_lottery_all_venues_and_ui_wiring():
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const {{ QueueLayout }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    const results = venues.map((v) => {{
      const earlyItem = v.items.find(([, label]) => label.includes("会員先行くじ"));
      const preScreenItem = v.items.find(([, label]) => label.includes("上映前物販・くじ"));
      const parsedEarly = helper.parseScheduleTime(earlyItem[0]);
      const parsedPre = helper.parseScheduleTime(preScreenItem[0]);
      const midEarlyMin = parsedEarly.startMin + 10;

      const lotSched = helper.evaluateKindScheduleStatus(venues, "lottery", {{
        dateStr: v.date, minutes: midEarlyMin
      }});
      const goodsSched = helper.evaluateKindScheduleStatus(venues, "goods", {{
        dateStr: v.date, minutes: midEarlyMin
      }});
      const kdGuidance = {{
        calledUpTo: 200,
        salesEnded: false,
        guidanceEnded: true,
        distributionEnded: true,
        updatedAt: `${{v.date}}T00:00:00.000Z`,
      }};
      const lotMode = helper.resolveKindDisplayMode(kdGuidance, lotSched);
      const goodsMode = helper.resolveKindDisplayMode(kdGuidance, goodsSched);
      const canvasPlan = QueueLayout.computeQueuePlan({{
        width: 320,
        height: 224,
        calledUpTo: 200,
        myNumber: 150,
        salesEnded: lotMode.isSalesEnded,
        guidanceEnded: lotMode.isFreeEntry,
        schedulePaused: lotMode.isSchedulePaused,
        scheduleEnded: lotMode.isScheduleEndedForDay,
        scheduleAllEnded: lotMode.isAllEnded,
      }});
      return {{
        city: v.city,
        date: v.date,
        expectedStartTime: helper.formatMinutesHHMM(parsedPre.startMin),
        lotStatus: lotSched.status,
        lotMode,
        lotBadge: helper.getTabBadgeText(lotMode, kdGuidance),
        goodsMode,
        goodsBadge: helper.getTabBadgeText(goodsMode, kdGuidance),
        suppressBanner: helper.shouldSuppressStaleBanner(venues, {{
          dateStr: v.date, minutes: midEarlyMin
        }}),
        suppressBannerAtPreScreen: helper.shouldSuppressStaleBanner(venues, {{
          dateStr: v.date, minutes: parsedPre.startMin
        }}),
        canvasMode: canvasPlan.mode,
        canvasPaused: canvasPlan.isPaused,
        canvasFreeEntry: canvasPlan.isFreeEntry,
        canvasFiguresCount: canvasPlan.figures.length,
      }};
    }});
    console.log(JSON.stringify(results));
    """
    results = _run_node_json(script)
    assert len(results) == 7

    for r in results:
        start = r["expectedStartTime"]
        assert r["lotStatus"] == "member_early", r
        assert r["lotBadge"] == "会員先行中", r
        assert r["lotMode"]["isMemberEarly"] is True, r
        assert r["lotMode"]["isSchedulePaused"] is True, r
        assert r["lotMode"]["pushDisabled"] is False, r
        assert r["lotMode"]["isFreeEntry"] is False, r
        assert r["lotMode"]["isSalesEnded"] is False, r
        assert r["lotMode"]["hasOfficialFlag"] is False, r
        assert r["lotMode"]["pausePillLabel"] == "会員先行中", r
        assert (
            r["lotMode"]["pauseSummaryText"]
            == f"メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は{start}の上映前物販・くじから始まります"
        ), r

        assert r["goodsBadge"] == "開始前", r
        assert r["goodsMode"]["isMemberEarly"] is False, r
        assert r["goodsMode"]["isBeforeStart"] is True, r
        assert r["goodsMode"]["isSchedulePaused"] is True, r
        assert r["goodsMode"]["pausePillLabel"] == "開始前", r
        assert r["goodsMode"]["pauseSummaryText"] == f"開始前 — 次は{start}〜 上映前物販・くじ", r

        assert r["suppressBanner"] is True, r
        assert r["suppressBannerAtPreScreen"] is False, r

        assert r["canvasMode"] == "paused", r
        assert r["canvasPaused"] is True, r
        assert r["canvasFreeEntry"] is False, r
        assert r["canvasFiguresCount"] == 0, r


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_pause_family_label_distinction_across_canvas_and_all_states():
    """Verify unified wording across all 6 pause-family states (before-start, member-early,
    mid-day pause, ended-for-day, off-day, all-ended) including QueueCanvas top-left pill,
    shutter plaque, and standing sign."""
    script = f"""
    const fs = require("fs");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const {{ QueueLayout, QueueCanvasRenderer }} = require({json.dumps(str(QUEUE_CANVAS_JS))});
    const data = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const venues = data.venues;

    function renderCanvasTexts(mode, kind) {{
      const drawn = [];
      let currentFont = "10px sans-serif";
      const ctx = {{
        get font() {{ return currentFont; }},
        set font(v) {{ currentFont = v; }},
        textAlign: "left",
        textBaseline: "alphabetic",
        fillStyle: "#000",
        strokeStyle: "#000",
        lineWidth: 1,
        lineCap: "butt",
        globalAlpha: 1,
        save() {{}},
        restore() {{}},
        scale() {{}},
        translate() {{}},
        rotate() {{}},
        createLinearGradient() {{ return {{ addColorStop() {{}} }}; }},
        setLineDash() {{}},
        fillRect() {{}},
        strokeRect() {{}},
        beginPath() {{}},
        closePath() {{}},
        moveTo() {{}},
        lineTo() {{}},
        arcTo() {{}},
        arc() {{}},
        ellipse() {{}},
        fill() {{}},
        stroke() {{}},
        measureText(str) {{
          const m = String(currentFont).match(/(\\d+(?:\\.\\d+)?)px/);
          const size = m ? parseFloat(m[1]) : 10;
          let w = 0;
          for (const ch of String(str || "")) {{
            w += ch.charCodeAt(0) > 0x7f ? size : size * 0.6;
          }}
          return {{ width: w }};
        }},
        fillText(text) {{ drawn.push(text); }},
      }};

      const canvasPauseNotice = mode.isMemberEarly
        ? mode.nextSlot
          ? `会員先行中 — 整理券は${{mode.nextSlot.startTime}}〜 ${{mode.nextSlot.label}}`
          : "会員先行中"
        : mode.pauseSummaryText;

      const renderer = Object.create(QueueCanvasRenderer.prototype);
      renderer.width = 618;
      renderer.height = 224;
      renderer.elapsed = 0;
      renderer.reducedMotion = true;
      renderer.enteringPeople = [];
      renderer.exitingPeople = [];
      renderer.confetti = [];
      renderer.state = {{
        kind,
        calledUpTo: 100,
        myNumber: 150,
        salesEnded: mode.isSalesEnded,
        guidanceEnded: mode.isFreeEntry,
        schedulePaused: mode.isSchedulePaused,
        scheduleEnded: mode.isScheduleEndedForDay,
        scheduleAllEnded: mode.isAllEnded,
        scheduleBeforeStart: mode.isBeforeStart,
        scheduleMemberEarly: mode.isMemberEarly,
        pauseNotice: canvasPauseNotice,
      }};
      renderer._renderSceneToContext(ctx, 618, 224, 1, 0, false);

      const plan = QueueLayout.computeQueuePlan({{
        width: 618,
        height: 224,
        calledUpTo: 100,
        myNumber: 150,
        salesEnded: mode.isSalesEnded,
        guidanceEnded: mode.isFreeEntry,
        schedulePaused: mode.isSchedulePaused,
        scheduleEnded: mode.isScheduleEndedForDay,
        scheduleAllEnded: mode.isAllEnded,
        scheduleBeforeStart: mode.isBeforeStart,
        scheduleMemberEarly: mode.isMemberEarly,
      }});
      return {{ drawn, plan }};
    }}

    const freshFukuoka = {{
      calledUpTo: 0, salesEnded: false, guidanceEnded: false, distributionEnded: false,
      updatedAt: "2026-12-13T00:00:00.000Z", // 09:00 JST
    }};
    const stalePrevDay = {{
      calledUpTo: 420, salesEnded: false, guidanceEnded: true, distributionEnded: true,
      updatedAt: "2026-12-12T08:45:00.000Z", // 2026-12-12 17:45 JST
    }};

    function evalCase(kind, dateStr, hh, mm, kd) {{
      const sched = helper.evaluateKindScheduleStatus(venues, kind, {{ dateStr, minutes: hh * 60 + mm }});
      const mode = helper.resolveKindDisplayMode(kd, sched);
      const tabBadge = helper.getTabBadgeText(mode, kd);
      const canvas = renderCanvasTexts(mode, kind);
      return {{ mode, tabBadge, canvasTexts: canvas.drawn, canvasPlan: canvas.plan }};
    }}

    const out = {{
      // 1. 当日最初の稼働時間帯より前（会員先行くじ前）: くじ・物販とも「開始前」
      morningLotteryFresh: evalCase("lottery", "2026-12-13", 10, 0, freshFukuoka),
      morningGoodsStale: evalCase("goods", "2026-12-13", 10, 0, stalePrevDay),
      // 2. 会員先行くじ中（福岡 13:15）: くじは「会員先行中」、物販は「開始前」
      memberEarlyLottery: evalCase("lottery", "2026-12-13", 13, 15, stalePrevDay),
      memberEarlyGoodsFresh: evalCase("goods", "2026-12-13", 13, 15, freshFukuoka),
      memberEarlyGoodsStale: evalCase("goods", "2026-12-13", 13, 15, stalePrevDay),
      // 3. 上映中の合間休止（福岡 16:00）: 「休止中」
      midBreakGoods: evalCase("goods", "2026-12-13", 16, 0, freshFukuoka),
      midBreakLottery: evalCase("lottery", "2026-12-13", 16, 0, freshFukuoka),
      // 4. 当日の全予定終了後（福岡 19:00）: 「本日終了」
      endedDayGoods: evalCase("goods", "2026-12-13", 19, 0, freshFukuoka),
      // 5. 開催日以外（2026-12-15）: 「休止中」
      offDayGoods: evalCase("goods", "2026-12-15", 12, 0, stalePrevDay),
      // 6. 全公演終了後（2026-12-28）: 現行のまま
      allEndedLottery: evalCase("lottery", "2026-12-28", 12, 0, stalePrevDay),
    }};
    console.log(JSON.stringify(out));
    """
    out = _run_node_json(script)

    # 1. 当日最初の稼働時間帯より前（くじ・物販）
    ml = out["morningLotteryFresh"]
    assert ml["tabBadge"] == "開始前"
    assert ml["mode"]["pausePillLabel"] == "開始前"
    assert ml["mode"]["pauseSummaryText"] == "開始前 — 次は13:00〜 会員先行くじ"
    assert ml["canvasPlan"]["isBeforeStart"] is True
    assert ml["canvasTexts"].count("開始前") == 2  # shutter plaque + standing sign
    assert "開始前 — 次は13:00〜 会員先行くじ" in ml["canvasTexts"]
    assert "休止中" not in ml["canvasTexts"]

    mg = out["morningGoodsStale"]
    assert mg["tabBadge"] == "開始前"
    assert mg["mode"]["pausePillLabel"] == "開始前"
    assert mg["mode"]["pauseSummaryText"] == "開始前 — 次は13:30〜 上映前物販・くじ"
    assert mg["canvasTexts"].count("開始前") == 2
    assert "開始前 — 次は13:30〜 上映前物販・くじ" in mg["canvasTexts"]

    # 2. 会員先行くじ中: くじ「会員先行中」、物販「開始前」
    mel = out["memberEarlyLottery"]
    assert mel["tabBadge"] == "会員先行中"
    assert mel["mode"]["pausePillLabel"] == "会員先行中"
    assert (
        mel["mode"]["pauseSummaryText"]
        == "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は13:30の上映前物販・くじから始まります"
    )
    assert mel["canvasPlan"]["isMemberEarly"] is True
    assert mel["canvasTexts"].count("会員先行中") == 2  # shutter plaque + standing sign
    assert "会員先行中 — 整理券は13:30〜 上映前物販・くじ" in mel["canvasTexts"]
    assert "休止中" not in mel["canvasTexts"]

    for key in ("memberEarlyGoodsFresh", "memberEarlyGoodsStale"):
        meg = out[key]
        assert meg["tabBadge"] == "開始前", key
        assert meg["mode"]["pausePillLabel"] == "開始前", key
        assert meg["mode"]["pauseSummaryText"] == "開始前 — 次は13:30〜 上映前物販・くじ", key
        assert meg["canvasPlan"]["isBeforeStart"] is True, key
        assert meg["canvasTexts"].count("開始前") == 2, key
        assert "開始前 — 次は13:30〜 上映前物販・くじ" in meg["canvasTexts"], key
        assert "休止中" not in meg["canvasTexts"], key

    # 3. 上映中など合間の休止: 「休止中」
    for key in ("midBreakGoods", "midBreakLottery"):
        mb = out[key]
        assert mb["tabBadge"] == "休止中", key
        assert mb["mode"]["pausePillLabel"] == "休止中", key
        assert mb["mode"]["pauseSummaryText"] == "休止中 — 次は18:00〜 上映後物販", key
        assert mb["canvasPlan"]["isBeforeStart"] is False, key
        assert mb["canvasTexts"].count("休止中") == 2, key
        assert "休止中 — 次は18:00〜 上映後物販" in mb["canvasTexts"], key

    # 4. 当日の全予定終了後: 「本日終了」（現行のまま）
    ed = out["endedDayGoods"]
    assert ed["tabBadge"] == "本日終了"
    assert ed["mode"]["pausePillLabel"] == "本日終了"
    assert ed["mode"]["pauseSummaryText"] == "本日の受付は終了しました"
    assert "本日終了" in ed["canvasTexts"]
    assert "受付終了" in ed["canvasTexts"]
    assert "本日の受付は終了しました" in ed["canvasTexts"]

    # 5. 開催日以外: 「休止中」（次回開催案内付き）
    od = out["offDayGoods"]
    assert od["tabBadge"] == "休止中"
    assert od["mode"]["pausePillLabel"] == "休止中"
    assert od["mode"]["pauseSummaryText"] == "休止中 — 次回は12/19（土）千葉"
    assert od["canvasTexts"].count("休止中") == 2
    assert "休止中 — 次回は12/19（土）千葉" in od["canvasTexts"]

    # 6. 全公演終了後: 現行表示のまま
    ae = out["allEndedLottery"]
    assert ae["tabBadge"] == "公演終了"
    assert ae["mode"]["pausePillLabel"] == "全公演終了"
    assert ae["mode"]["pauseSummaryText"] == "全公演が終了しました"
    assert "全公演終了" in ae["canvasTexts"]
    assert "公演終了" in ae["canvasTexts"]
    assert "全公演が終了しました" in ae["canvasTexts"]

    # Verify app.js wires unified before-start & member-early labels for share card, canvas, and pills
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "休止中（開始前）" not in app_js
    assert "開始前（休止中）" not in app_js
    assert "開始前の休止中" not in app_js
    assert "scheduleBeforeStart: isBeforeStart" in app_js
    assert "scheduleMemberEarly: isMemberEarly" in app_js
    assert 'headline = "開始前";' in app_js
    assert 'headline = "会員先行くじ実施中";' in app_js
    assert 'headline = "現在休止中";' in app_js


def test_official_page_links_and_modal_markup_in_index_html():
    import re

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    # Every anchor pointing to https://dai2group.jp/pages/seiriken must carry data-official-link
    official_anchors = re.findall(
        r"<a\b[^>]*href=[\"']https://dai2group\.jp/pages/seiriken[^\"']*[\"'][^>]*>",
        html,
    )
    assert len(official_anchors) >= 2
    for anchor_tag in official_anchors:
        assert "data-official-link" in anchor_tag, f"Missing data-official-link on {anchor_tag}"
        assert 'target="_blank"' in anchor_tag
        assert 'rel="noopener noreferrer"' in anchor_tag

    # Modal elements and required guidance text exist
    assert 'id="official-link-modal"' in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert "公式ページで整理券を確認するには種別と番号が必要です" in html
    assert 'id="official-modal-kind-lottery"' in html
    assert 'id="official-modal-kind-goods"' in html
    assert 'id="official-modal-number"' in html
    assert 'id="official-modal-cancel"' in html
    assert 'id="official-modal-submit"' in html


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_official_page_link_params_and_modal_flow_in_app_js():
    """Execute static/app.js in a minimal DOM harness to verify official page links,
    parameterized URLs, modal prompting, validation, cancellation, and page state sync."""
    app_js_path = STATIC_DIR / "app.js"
    script = f"""
    const fs = require("fs");
    const vm = require("vm");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const appCode = fs.readFileSync({json.dumps(str(app_js_path))}, "utf8");

    function createHarness(initialSearch = "", initialStorage = {{}}) {{
      const elementsById = new Map();
      const docListeners = new Map();
      const winListeners = new Map();
      const storageMap = new Map(Object.entries(initialStorage));
      const openedCalls = [];
      let currentHref = `https://zyuuuukak1n.dev/dai2-seiriken/${{initialSearch}}`;
      let activeElement = null;

      function makeClassList(initial = []) {{
        const set = new Set(initial);
        return {{
          add(...cls) {{ cls.forEach((c) => set.add(c)); }},
          remove(...cls) {{ cls.forEach((c) => set.delete(c)); }},
          contains(c) {{ return set.has(c); }},
          toggle(c, force) {{
            if (force === undefined) {{
              if (set.has(c)) {{ set.delete(c); return false; }}
              set.add(c); return true;
            }}
            if (force) set.add(c); else set.delete(c);
            return Boolean(force);
          }},
          toArray() {{ return Array.from(set); }},
        }};
      }}

      function makeEl(id, opts = {{}}) {{
        const listeners = new Map();
        const attrs = new Map(Object.entries(opts.attrs || {{}}));
        const el = {{
          id,
          value: opts.value || "",
          textContent: opts.textContent || "",
          className: "",
          disabled: Boolean(opts.disabled),
          dataset: Object.assign({{}}, opts.dataset || {{}}),
          style: {{}},
          validity: {{ badInput: false }},
          classList: makeClassList(opts.classes || []),
          setAttribute(k, v) {{ attrs.set(k, String(v)); }},
          getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
          addEventListener(type, fn) {{
            if (!listeners.has(type)) listeners.set(type, []);
            listeners.get(type).push(fn);
          }},
          dispatch(type, eventObj = {{}}) {{
            const ev = Object.assign(
              {{
                type,
                target: el,
                currentTarget: el,
                defaultPrevented: false,
                preventDefault() {{ this.defaultPrevented = true; }},
              }},
              eventObj
            );
            for (const fn of listeners.get(type) || []) {{
              fn(ev);
            }}
            return ev;
          }},
          focus() {{ activeElement = el; }},
          getContext() {{
            return {{
              save() {{}}, restore() {{}}, scale() {{}}, clearRect() {{}},
              measureText() {{ return {{ width: 10 }}; }},
              fillText() {{}}, beginPath() {{}}, moveTo() {{}}, lineTo() {{}},
              stroke() {{}}, closePath() {{}}, fill() {{}}, arc() {{}}, setLineDash() {{}},
            }};
          }},
          getBoundingClientRect() {{ return {{ width: 400, height: 170 }}; }},
          appendChild() {{}},
          remove() {{}},
        }};
        Object.defineProperty(el, "href", {{
          get() {{ return attrs.get("href") || ""; }},
          set(v) {{ attrs.set("href", String(v)); }},
        }});
        if (id) elementsById.set(id, el);
        return el;
      }}

      const body = makeEl("__body__", {{ dataset: {{ kind: "lottery" }} }});
      const headerLink = makeEl("header-official-link", {{
        attrs: {{ "data-official-link": "", href: "https://dai2group.jp/pages/seiriken" }},
      }});
      const footerLink = makeEl("footer-official-link", {{
        attrs: {{ "data-official-link": "", href: "https://dai2group.jp/pages/seiriken" }},
      }});
      const officialLinks = [headerLink, footerLink];

      const requiredIds = [
        "stale-banner", "stale-banner-text",
        "tab-lottery", "tab-goods", "tab-lottery-badge", "tab-goods-badge",
        "ticket-number-input", "btn-dec", "btn-inc", "btn-clear",
        "status-card", "schedule-slot-bar", "schedule-slot-text", "schedule-slot-note",
        "status-notice", "status-notice-text", "kpi-grid", "eta-panel", "eta-disclaimer",
        "round-pill", "flag-pill", "updated-at-text",
        "called-up-to-value", "called-up-to-unit", "remaining-value", "remaining-unit",
        "eta-value", "speed-badge", "queue-canvas", "canvas-caption",
        "gauge-left-label", "gauge-mid-label", "gauge-right-label",
        "gauge-fill", "gauge-marker", "gauge-bar-role", "btn-share-card",
        "push-status-pill", "push-description", "btn-push-toggle", "btn-push-label",
        "btn-test-push", "push-feedback", "ios-pwa-guide",
        "history-chart", "chart-points-count",
        "schedule-now-meta", "schedule-today-container", "schedule-others-container",
        "schedule-notes", "schedule-source-link",
        "official-link-modal", "official-modal-dialog", "official-modal-form",
        "official-modal-kind-lottery", "official-modal-kind-goods",
        "official-modal-number", "official-modal-error",
        "official-modal-cancel", "official-modal-close", "official-modal-submit",
        "toast",
      ];
      for (const id of requiredIds) {{
        const initOpts = id === "official-link-modal" || id === "official-modal-error"
          ? {{ classes: ["hidden"] }}
          : id === "official-modal-submit"
            ? {{ disabled: true }}
            : {{}};
        makeEl(id, initOpts);
      }}

      const documentMock = {{
        body,
        hidden: false,
        get activeElement() {{ return activeElement; }},
        getElementById(id) {{ return elementsById.get(id) || null; }},
        querySelectorAll(sel) {{
          if (sel.includes("data-official-link") || sel.includes("dai2group.jp/pages/seiriken")) {{
            return officialLinks;
          }}
          return [];
        }},
        addEventListener(type, fn) {{
          if (!docListeners.has(type)) docListeners.set(type, []);
          docListeners.get(type).push(fn);
        }},
        dispatch(type, eventObj = {{}}) {{
          const ev = Object.assign(
            {{ type, defaultPrevented: false, preventDefault() {{ this.defaultPrevented = true; }} }},
            eventObj
          );
          for (const fn of docListeners.get(type) || []) fn(ev);
          return ev;
        }},
        createElement() {{ return makeEl(""); }},
      }};

      const windowMock = {{
        URL,
        URLSearchParams,
        ScheduleHelper: helper,
        QueueCanvasRenderer: function () {{ this.updateState = function () {{}}; }},
        matchMedia() {{ return {{ matches: false }}; }},
        navigator: {{ userAgent: "Mozilla/5.0", platform: "Win32", maxTouchPoints: 0 }},
        location: {{
          get href() {{ return currentHref; }},
          get search() {{ return new URL(currentHref).search; }},
        }},
        history: {{
          replaceState(_s, _t, nextUrl) {{ currentHref = String(nextUrl); }},
        }},
        open(url, target, features) {{
          openedCalls.push({{ url: String(url), target, features }});
          return null;
        }},
        addEventListener(type, fn) {{
          if (!winListeners.has(type)) winListeners.set(type, []);
          winListeners.get(type).push(fn);
        }},
      }};

      const localStorageMock = {{
        getItem(k) {{ return storageMap.has(k) ? storageMap.get(k) : null; }},
        setItem(k, v) {{ storageMap.set(k, String(v)); }},
      }};

      const ctx = {{
        window: windowMock,
        document: documentMock,
        navigator: windowMock.navigator,
        localStorage: localStorageMock,
        URL,
        URLSearchParams,
        console,
        fetch: () => new Promise(() => {{}}),
        setInterval: () => 1,
        setTimeout: () => 1,
        clearTimeout: () => {{}},
      }};
      ctx.globalThis = ctx;

      vm.runInNewContext(appCode, ctx);

      return {{
        el: (id) => elementsById.get(id),
        body,
        headerLink,
        footerLink,
        openedCalls,
        getHref: () => currentHref,
        getPrefs: () => JSON.parse(storageMap.get("dai2_seiriken_prefs_v1") || "{{}}"),
        dispatchDoc: (type, ev) => documentMock.dispatch(type, ev),
      }};
    }}

    // Scenario 1: Initial page with ?k=lottery&n=176 already set
    const s1 = createHarness("?k=lottery&n=176");
    const s1HeaderClick = s1.headerLink.dispatch("click");
    const s1FooterClick = s1.footerLink.dispatch("click");

    // Scenario 2: Unset number -> click header link -> modal opens -> invalid inputs rejected -> cancel works
    const s2 = createHarness("");
    const s2HeaderHrefBefore = s2.headerLink.getAttribute("href");
    const s2FooterHrefBefore = s2.footerLink.getAttribute("href");
    const s2HeaderClick = s2.headerLink.dispatch("click");
    const s2ModalOpenAfterClick = !s2.el("official-link-modal").classList.contains("hidden");
    const s2SubmitDisabledInitial = s2.el("official-modal-submit").disabled;

    // Attempt submit while empty
    s2.el("official-modal-form").dispatch("submit");
    const s2EmptyError = s2.el("official-modal-error").textContent;
    const s2StillOpenAfterEmpty = !s2.el("official-link-modal").classList.contains("hidden");

    // Invalid values must keep submit disabled & prevent opening
    const invalidChecks = [];
    for (const badVal of ["0", "-5", "100000", "12.5", "1e2", "abc"]) {{
      s2.el("official-modal-number").validity.badInput = false;
      s2.el("official-modal-number").value = badVal;
      s2.el("official-modal-number").dispatch("input");
      s2.el("official-modal-form").dispatch("submit");
      invalidChecks.push({{
        val: badVal,
        disabled: s2.el("official-modal-submit").disabled,
        hasError: !s2.el("official-modal-error").classList.contains("hidden"),
        openedCount: s2.openedCalls.length,
      }});
    }}

    // Browser badInput (e.g. typing "-" or "12e" in number input)
    s2.el("official-modal-number").value = "";
    s2.el("official-modal-number").validity.badInput = true;
    s2.el("official-modal-number").dispatch("input");
    s2.el("official-modal-form").dispatch("submit");
    const s2BadInputCheck = {{
      disabled: s2.el("official-modal-submit").disabled,
      hasError: !s2.el("official-modal-error").classList.contains("hidden"),
      openedCount: s2.openedCalls.length,
    }};
    s2.el("official-modal-number").validity.badInput = false;

    // Cancel via cancel button
    s2.el("official-modal-cancel").dispatch("click");
    const s2ClosedAfterCancel = s2.el("official-link-modal").classList.contains("hidden");

    // Open from footer link, cancel via backdrop click
    const s2FooterClick = s2.footerLink.dispatch("click");
    const s2OpenedFromFooter = !s2.el("official-link-modal").classList.contains("hidden");
    s2.el("official-link-modal").dispatch("click", {{ target: s2.el("official-link-modal") }});
    const s2ClosedAfterBackdrop = s2.el("official-link-modal").classList.contains("hidden");

    // Open again, cancel via Escape key
    s2.headerLink.dispatch("click");
    s2.dispatchDoc("keydown", {{ key: "Escape" }});
    const s2ClosedAfterEsc = s2.el("official-link-modal").classList.contains("hidden");
    const s2PrefsAfterCancels = s2.getPrefs();
    const s2HrefAfterCancels = s2.getHref();

    // Scenario 3: Open modal from footer link -> pick goods & enter 42 -> submit
    const s3 = createHarness("");
    s3.footerLink.dispatch("click");
    s3.el("official-modal-kind-goods").dispatch("click");
    s3.el("official-modal-number").value = "42";
    s3.el("official-modal-number").dispatch("input");
    const s3SubmitEnabled = !s3.el("official-modal-submit").disabled;
    s3.el("official-modal-form").dispatch("submit");

    const s3AfterSubmit = {{
      modalClosed: s3.el("official-link-modal").classList.contains("hidden"),
      openedCalls: s3.openedCalls.slice(),
      bodyKind: s3.body.dataset.kind,
      tabGoodsActive: s3.el("tab-goods").classList.contains("active"),
      tabLotteryActive: s3.el("tab-lottery").classList.contains("active"),
      mainNumberInput: s3.el("ticket-number-input").value,
      pageUrl: s3.getHref(),
      prefs: s3.getPrefs(),
      headerHref: s3.headerLink.getAttribute("href"),
      footerHref: s3.footerLink.getAttribute("href"),
    }};

    // Subsequent click on header link should NOT open modal, should navigate natively
    const s3NextClick = s3.headerLink.dispatch("click");
    const s3ModalRemainedClosed = s3.el("official-link-modal").classList.contains("hidden");

    // Switching back to lottery (unset) resets hrefs and re-enables modal prompt
    s3.el("tab-lottery").dispatch("click");
    const s3HeaderHrefLotteryUnset = s3.headerLink.getAttribute("href");
    const s3FooterHrefLotteryUnset = s3.footerLink.getAttribute("href");
    const s3LotteryClick = s3.headerLink.dispatch("click");
    const s3ModalReopened = !s3.el("official-link-modal").classList.contains("hidden");

    // Inside reopened modal, switching to goods auto-fills existing goods number (42) if untouched
    s3.el("official-modal-kind-goods").dispatch("click");
    const s3AutoFilledGoodsVal = s3.el("official-modal-number").value;
    const s3AutoFilledSubmitEnabled = !s3.el("official-modal-submit").disabled;

    // Clearing number on page resets official links
    s3.el("official-modal-close").dispatch("click");
    s3.el("tab-goods").dispatch("click");
    s3.el("btn-clear").dispatch("click");
    const s3HeaderHrefAfterClear = s3.headerLink.getAttribute("href");
    const s3FooterHrefAfterClear = s3.footerLink.getAttribute("href");

    console.log(JSON.stringify({{
      s1: {{
        headerHref: s1.headerLink.getAttribute("href"),
        footerHref: s1.footerLink.getAttribute("href"),
        headerPrevented: s1HeaderClick.defaultPrevented,
        footerPrevented: s1FooterClick.defaultPrevented,
        modalHidden: s1.el("official-link-modal").classList.contains("hidden"),
      }},
      s2: {{
        headerHrefBefore: s2HeaderHrefBefore,
        footerHrefBefore: s2FooterHrefBefore,
        headerPrevented: s2HeaderClick.defaultPrevented,
        modalOpenAfterClick: s2ModalOpenAfterClick,
        submitDisabledInitial: s2SubmitDisabledInitial,
        emptyError: s2EmptyError,
        stillOpenAfterEmpty: s2StillOpenAfterEmpty,
        invalidChecks,
        badInputCheck: s2BadInputCheck,
        closedAfterCancel: s2ClosedAfterCancel,
        footerPrevented: s2FooterClick.defaultPrevented,
        openedFromFooter: s2OpenedFromFooter,
        closedAfterBackdrop: s2ClosedAfterBackdrop,
        closedAfterEsc: s2ClosedAfterEsc,
        openedCount: s2.openedCalls.length,
        prefsAfterCancels: s2PrefsAfterCancels,
        hrefAfterCancels: s2HrefAfterCancels,
      }},
      s3: {{
        submitEnabled: s3SubmitEnabled,
        afterSubmit: s3AfterSubmit,
        nextClickPrevented: s3NextClick.defaultPrevented,
        modalRemainedClosed: s3ModalRemainedClosed,
        headerHrefLotteryUnset: s3HeaderHrefLotteryUnset,
        footerHrefLotteryUnset: s3FooterHrefLotteryUnset,
        lotteryClickPrevented: s3LotteryClick.defaultPrevented,
        modalReopened: s3ModalReopened,
        autoFilledGoodsVal: s3AutoFilledGoodsVal,
        autoFilledSubmitEnabled: s3AutoFilledSubmitEnabled,
        headerHrefAfterClear: s3HeaderHrefAfterClear,
        footerHrefAfterClear: s3FooterHrefAfterClear,
      }},
    }}));
    """
    out = _run_node_json(script)

    # Scenario 1: Pre-configured kind & number opens directly with ?k=&n=
    s1 = out["s1"]
    assert s1["headerHref"] == "https://dai2group.jp/pages/seiriken?k=lottery&n=176"
    assert s1["footerHref"] == "https://dai2group.jp/pages/seiriken?k=lottery&n=176"
    assert s1["headerPrevented"] is False
    assert s1["footerPrevented"] is False
    assert s1["modalHidden"] is True

    # Scenario 2: Unset number prompts modal; invalid/empty blocked; cancel works cleanly
    s2 = out["s2"]
    assert s2["headerHrefBefore"] == "https://dai2group.jp/pages/seiriken"
    assert s2["footerHrefBefore"] == "https://dai2group.jp/pages/seiriken"
    assert s2["headerPrevented"] is True
    assert s2["modalOpenAfterClick"] is True
    assert s2["submitDisabledInitial"] is True
    assert s2["emptyError"] != ""
    assert s2["stillOpenAfterEmpty"] is True
    for chk in s2["invalidChecks"]:
        assert chk["disabled"] is True, chk
        assert chk["hasError"] is True, chk
        assert chk["openedCount"] == 0, chk
    assert s2["badInputCheck"]["disabled"] is True
    assert s2["badInputCheck"]["hasError"] is True
    assert s2["badInputCheck"]["openedCount"] == 0
    assert s2["closedAfterCancel"] is True
    assert s2["footerPrevented"] is True
    assert s2["openedFromFooter"] is True
    assert s2["closedAfterBackdrop"] is True
    assert s2["closedAfterEsc"] is True
    assert s2["openedCount"] == 0
    assert s2["prefsAfterCancels"]["kind"] == "lottery"
    assert s2["prefsAfterCancels"]["numbers"] == {"lottery": None, "goods": None}
    assert "n=" not in s2["hrefAfterCancels"]

    # Scenario 3: Valid modal submit opens parameterized URL AND updates page settings
    s3 = out["s3"]
    assert s3["submitEnabled"] is True
    after = s3["afterSubmit"]
    assert after["modalClosed"] is True
    assert after["openedCalls"] == [
        {
            "url": "https://dai2group.jp/pages/seiriken?k=goods&n=42",
            "target": "_blank",
            "features": "noopener,noreferrer",
        }
    ]
    assert after["bodyKind"] == "goods"
    assert after["tabGoodsActive"] is True
    assert after["tabLotteryActive"] is False
    assert after["mainNumberInput"] == "42"
    assert after["pageUrl"].endswith("?k=goods&n=42")
    assert after["prefs"]["kind"] == "goods"
    assert after["prefs"]["numbers"]["goods"] == 42
    assert after["headerHref"] == "https://dai2group.jp/pages/seiriken?k=goods&n=42"
    assert after["footerHref"] == "https://dai2group.jp/pages/seiriken?k=goods&n=42"
    assert s3["nextClickPrevented"] is False
    assert s3["modalRemainedClosed"] is True

    # Switching to unset kind or clearing resets hrefs and prompts again
    assert s3["headerHrefLotteryUnset"] == "https://dai2group.jp/pages/seiriken"
    assert s3["footerHrefLotteryUnset"] == "https://dai2group.jp/pages/seiriken"
    assert s3["lotteryClickPrevented"] is True
    assert s3["modalReopened"] is True
    assert s3["autoFilledGoodsVal"] == "42"
    assert s3["autoFilledSubmitEnabled"] is True
    assert s3["headerHrefAfterClear"] == "https://dai2group.jp/pages/seiriken"
    assert s3["footerHrefAfterClear"] == "https://dai2group.jp/pages/seiriken"


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_after_screening_no_ticket_mode_and_stale_safety_stop_in_app_js():
    app_js_path = STATIC_DIR / "app.js"
    script = f"""
    const fs = require("fs");
    const vm = require("vm");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const scheduleData = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const appCode = fs.readFileSync({json.dumps(str(app_js_path))}, "utf8");

    const elementsById = new Map();
    function makeClassList() {{
      const set = new Set();
      return {{
        add(...cls) {{ cls.forEach((c) => set.add(c)); }},
        remove(...cls) {{ cls.forEach((c) => set.delete(c)); }},
        contains(c) {{ return set.has(c); }},
        toggle(c, force) {{
          if (force === undefined) {{
            if (set.has(c)) {{ set.delete(c); return false; }}
            set.add(c); return true;
          }}
          if (force) set.add(c); else set.delete(c);
          return Boolean(force);
        }},
      }};
    }}
    function makeEl(id) {{
      const listeners = new Map();
      const attrs = new Map();
      const el = {{
        id,
        value: "",
        textContent: "",
        className: "",
        disabled: false,
        dataset: {{}},
        style: {{}},
        validity: {{ badInput: false }},
        classList: makeClassList(),
        setAttribute(k, v) {{ attrs.set(k, String(v)); }},
        getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
        addEventListener(t, fn) {{
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        }},
        dispatch(t) {{ for (const fn of listeners.get(t) || []) fn({{ type: t, target: el, currentTarget: el, preventDefault() {{}} }}); }},
        focus() {{}},
        getContext() {{
          return {{
            save() {{}}, restore() {{}}, scale() {{}}, clearRect() {{}},
            measureText() {{ return {{ width: 10 }}; }},
            fillText() {{}}, beginPath() {{}}, moveTo() {{}}, lineTo() {{}},
            stroke() {{}}, closePath() {{}}, fill() {{}}, arc() {{}}, setLineDash() {{}},
          }};
        }},
        getBoundingClientRect() {{ return {{ width: 400, height: 170 }}; }},
        appendChild() {{}},
        remove() {{}},
      }};
      if (id) elementsById.set(id, el);
      return el;
    }}

    const requiredIds = [
      "stale-banner", "stale-banner-text",
      "tab-lottery", "tab-goods", "tab-lottery-badge", "tab-goods-badge",
      "ticket-number-input", "btn-dec", "btn-inc", "btn-clear",
      "status-card", "schedule-slot-bar", "schedule-slot-text", "schedule-slot-note",
      "status-notice", "status-notice-text", "kpi-grid", "eta-panel", "eta-disclaimer",
      "round-pill", "flag-pill", "updated-at-text",
      "called-up-to-value", "called-up-to-unit", "remaining-value", "remaining-unit",
      "eta-value", "speed-badge", "queue-canvas", "canvas-caption",
      "gauge-left-label", "gauge-mid-label", "gauge-right-label",
      "gauge-fill", "gauge-marker", "gauge-bar-role", "btn-share-card",
      "push-status-pill", "push-description", "btn-push-toggle", "btn-push-label",
      "btn-test-push", "push-feedback", "ios-pwa-guide",
      "history-chart", "chart-points-count",
      "schedule-now-meta", "schedule-today-container", "schedule-others-container",
      "schedule-notes", "schedule-source-link",
      "official-link-modal", "official-modal-dialog", "official-modal-form",
      "official-modal-kind-lottery", "official-modal-kind-goods",
      "official-modal-number", "official-modal-error",
      "official-modal-cancel", "official-modal-close", "official-modal-submit",
      "toast",
    ];
    for (const id of requiredIds) makeEl(id);

    let fakeNowMs = Date.parse("2026-12-12T02:30:00.000Z"); // 2026-12-12 11:30 JST (active 上映前物販・くじ)
    let statusPayload = {{
      ready: true,
      round: 10,
      updatedAt: "2026-12-12T02:29:00.000Z",
      stale: true,
      stale_reason: "no_fresh_data",
      staleReason: "最終取得から10分以上新しいデータがないため、情報が古い可能性があります",
      kinds: {{
        lottery: {{
          calledUpTo: 100,
          distributionEnded: false,
          guidanceEnded: false,
          salesEnded: false,
          updatedAt: "2026-12-12T02:15:00.000Z",
          estimate: {{ status: "stale", reasonText: "情報が古い可能性があります", ratePerMin: null, rateLowPerMin: null, rateHighPerMin: null, sampleCount: 4 }},
          history: [],
        }},
        goods: {{
          calledUpTo: 120,
          distributionEnded: false,
          guidanceEnded: false,
          salesEnded: false,
          updatedAt: "2026-12-12T02:15:00.000Z",
          estimate: {{ status: "stale", reasonText: "情報が古い可能性があります", ratePerMin: null, rateLowPerMin: null, rateHighPerMin: null, sampleCount: 4 }},
          history: [],
        }},
      }},
    }};

    class MockDate extends Date {{
      constructor(...args) {{
        if (args.length === 0) super(fakeNowMs);
        else super(...args);
      }}
      static now() {{ return fakeNowMs; }}
    }}

    const documentMock = {{
      body: makeEl("__body__"),
      hidden: false,
      activeElement: null,
      getElementById(id) {{ return elementsById.get(id) || null; }},
      querySelectorAll() {{ return []; }},
      addEventListener() {{}},
      createElement() {{ return makeEl(""); }},
      createElementNS() {{ return makeEl(""); }},
    }};

    let statusPollFn = null;
    const windowMock = {{
      URL,
      URLSearchParams,
      ScheduleHelper: helper,
      QueueCanvasRenderer: function () {{ this.updateState = function () {{}}; }},
      matchMedia() {{ return {{ matches: false }}; }},
      navigator: {{ userAgent: "Mozilla/5.0", platform: "Win32", maxTouchPoints: 0 }},
      location: {{
        get href() {{ return "https://zyuuuukak1n.dev/dai2-seiriken/?k=lottery&n=150"; }},
        get search() {{ return "?k=lottery&n=150"; }},
      }},
      history: {{ replaceState() {{}} }},
      addEventListener() {{}},
    }};

    const ctx = {{
      window: windowMock,
      document: documentMock,
      navigator: windowMock.navigator,
      localStorage: {{ getItem: () => null, setItem: () => {{}} }},
      Date: MockDate,
      URL,
      URLSearchParams,
      console,
      fetch: async (url) => {{
        if (String(url).includes("schedule.json")) {{
          return {{ ok: true, json: async () => scheduleData }};
        }}
        if (String(url).includes("api/status")) {{
          return {{ ok: true, json: async () => statusPayload }};
        }}
        return {{ ok: true, json: async () => ({{ enabled: false, publicKey: "" }}) }};
      }},
      setInterval: (fn, ms) => {{ if (ms === 15000) statusPollFn = fn; return 1; }},
      setTimeout: () => 1,
      clearTimeout: () => {{}},
    }};
    ctx.globalThis = ctx;

    vm.runInNewContext(appCode, ctx);

    (async () => {{
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
      const staleEta = elementsById.get("eta-value").textContent;
      const staleSpeed = elementsById.get("speed-badge").textContent;

      // Recover with fresh estimate
      statusPayload = {{
        ...statusPayload,
        stale: false,
        stale_reason: null,
        staleReason: null,
        kinds: {{
          ...statusPayload.kinds,
          lottery: {{
            ...statusPayload.kinds.lottery,
            estimate: {{ status: "ok", reasonText: "", ratePerMin: 2.0, rateLowPerMin: 1.5, rateHighPerMin: 2.5, sampleCount: 5 }},
          }},
        }},
      }};
      statusPollFn();
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
      const recoveredEta = elementsById.get("eta-value").textContent;

      // Switch clock to 大阪1 上映後物販 (16:15 JST = 07:15 UTC) with official guidanceEnded=false
      fakeNowMs = Date.parse("2026-12-12T07:15:00.000Z");
      statusPollFn();
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
      const postLotteryFlag = elementsById.get("flag-pill").textContent;
      const postLotteryNotice = elementsById.get("status-notice-text").textContent;
      const postLotteryNote = elementsById.get("schedule-slot-note").textContent;

      // Switch to goods tab during 上映後物販
      elementsById.get("tab-goods").dispatch("click");
      const postGoodsFlag = elementsById.get("flag-pill").textContent;
      const postGoodsNotice = elementsById.get("status-notice-text").textContent;
      const postGoodsNote = elementsById.get("schedule-slot-note").textContent;

      console.log(JSON.stringify({{
        staleEta,
        staleSpeed,
        recoveredEta,
        postLotteryFlag,
        postLotteryNotice,
        postLotteryNote,
        postGoodsFlag,
        postGoodsNotice,
        postGoodsNote,
      }}));
    }})();
    """
    out = _run_node_json(script)
    assert out["staleEta"] == "情報が古い可能性があります"
    assert out["staleSpeed"] == "進行速度: --"
    assert "あと約" in out["recoveredEta"] and "分" in out["recoveredEta"]
    assert out["postLotteryFlag"] == "整理券なしで利用可"
    assert "上映後は整理券なしの通常整列です" in out["postLotteryNotice"]
    assert "上映後は整理券なしの通常整列です" in out["postLotteryNote"]
    assert "当日分が残っている場合のみ開催" in out["postLotteryNote"]
    assert out["postGoodsFlag"] == "整理券なしで利用可"
    assert "上映後は整理券なしの通常整列です" in out["postGoodsNotice"]
    assert "上映後は整理券なしの通常整列です" in out["postGoodsNote"]


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_admin_js_prefills_from_api_state_and_posts_with_memory_token():
    admin_js_path = STATIC_DIR / "admin.js"
    script = f"""
    const fs = require("fs");
    const vm = require("vm");
    const adminCode = fs.readFileSync({json.dumps(str(admin_js_path))}, "utf8");

    const elementsById = new Map();
    function makeClassList() {{
      const set = new Set(["hidden"]);
      return {{
        add(...cls) {{ cls.forEach((c) => set.add(c)); }},
        remove(...cls) {{ cls.forEach((c) => set.delete(c)); }},
        contains(c) {{ return set.has(c); }},
      }};
    }}
    function makeEl(id) {{
      const listeners = new Map();
      const el = {{
        id,
        value: "",
        checked: false,
        textContent: "",
        className: "",
        disabled: false,
        classList: makeClassList(),
        addEventListener(t, fn) {{
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        }},
        dispatch(t) {{
          for (const fn of listeners.get(t) || []) {{
            fn({{ type: t, target: el, currentTarget: el, preventDefault() {{}} }});
          }}
        }},
        focus() {{}},
      }};
      elementsById.set(id, el);
      return el;
    }}

    for (const id of [
      "admin-state-form", "admin-token-input", "round-input",
      "btn-reload-state", "btn-submit-state", "admin-current-meta", "admin-feedback",
      "lottery-called-up-to", "lottery-distribution-ended", "lottery-guidance-ended", "lottery-sales-ended",
      "goods-called-up-to", "goods-distribution-ended", "goods-guidance-ended", "goods-sales-ended",
    ]) makeEl(id);

    let storageTouched = false;
    const fetchCalls = [];
    const ctx = {{
      document: {{
        getElementById: (id) => elementsById.get(id) || null,
      }},
      localStorage: new Proxy({{}}, {{
        get() {{ storageTouched = true; return () => null; }},
        set() {{ storageTouched = true; return true; }},
      }}),
      sessionStorage: new Proxy({{}}, {{
        get() {{ storageTouched = true; return () => null; }},
        set() {{ storageTouched = true; return true; }},
      }}),
      console,
      fetch: async (url, opts) => {{
        fetchCalls.push({{ url: String(url), opts: opts || {{}} }});
        if (String(url).includes("/api/state")) {{
          return {{
            ok: true,
            status: 200,
            json: async () => ({{
              ready: true,
              schemaVersion: 1,
              round: 12,
              updatedAt: "2026-12-13T05:00:00.000Z",
              stale: false,
              kinds: {{
                lottery: {{ calledUpTo: 88, distributionEnded: true, guidanceEnded: false, salesEnded: false, updatedAt: "2026-12-13T05:00:00.000Z", place: "A" }},
                goods: {{ calledUpTo: 135, distributionEnded: false, guidanceEnded: true, salesEnded: false, updatedAt: "2026-12-13T05:00:00.000Z", place: "B" }},
              }},
            }}),
          }};
        }}
        return {{
          ok: true,
          status: 200,
          json: async () => ({{ ok: true, accepted: true, reason: "updated", round: 12, changedKinds: ["lottery"] }}),
        }};
      }},
    }};
    ctx.globalThis = ctx;

    vm.runInNewContext(adminCode, ctx);

    (async () => {{
      await new Promise((r) => setImmediate(r));
      const prefilled = {{
        round: elementsById.get("round-input").value,
        lotteryCalled: elementsById.get("lottery-called-up-to").value,
        lotteryDist: elementsById.get("lottery-distribution-ended").checked,
        goodsCalled: elementsById.get("goods-called-up-to").value,
        goodsGuid: elementsById.get("goods-guidance-ended").checked,
      }};

      elementsById.get("admin-token-input").value = "mem-secret-token";
      elementsById.get("admin-token-input").dispatch("input");
      elementsById.get("lottery-called-up-to").value = "95";
      elementsById.get("admin-state-form").dispatch("submit");
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));

      const postCall = fetchCalls.find((c) => c.opts && c.opts.method === "POST");
      console.log(JSON.stringify({{
        prefilled,
        storageTouched,
        postUrl: postCall ? postCall.url : null,
        postToken: postCall ? postCall.opts.headers["X-Admin-Token"] : null,
        postBody: postCall ? JSON.parse(postCall.opts.body) : null,
        feedback: elementsById.get("admin-feedback").textContent,
      }}));
    }})();
    """
    out = _run_node_json(script)
    assert out["storageTouched"] is False
    assert out["prefilled"] == {
        "round": "12",
        "lotteryCalled": "88",
        "lotteryDist": True,
        "goodsCalled": "135",
        "goodsGuid": True,
    }
    assert out["postUrl"] == "./api/admin/state"
    assert out["postToken"] == "mem-secret-token"
    assert out["postBody"]["round"] == 12
    assert out["postBody"]["kinds"]["lottery"]["calledUpTo"] == 95
    assert out["postBody"]["kinds"]["lottery"]["distributionEnded"] is True
    assert out["postBody"]["kinds"]["goods"]["calledUpTo"] == 135
    assert out["postBody"]["kinds"]["goods"]["guidanceEnded"] is True
    assert "更新を反映しました" in out["feedback"]


@pytest.mark.skipif(NODE_BIN is None, reason="Node.js not installed")
def test_urgency_emphasis_and_called_hero_css_and_app_js():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    # HTML markup includes called-hero while retaining queue-canvas for jump + confetti
    for marker in ('id="called-hero"', 'id="called-hero-badge"', 'id="called-hero-number"', 'id="called-hero-sub"', 'id="queue-canvas"'):
        assert marker in html

    # CSS includes near-20, near-5 pulse, prefers-reduced-motion disablement, and near-fullscreen called-hero
    assert ".status-card.is-near-20" in css
    assert ".status-card.is-near-5" in css
    assert "@keyframes near-5-pulse" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "animation: none;" in css
    assert ".called-hero" in css
    assert "vh" in css

    app_js_path = STATIC_DIR / "app.js"
    script = f"""
    const fs = require("fs");
    const vm = require("vm");
    const helper = require({json.dumps(str(SCHEDULE_HELPER_JS))});
    const scheduleData = JSON.parse(fs.readFileSync({json.dumps(str(SCHEDULE_JSON))}, "utf8"));
    const appCode = fs.readFileSync({json.dumps(str(app_js_path))}, "utf8");

    const elementsById = new Map();
    function makeClassList() {{
      const set = new Set();
      return {{
        add(...cls) {{ cls.forEach((c) => set.add(c)); }},
        remove(...cls) {{ cls.forEach((c) => set.delete(c)); }},
        contains(c) {{ return set.has(c); }},
        toggle(c, force) {{
          if (force === undefined) {{
            if (set.has(c)) {{ set.delete(c); return false; }}
            set.add(c); return true;
          }}
          if (force) set.add(c); else set.delete(c);
          return Boolean(force);
        }},
      }};
    }}
    function makeEl(id) {{
      const listeners = new Map();
      const attrs = new Map();
      const el = {{
        id,
        value: "",
        textContent: "",
        className: "",
        disabled: false,
        dataset: {{}},
        style: {{}},
        validity: {{ badInput: false }},
        classList: makeClassList(),
        setAttribute(k, v) {{ attrs.set(k, String(v)); }},
        getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
        addEventListener(t, fn) {{
          if (!listeners.has(t)) listeners.set(t, []);
          listeners.get(t).push(fn);
        }},
        dispatch(t) {{ for (const fn of listeners.get(t) || []) fn({{ type: t, target: el, currentTarget: el, preventDefault() {{}} }}); }},
        focus() {{}},
        getContext() {{
          return {{
            save() {{}}, restore() {{}}, scale() {{}}, clearRect() {{}},
            measureText() {{ return {{ width: 10 }}; }},
            fillText() {{}}, beginPath() {{}}, moveTo() {{}}, lineTo() {{}},
            stroke() {{}}, closePath() {{}}, fill() {{}}, arc() {{}}, setLineDash() {{}},
          }};
        }},
        getBoundingClientRect() {{ return {{ width: 400, height: 170 }}; }},
        appendChild() {{}},
        remove() {{}},
      }};
      if (id) elementsById.set(id, el);
      return el;
    }}

    const requiredIds = [
      "stale-banner", "stale-banner-text",
      "tab-lottery", "tab-goods", "tab-lottery-badge", "tab-goods-badge",
      "ticket-number-input", "btn-dec", "btn-inc", "btn-clear",
      "status-card", "schedule-slot-bar", "schedule-slot-text", "schedule-slot-note",
      "status-notice", "status-notice-text",
      "called-hero", "called-hero-badge", "called-hero-number", "called-hero-sub",
      "kpi-grid", "eta-panel", "eta-disclaimer",
      "round-pill", "flag-pill", "updated-at-text",
      "called-up-to-value", "called-up-to-unit", "remaining-value", "remaining-unit",
      "eta-value", "speed-badge", "queue-canvas", "canvas-caption",
      "gauge-left-label", "gauge-mid-label", "gauge-right-label",
      "gauge-fill", "gauge-marker", "gauge-bar-role", "btn-share-card",
      "push-status-pill", "push-description", "btn-push-toggle", "btn-push-label",
      "btn-test-push", "push-feedback", "ios-pwa-guide",
      "history-chart", "chart-points-count",
      "schedule-now-meta", "schedule-today-container", "schedule-others-container",
      "schedule-notes", "schedule-source-link",
      "official-link-modal", "official-modal-dialog", "official-modal-form",
      "official-modal-kind-lottery", "official-modal-kind-goods",
      "official-modal-number", "official-modal-error",
      "official-modal-cancel", "official-modal-close", "official-modal-submit",
      "toast",
    ];
    for (const id of requiredIds) makeEl(id);

    const fakeNowMs = Date.parse("2026-12-12T02:30:00.000Z"); // 2026-12-12 11:30 JST (active 上映前物販・くじ)
    let currentCalled = 100;
    let guidanceEnded = false;

    class MockDate extends Date {{
      constructor(...args) {{
        if (args.length === 0) super(fakeNowMs);
        else super(...args);
      }}
      static now() {{ return fakeNowMs; }}
    }}

    const rendererUpdates = [];
    const documentMock = {{
      body: makeEl("__body__"),
      hidden: false,
      activeElement: null,
      getElementById(id) {{ return elementsById.get(id) || null; }},
      querySelectorAll() {{ return []; }},
      addEventListener() {{}},
      createElement() {{ return makeEl(""); }},
      createElementNS() {{ return makeEl(""); }},
    }};

    const windowMock = {{
      ScheduleHelper: helper,
      QueueCanvasRenderer: function () {{
        this.updateState = function (st) {{ rendererUpdates.push(st); }};
      }},
      ShareCardLayout: {{ fitTextToWidth(ctx, text) {{ return {{ text: String(text), font: "12px sans-serif" }}; }} }},
      location: {{ href: "https://example.test/?k=lottery&n=125", search: "?k=lottery&n=125" }},
      history: {{ replaceState() {{}} }},
      matchMedia() {{ return {{ matches: false }}; }},
      navigator: {{ userAgent: "Mozilla/5.0", platform: "Win32", maxTouchPoints: 0 }},
      addEventListener() {{}},
      open() {{}},
    }};

    let pollFn = null;
    const ctx = {{
      window: windowMock,
      document: documentMock,
      navigator: windowMock.navigator,
      localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
      Date: MockDate,
      URL,
      URLSearchParams,
      Intl,
      Math,
      JSON,
      setTimeout() {{ return 1; }},
      clearTimeout() {{}},
      setInterval(fn, ms) {{
        if (ms === 15000) pollFn = fn;
        return 1;
      }},
      clearInterval() {{}},
      async fetch(url) {{
        if (String(url).includes("schedule.json")) {{
          return {{ ok: true, json: async () => scheduleData }};
        }}
        if (String(url).includes("vapid-public-key")) {{
          return {{ ok: true, json: async () => ({{ enabled: false, publicKey: "" }}) }};
        }}
        return {{
          ok: true,
          json: async () => ({{
            ready: true,
            round: 10,
            updatedAt: "2026-12-12T02:29:00.000Z",
            stale: false,
            kinds: {{
              lottery: {{
                calledUpTo: currentCalled,
                distributionEnded: false,
                guidanceEnded,
                salesEnded: false,
                updatedAt: "2026-12-12T02:29:00.000Z",
                estimate: {{ status: "ok", ratePerMin: 2.0, rateLowPerMin: 1.5, rateHighPerMin: 2.5, sampleCount: 5 }},
                history: [],
              }},
              goods: {{
                calledUpTo: 100,
                distributionEnded: false,
                guidanceEnded: false,
                salesEnded: false,
                updatedAt: "2026-12-12T02:29:00.000Z",
                estimate: {{ status: "ok", ratePerMin: 2.0, rateLowPerMin: 1.5, rateHighPerMin: 2.5, sampleCount: 5 }},
                history: [],
              }},
            }},
          }}),
        }};
      }},
    }};
    ctx.globalThis = ctx;
    vm.createContext(ctx);
    vm.runInContext(appCode, ctx);

    function snapshot() {{
      const sc = elementsById.get("status-card");
      const hero = elementsById.get("called-hero");
      return {{
        near20: sc.classList.contains("is-near-20"),
        near5: sc.classList.contains("is-near-5"),
        called: sc.classList.contains("is-called"),
        heroHidden: hero.classList.contains("hidden"),
        heroNum: elementsById.get("called-hero-number").textContent,
        heroBadge: elementsById.get("called-hero-badge").textContent,
        remainingText: elementsById.get("remaining-value").textContent,
      }};
    }}

    function setTicket(numStr) {{
      const input = elementsById.get("ticket-number-input");
      input.value = numStr;
      input.dispatch("input");
      return snapshot();
    }}

    (async () => {{
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));

      const s25 = snapshot(); // myNumber=125, called=100 -> remaining 25
      const s20 = setTicket("120");
      const s6 = setTicket("106");
      const s5 = setTicket("105");
      const s1 = setTicket("101");
      const sCalled = setTicket("100");
      const lastRenderer = rendererUpdates[rendererUpdates.length - 1];

      // When calledUpTo = 0 (not started yet), even myNumber=3 must NOT show near-5 or called
      currentCalled = 0;
      pollFn();
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
      const sPreStart = setTicket("3");

      // When guidanceEnded = true, urgency classes & calledHero are cleared
      currentCalled = 100;
      guidanceEnded = true;
      pollFn();
      await new Promise((r) => setImmediate(r));
      await new Promise((r) => setImmediate(r));
      const sFreeEntry = setTicket("100");

      console.log(JSON.stringify({{
        s25,
        s20,
        s6,
        s5,
        s1,
        sCalled,
        lastRenderer,
        sPreStart,
        sFreeEntry,
      }}));
    }})();
    """
    out = _run_node_json(script)

    assert out["s25"]["near20"] is False
    assert out["s25"]["near5"] is False
    assert out["s25"]["called"] is False
    assert out["s25"]["heroHidden"] is True

    for snap in (out["s20"], out["s6"]):
        assert snap["near20"] is True
        assert snap["near5"] is False
        assert snap["called"] is False
        assert snap["heroHidden"] is True

    for snap in (out["s5"], out["s1"]):
        assert snap["near20"] is False
        assert snap["near5"] is True
        assert snap["called"] is False
        assert snap["heroHidden"] is True

    assert out["sCalled"]["called"] is True
    assert out["sCalled"]["near20"] is False
    assert out["sCalled"]["near5"] is False
    assert out["sCalled"]["heroHidden"] is False
    assert out["sCalled"]["heroNum"] == "100番"
    assert "呼び出し中" in out["sCalled"]["heroBadge"]
    assert out["lastRenderer"]["calledUpTo"] == 100
    assert out["lastRenderer"]["myNumber"] == 100

    assert out["sPreStart"]["near20"] is False
    assert out["sPreStart"]["near5"] is False
    assert out["sPreStart"]["called"] is False
    assert out["sPreStart"]["heroHidden"] is True

    assert out["sFreeEntry"]["near20"] is False
    assert out["sFreeEntry"]["near5"] is False
    assert out["sFreeEntry"]["called"] is False
    assert out["sFreeEntry"]["heroHidden"] is True



