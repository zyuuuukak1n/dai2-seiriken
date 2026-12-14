/**
 * Pure schedule helpers for Asia/Tokyo date matching and timetable highlighting.
 * Works both in the browser (window.ScheduleHelper) and in Node.js (module.exports).
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.ScheduleHelper = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const WEEKDAYS_JA = ["日", "月", "火", "水", "木", "金", "土"];
  const POINT_ACTIVE_WINDOW_MIN = 5;
  const POST_SCREENING_NO_TICKET_NOTE = "※上映後は整理券なしの通常整列です";
  const POST_SCREENING_LOTTERY_NOTE =
    "※上映後のインチキくじは、当日分が残っている場合のみ開催されます";

  /**
   * Extract current date ("YYYY-MM-DD") and minutes since midnight (0..1439) in Asia/Tokyo.
   *
   * @param {Date} [date]
   * @returns {{ dateStr: string, minutes: number, timeLabel: string }}
   */
  function getTokyoNowParts(date) {
    const target = date instanceof Date ? date : new Date();
    const formatter = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Tokyo",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
    const parts = {};
    for (const p of formatter.formatToParts(target)) {
      parts[p.type] = p.value;
    }
    const rawHour = Number.parseInt(parts.hour || "0", 10);
    const hour = rawHour === 24 ? 0 : rawHour;
    const minute = Number.parseInt(parts.minute || "0", 10);
    return {
      dateStr: `${parts.year}-${parts.month}-${parts.day}`,
      minutes: hour * 60 + minute,
      timeLabel: `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`,
    };
  }

  /**
   * Format "YYYY-MM-DD" as "M/D(曜)" without local timezone drift.
   *
   * @param {string} dateStr
   * @returns {string}
   */
  function formatDateJa(dateStr) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateStr || "").trim());
    if (!m) return String(dateStr || "");
    const year = Number.parseInt(m[1], 10);
    const month = Number.parseInt(m[2], 10);
    const day = Number.parseInt(m[3], 10);
    const utcDate = new Date(Date.UTC(year, month - 1, day));
    const weekday = WEEKDAYS_JA[utcDate.getUTCDay()];
    return `${month}/${day}(${weekday})`;
  }

  /**
   * Format "YYYY-MM-DD" as "M/D（曜）" (full-width parentheses) for status messages.
   *
   * @param {string} dateStr
   * @returns {string}
   */
  function formatDateJaFullWidth(dateStr) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateStr || "").trim());
    if (!m) return String(dateStr || "");
    const year = Number.parseInt(m[1], 10);
    const month = Number.parseInt(m[2], 10);
    const day = Number.parseInt(m[3], 10);
    const utcDate = new Date(Date.UTC(year, month - 1, day));
    const weekday = WEEKDAYS_JA[utcDate.getUTCDay()];
    return `${month}/${day}（${weekday}）`;
  }

  /**
   * Find the earliest upcoming venue strictly after todayDateStr ("YYYY-MM-DD").
   *
   * @param {Array<{ city?: string, date?: string, venue?: string }>} venues
   * @param {string} todayDateStr
   */
  function findNextVenue(venues, todayDateStr) {
    const list = Array.isArray(venues) ? venues : [];
    const upcoming = list
      .filter((v) => v && typeof v.date === "string" && v.date > todayDateStr)
      .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
    if (upcoming.length === 0) return null;
    const next = upcoming[0];
    const dateLabel = formatDateJaFullWidth(next.date);
    const cityOrVenue = next.city || next.venue || "";
    return {
      date: next.date,
      city: next.city || "",
      venue: next.venue || "",
      dateLabel,
      displayLabel: `${dateLabel}${cityOrVenue}`,
    };
  }

  /**
   * Determine the day's schedule start time (minutes since midnight JST).
   * Prefers "会員先行くじ" start time, falling back to the earliest timetable item.
   *
   * @param {Array<{ items?: Array<[string, string]> }>} todayVenues
   * @returns {number | null}
   */
  function getVenueDayStartMin(todayVenues) {
    const list = Array.isArray(todayVenues) ? todayVenues : [];
    let memberEarlyMin = null;
    let earliestMin = null;
    for (const v of list) {
      const items = Array.isArray(v && v.items) ? v.items : [];
      for (const pair of items) {
        const time = Array.isArray(pair) ? String(pair[0] || "") : "";
        const label = Array.isArray(pair) ? String(pair[1] || "") : "";
        const parsed = parseScheduleTime(time);
        if (!parsed) continue;
        if (earliestMin === null || parsed.startMin < earliestMin) {
          earliestMin = parsed.startMin;
        }
        if (label.includes("会員先行くじ")) {
          if (memberEarlyMin === null || parsed.startMin < memberEarlyMin) {
            memberEarlyMin = parsed.startMin;
          }
        }
      }
    }
    return memberEarlyMin !== null ? memberEarlyMin : earliestMin;
  }

  /**
   * Determine whether official API data (updatedAt) is stale leftover data from a
   * previous day prior to today's schedule start (会員先行くじ start time) in Asia/Tokyo.
   *
   * A timestamp whose Asia/Tokyo date is strictly earlier than todayDateStr is guaranteed
   * to be both from a previous day (前日以前) and strictly earlier than today's schedule start.
   *
   * @param {string | null | undefined} updatedAtIso
   * @param {string | null | undefined} todayDateStr
   * @param {number | null | undefined} [dayStartMin]
   * @returns {boolean}
   */
  function isOfficialDataStaleForScheduleDay(updatedAtIso, todayDateStr, dayStartMin) {
    if (!updatedAtIso || !todayDateStr) return false;
    const parsedDate = new Date(updatedAtIso);
    if (Number.isNaN(parsedDate.getTime())) return false;
    const updatedTokyo = getTokyoNowParts(parsedDate);
    if (!updatedTokyo || !updatedTokyo.dateStr) return false;
    if (updatedTokyo.dateStr < todayDateStr) {
      return true;
    }
    // Same-day timestamps (even before dayStartMin) are treated as today's intentional updates
    void dayStartMin;
    return false;
  }

  /**
   * Parse "HH:MM" or "HH:MM-HH:MM" into minutes since midnight.
   *
   * @param {string} timeStr
   * @returns {{ startMin: number, endMin: number | null, isRange: boolean } | null}
   */
  function parseScheduleTime(timeStr) {
    const cleaned = String(timeStr || "").trim();
    const rangeMatch = /^(\d{1,2}):(\d{2})\s*[-–〜~]\s*(\d{1,2}):(\d{2})$/.exec(cleaned);
    if (rangeMatch) {
      const sh = Number.parseInt(rangeMatch[1], 10);
      const sm = Number.parseInt(rangeMatch[2], 10);
      const eh = Number.parseInt(rangeMatch[3], 10);
      const em = Number.parseInt(rangeMatch[4], 10);
      return {
        startMin: sh * 60 + sm,
        endMin: eh * 60 + em,
        isRange: true,
      };
    }
    const singleMatch = /^(\d{1,2}):(\d{2})$/.exec(cleaned);
    if (singleMatch) {
      const sh = Number.parseInt(singleMatch[1], 10);
      const sm = Number.parseInt(singleMatch[2], 10);
      return {
        startMin: sh * 60 + sm,
        endMin: null,
        isRange: false,
      };
    }
    return null;
  }

  /**
   * Classify each timetable row against current Tokyo minutes since midnight.
   * - If one or more items are currently ongoing, highlight all ongoing items as "active".
   * - Otherwise highlight the item(s) closest to nowMinutes as "nearest" (tie-breaker prefers upcoming).
   *
   * @param {Array<[string, string]>} items
   * @param {number} nowMinutes
   */
  function classifyScheduleItems(items, nowMinutes) {
    const list = Array.isArray(items) ? items : [];
    const evaluated = list.map((pair, index) => {
      const time = Array.isArray(pair) ? String(pair[0] || "") : "";
      const label = Array.isArray(pair) ? String(pair[1] || "") : "";
      const parsed = parseScheduleTime(time);

      if (!parsed) {
        return {
          index,
          time,
          label,
          startMin: null,
          endMin: null,
          isRange: false,
          isOngoing: false,
          isPast: false,
          isUpcoming: false,
          distance: Number.POSITIVE_INFINITY,
          highlight: "none",
          badgeText: "",
        };
      }

      const { startMin, endMin, isRange } = parsed;
      const activeEnd = isRange ? endMin : startMin + POINT_ACTIVE_WINDOW_MIN;
      const isOngoing = nowMinutes >= startMin && nowMinutes < activeEnd;
      const isPast = nowMinutes >= activeEnd;
      const isUpcoming = nowMinutes < startMin;

      let distance = 0;
      if (isUpcoming) {
        distance = startMin - nowMinutes;
      } else if (isPast) {
        distance = nowMinutes - (isRange ? endMin : startMin);
      }

      return {
        index,
        time,
        label,
        startMin,
        endMin,
        isRange,
        isOngoing,
        isPast,
        isUpcoming,
        distance,
        highlight: "none",
        badgeText: "",
      };
    });

    const hasOngoing = evaluated.some((item) => item.isOngoing);
    if (hasOngoing) {
      for (const item of evaluated) {
        if (item.isOngoing) {
          item.highlight = "active";
          item.badgeText = "進行中";
        }
      }
      return evaluated;
    }

    let bestDist = Number.POSITIVE_INFINITY;
    let bestIsUpcoming = false;
    for (const item of evaluated) {
      if (!Number.isFinite(item.distance)) continue;
      if (
        item.distance < bestDist ||
        (item.distance === bestDist && item.isUpcoming && !bestIsUpcoming)
      ) {
        bestDist = item.distance;
        bestIsUpcoming = item.isUpcoming;
      }
    }

    if (Number.isFinite(bestDist)) {
      for (const item of evaluated) {
        if (item.distance === bestDist && item.isUpcoming === bestIsUpcoming) {
          item.highlight = "nearest";
          item.badgeText = item.isUpcoming ? "次の予定" : "直近";
        }
      }
    }

    return evaluated;
  }

  /**
   * Split venues into today's venue(s) and all other dates.
   *
   * @param {Array<{ city: string, date: string, venue: string, items: Array<[string, string]> }>} venues
   * @param {string} todayDateStr "YYYY-MM-DD" in Asia/Tokyo
   */
  function partitionVenues(venues, todayDateStr) {
    const list = Array.isArray(venues) ? venues : [];
    const todayVenues = [];
    const otherVenues = [];
    for (const v of list) {
      if (v && v.date === todayDateStr) {
        todayVenues.push(v);
      } else if (v) {
        otherVenues.push(v);
      }
    }
    return { todayVenues, otherVenues };
  }

  /**
   * Format minutes since midnight (0..1439) as "HH:MM".
   *
   * @param {number} totalMinutes
   * @returns {string}
   */
  function formatMinutesHHMM(totalMinutes) {
    const clamped = Math.max(0, Math.floor(totalMinutes));
    const h = Math.floor(clamped / 60);
    const m = clamped % 60;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  }

  /**
   * Determine whether a timetable item label or slot object represents a post-screening
   * sales slot ("上映後物販").
   *
   * @param {{ label?: string } | string | null | undefined} slotOrLabel
   * @returns {boolean}
   */
  function isPostScreeningSlot(slotOrLabel) {
    const label =
      slotOrLabel && typeof slotOrLabel === "object"
        ? String(slotOrLabel.label || "")
        : String(slotOrLabel || "");
    return label.includes("上映後物販");
  }

  /**
   * Determine whether a timetable item label or slot object represents a member-early
   * lottery slot ("会員先行くじ").
   *
   * @param {{ label?: string } | string | null | undefined} slotOrLabel
   * @returns {boolean}
   */
  function isMemberEarlySlot(slotOrLabel) {
    const label =
      slotOrLabel && typeof slotOrLabel === "object"
        ? String(slotOrLabel.label || "")
        : String(slotOrLabel || "");
    return label.includes("会員先行くじ");
  }

  /**
   * Determine whether a timetable item label represents an operating window
   * for the given kind ("goods" | "lottery").
   * - "上映前物販・くじ": both goods and lottery (ticketed)
   * - "上映後物販": both goods and lottery (lottery runs only while same-day stock remains)
   * - "会員先行くじ": lottery pre-purchase window for premium members (non-ticketed; handled as member_early)
   *
   * @param {string} label
   * @param {"goods" | "lottery"} kind
   * @returns {boolean}
   */
  function itemAppliesToKind(label, kind) {
    const text = String(label || "");
    if (kind === "goods") {
      return text.includes("物販");
    }
    if (kind === "lottery") {
      return text.includes("会員先行くじ") || text.includes("くじ") || text.includes("上映後物販");
    }
    return false;
  }

  /**
   * Evaluate operating status for a kind ("goods" | "lottery") based on today's
   * venue schedule in Asia/Tokyo.
   *
   * @param {Array<{ city: string, date: string, venue: string, items: Array<[string, string]> }>} venues
   * @param {"goods" | "lottery"} kind
   * @param {{ dateStr: string, minutes: number } | Date} [nowOrParts]
   */
  function evaluateKindScheduleStatus(venues, kind, nowOrParts) {
    const nowParts =
      nowOrParts && typeof nowOrParts.dateStr === "string" && typeof nowOrParts.minutes === "number"
        ? nowOrParts
        : getTokyoNowParts(nowOrParts instanceof Date ? nowOrParts : new Date());

    const venueList = Array.isArray(venues) ? venues : [];
    if (venueList.length === 0) {
      return {
        linked: false,
        kind,
        status: "disabled",
        isActive: true,
        isPaused: false,
        isMemberEarly: false,
        isEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: false,
        todayDateStr: nowParts.dateStr,
        dayStartMin: null,
        venue: null,
        nextVenue: null,
        currentSlot: null,
        nextSlot: null,
        slots: [],
        pillLabel: "",
        summaryText: "",
        activeSlotText: "",
        slotNoteText: "",
      };
    }

    const { todayVenues } = partitionVenues(venueList, nowParts.dateStr);
    if (todayVenues.length === 0) {
      const nextVenue = findNextVenue(venueList, nowParts.dateStr);
      if (nextVenue) {
        return {
          linked: true,
          kind,
          status: "off_day",
          isActive: false,
          isPaused: true,
          isMemberEarly: false,
          isEndedForDay: false,
          isOffDay: true,
          isAllEnded: false,
          isBeforeStart: false,
          todayDateStr: nowParts.dateStr,
          dayStartMin: null,
          venue: null,
          nextVenue,
          currentSlot: null,
          nextSlot: null,
          slots: [],
          pillLabel: "休止中",
          summaryText: `休止中 — 次回は${nextVenue.displayLabel}`,
          activeSlotText: "",
          slotNoteText: "",
        };
      }
      return {
        linked: true,
        kind,
        status: "all_ended",
        isActive: false,
        isPaused: true,
        isMemberEarly: false,
        isEndedForDay: true,
        isOffDay: true,
        isAllEnded: true,
        isBeforeStart: false,
        todayDateStr: nowParts.dateStr,
        dayStartMin: null,
        venue: null,
        nextVenue: null,
        currentSlot: null,
        nextSlot: null,
        slots: [],
        pillLabel: "全公演終了",
        summaryText: "全公演が終了しました",
        activeSlotText: "",
        slotNoteText: "",
      };
    }

    const dayStartMin = getVenueDayStartMin(todayVenues);
    const slots = [];
    for (const v of todayVenues) {
      const items = Array.isArray(v.items) ? v.items : [];
      for (const pair of items) {
        const time = Array.isArray(pair) ? String(pair[0] || "") : "";
        const label = Array.isArray(pair) ? String(pair[1] || "") : "";
        if (!itemAppliesToKind(label, kind)) continue;
        const parsed = parseScheduleTime(time);
        if (!parsed || !parsed.isRange || parsed.endMin == null) continue;
        const startTime = formatMinutesHHMM(parsed.startMin);
        const endTime = formatMinutesHHMM(parsed.endMin);
        slots.push({
          time,
          label,
          startMin: parsed.startMin,
          endMin: parsed.endMin,
          startTime,
          endTime,
          rangeLabel: `${startTime}〜${endTime}`,
          isPostScreening: isPostScreeningSlot(label),
          isMemberEarly: isMemberEarlySlot(label),
          city: v.city || "",
          venue: v.venue || "",
        });
      }
    }

    slots.sort((a, b) => a.startMin - b.startMin || a.endMin - b.endMin);

    if (slots.length === 0) {
      return {
        linked: false,
        kind,
        status: "disabled",
        isActive: true,
        isPaused: false,
        isMemberEarly: false,
        isEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: false,
        todayDateStr: nowParts.dateStr,
        dayStartMin,
        venue: todayVenues[0],
        nextVenue: null,
        currentSlot: null,
        nextSlot: null,
        slots: [],
        pillLabel: "",
        summaryText: "",
        activeSlotText: "",
        slotNoteText: "",
      };
    }

    const nowMin = nowParts.minutes;
    const firstTicketSlot = slots.find((s) => !s.isMemberEarly) || slots[0];
    const isBeforeStart = nowMin < firstTicketSlot.startMin;
    const currentSlot = slots.find((s) => nowMin >= s.startMin && nowMin < s.endMin) || null;
    const nextSlot = slots.find((s) => s.startMin > nowMin) || null;

    if (currentSlot && kind === "lottery" && currentSlot.isMemberEarly) {
      const nextTicketSlot =
        slots.find((s) => s.startMin > nowMin && !s.isMemberEarly) || nextSlot;
      const summaryText = nextTicketSlot
        ? `メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は${nextTicketSlot.startTime}の${nextTicketSlot.label}から始まります`
        : "メンバーシップ プレミアムプラン会員先行くじを実施中です。整理券の運用は上映前物販・くじから始まります";
      return {
        linked: true,
        kind,
        status: "member_early",
        isActive: false,
        isPaused: true,
        isMemberEarly: true,
        isEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: true,
        todayDateStr: nowParts.dateStr,
        dayStartMin,
        venue: todayVenues[0],
        nextVenue: null,
        currentSlot,
        nextSlot: nextTicketSlot,
        slots,
        pillLabel: "会員先行中",
        summaryText,
        activeSlotText: "",
        slotNoteText: "",
      };
    }

    if (currentSlot) {
      const activeSlotText = `${currentSlot.label} ${currentSlot.rangeLabel}`;
      let slotNoteText = "";
      if (currentSlot.isPostScreening) {
        slotNoteText =
          kind === "lottery"
            ? `${POST_SCREENING_NO_TICKET_NOTE} / ${POST_SCREENING_LOTTERY_NOTE}`
            : POST_SCREENING_NO_TICKET_NOTE;
      }
      return {
        linked: true,
        kind,
        status: "active",
        isActive: true,
        isPaused: false,
        isMemberEarly: false,
        isEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: false,
        todayDateStr: nowParts.dateStr,
        dayStartMin,
        venue: todayVenues[0],
        nextVenue: null,
        currentSlot,
        nextSlot,
        slots,
        pillLabel: "",
        summaryText: activeSlotText,
        activeSlotText,
        slotNoteText,
      };
    }

    if (nextSlot) {
      return {
        linked: true,
        kind,
        status: "paused",
        isActive: false,
        isPaused: true,
        isMemberEarly: false,
        isEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart,
        todayDateStr: nowParts.dateStr,
        dayStartMin,
        venue: todayVenues[0],
        nextVenue: null,
        currentSlot: null,
        nextSlot,
        slots,
        pillLabel: isBeforeStart ? "開始前" : "休止中",
        summaryText: isBeforeStart
          ? `開始前 — 次は${nextSlot.startTime}〜 ${nextSlot.label}`
          : `休止中 — 次は${nextSlot.startTime}〜 ${nextSlot.label}`,
        activeSlotText: "",
        slotNoteText: "",
      };
    }

    return {
      linked: true,
      kind,
      status: "ended",
      isActive: false,
      isPaused: true,
      isMemberEarly: false,
      isEndedForDay: true,
      isOffDay: false,
      isAllEnded: false,
      isBeforeStart: false,
      todayDateStr: nowParts.dateStr,
      dayStartMin,
      venue: todayVenues[0],
      nextVenue: null,
      currentSlot: null,
      nextSlot: null,
      slots,
      pillLabel: "本日終了",
      summaryText: "本日の受付は終了しました",
      activeSlotText: "",
      slotNoteText: "",
    };
  }

  /**
   * Combine official API status flags with schedule status using schedule-first priority.
   * - Outside operating hours ("off_day", "all_ended", "paused" / before-start, "ended"),
   *   schedule status always takes priority and suppresses official flags
   *   (guidanceEnded / salesEnded / distributionEnded) so "休止中" / "本日終了" etc. are shown.
   * - On event days with stale previous-day official data, stale official flags are ignored
   *   and "開始前" (or "本日終了" if past today's last slot) is shown.
   * - Inside an active operating window (or when schedule is unlinked), official flags
   *   (salesEnded / guidanceEnded / distributionEnded) are displayed as usual.
   *
   * @param {{ salesEnded?: boolean, guidanceEnded?: boolean, distributionEnded?: boolean, updatedAt?: string } | null} kindData
   * @param {ReturnType<typeof evaluateKindScheduleStatus> | null} scheduleStatus
   * @param {{ stateUpdatedAt?: string | null }} [options]
   */
  function resolveKindDisplayMode(kindData, scheduleStatus, options) {
    const linked = Boolean(scheduleStatus && scheduleStatus.linked);
    const status = linked ? scheduleStatus.status : "disabled";

    // 1. Off-day or all events ended: suppress all official flags and queue metrics
    if (linked && (status === "off_day" || status === "all_ended")) {
      const isAllEnded = status === "all_ended";
      return {
        isSalesEnded: false,
        isFreeEntry: false,
        isAfterScreeningNoTicket: false,
        isDistributionEndedOnly: false,
        hasOfficialFlag: false,
        isSchedulePaused: true,
        isMemberEarly: false,
        isScheduleEndedForDay: isAllEnded,
        isOffDay: true,
        isAllEnded,
        isBeforeStart: false,
        isStaleOfficialData: false,
        pushDisabled: true,
        activeSlotText: "",
        slotNoteText: "",
        pauseSummaryText:
          scheduleStatus.summaryText || (isAllEnded ? "全公演が終了しました" : "休止中"),
        pausePillLabel: scheduleStatus.pillLabel || (isAllEnded ? "全公演終了" : "休止中"),
        nextVenue: scheduleStatus.nextVenue || null,
        nextSlot: null,
        currentSlot: null,
      };
    }

    // 2. Event day with stale previous-day official data
    const effectiveUpdatedAt =
      (kindData && kindData.updatedAt) || (options && options.stateUpdatedAt) || null;
    const isStaleOfficialData =
      linked &&
      isOfficialDataStaleForScheduleDay(
        effectiveUpdatedAt,
        scheduleStatus.todayDateStr,
        scheduleStatus.dayStartMin
      );

    // 2a. Member-early lottery window (non-ticketed pre-purchase for premium members):
    //     Suppress official flags, keep queue paused, and allow pre-registration for push.
    if (linked && status === "member_early") {
      return {
        isSalesEnded: false,
        isFreeEntry: false,
        isAfterScreeningNoTicket: false,
        isDistributionEndedOnly: false,
        hasOfficialFlag: false,
        isSchedulePaused: true,
        isMemberEarly: true,
        isScheduleEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: false,
        isStaleOfficialData: Boolean(isStaleOfficialData),
        pushDisabled: false,
        activeSlotText: "",
        slotNoteText: "",
        pauseSummaryText: scheduleStatus.summaryText,
        pausePillLabel: scheduleStatus.pillLabel || "会員先行中",
        nextVenue: null,
        nextSlot: scheduleStatus.nextSlot || null,
        currentSlot: scheduleStatus.currentSlot || null,
      };
    }

    if (isStaleOfficialData) {
      if (status === "ended") {
        return {
          isSalesEnded: false,
          isFreeEntry: false,
          isDistributionEndedOnly: false,
          hasOfficialFlag: false,
          isSchedulePaused: true,
          isMemberEarly: false,
          isScheduleEndedForDay: true,
          isOffDay: false,
          isAllEnded: false,
          isBeforeStart: false,
          isStaleOfficialData: true,
          pushDisabled: true,
          activeSlotText: "",
          slotNoteText: "",
          pauseSummaryText: scheduleStatus.summaryText || "本日の受付は終了しました",
          pausePillLabel: scheduleStatus.pillLabel || "本日終了",
          nextVenue: null,
          nextSlot: null,
          currentSlot: null,
        };
      }
      const nextSlot = status === "active" ? null : scheduleStatus.nextSlot || null;
      const pauseSummaryText = nextSlot
        ? `開始前 — 次は${nextSlot.startTime}〜 ${nextSlot.label}`
        : "開始前 — 本日の公式データ更新待ち";
      return {
        isSalesEnded: false,
        isFreeEntry: false,
        isAfterScreeningNoTicket: false,
        isDistributionEndedOnly: false,
        hasOfficialFlag: false,
        isSchedulePaused: true,
        isMemberEarly: false,
        isScheduleEndedForDay: false,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart: true,
        isStaleOfficialData: true,
        pushDisabled: true,
        activeSlotText: "",
        slotNoteText: "",
        pauseSummaryText,
        pausePillLabel: "開始前",
        nextVenue: null,
        nextSlot,
        currentSlot: null,
      };
    }

    // 3. Event day outside operating window (paused / before start / ended for day):
    //    Schedule always takes priority over official flags (guidanceEnded / salesEnded / distributionEnded).
    const schedulePaused = linked && status === "paused";
    const scheduleEnded = linked && status === "ended";
    if (schedulePaused || scheduleEnded) {
      const isScheduleEndedForDay = scheduleEnded;
      const isBeforeStart = schedulePaused && Boolean(scheduleStatus && scheduleStatus.isBeforeStart);
      // Mid-day pause allows pre-registration; before-start and ended-for-day disable push
      const pushDisabled = isScheduleEndedForDay || isBeforeStart;
      return {
        isSalesEnded: false,
        isFreeEntry: false,
        isAfterScreeningNoTicket: false,
        isDistributionEndedOnly: false,
        hasOfficialFlag: false,
        isSchedulePaused: true,
        isMemberEarly: false,
        isScheduleEndedForDay,
        isOffDay: false,
        isAllEnded: false,
        isBeforeStart,
        isStaleOfficialData: false,
        pushDisabled,
        activeSlotText: "",
        slotNoteText: "",
        pauseSummaryText:
          scheduleStatus.summaryText ||
          (isScheduleEndedForDay
            ? "本日の受付は終了しました"
            : isBeforeStart
              ? "開始前"
              : "休止中"),
        pausePillLabel:
          scheduleStatus.pillLabel ||
          (isScheduleEndedForDay ? "本日終了" : isBeforeStart ? "開始前" : "休止中"),
        nextVenue: null,
        nextSlot: isScheduleEndedForDay ? null : scheduleStatus.nextSlot || null,
        currentSlot: null,
      };
    }

    // 4. Inside an active operating window (or schedule unlinked): official flags apply normally
    const isSalesEnded = Boolean(kindData && kindData.salesEnded);
    const scheduleActive = linked && status === "active";
    const isAfterScreeningNoTicket =
      !isSalesEnded &&
      scheduleActive &&
      Boolean(scheduleStatus.currentSlot && scheduleStatus.currentSlot.isPostScreening);
    const isFreeEntry =
      !isSalesEnded &&
      (Boolean(kindData && kindData.guidanceEnded) || isAfterScreeningNoTicket);
    const isDistributionEndedOnly =
      !isSalesEnded && !isFreeEntry && Boolean(kindData && kindData.distributionEnded);
    const hasOfficialFlag =
      isSalesEnded || Boolean(kindData && kindData.guidanceEnded) || isDistributionEndedOnly;

    const activeSlotText =
      !isSalesEnded && scheduleActive ? scheduleStatus.activeSlotText || "" : "";
    const slotNoteText =
      !isSalesEnded && scheduleActive ? scheduleStatus.slotNoteText || "" : "";
    const pushDisabled = isSalesEnded || isFreeEntry;

    return {
      isSalesEnded,
      isFreeEntry,
      isAfterScreeningNoTicket,
      isDistributionEndedOnly,
      hasOfficialFlag,
      isSchedulePaused: false,
      isMemberEarly: false,
      isScheduleEndedForDay: false,
      isOffDay: false,
      isAllEnded: false,
      isBeforeStart: false,
      isStaleOfficialData: false,
      pushDisabled,
      activeSlotText,
      slotNoteText,
      pauseSummaryText: "",
      pausePillLabel: "",
      nextVenue: null,
      nextSlot: null,
      currentSlot: scheduleActive ? scheduleStatus.currentSlot || null : null,
    };
  }

  /**
   * Determine the short tab badge label from the resolved display mode and kind data.
   * Schedule non-operating states always take priority over official flags.
   *
   * @param {ReturnType<typeof resolveKindDisplayMode> | null} mode
   * @param {{ calledUpTo?: number } | null} kindData
   * @returns {string}
   */
  function getTabBadgeText(mode, kindData) {
    if (!kindData) return "--";
    if (mode && mode.isAllEnded) return "公演終了";
    if (mode && mode.isScheduleEndedForDay) return "本日終了";
    if (mode && mode.isMemberEarly) return "会員先行中";
    if (mode && mode.isBeforeStart) return "開始前";
    if (mode && mode.isSchedulePaused) return "休止中";
    if (mode && mode.isSalesEnded) return "販売終了";
    if (mode && mode.isFreeEntry) return "券なしOK";
    if (kindData.calledUpTo === 0) return "開始前";
    return `#${kindData.calledUpTo}`;
  }

  /**
   * Determine whether the stale-data warning banner should be suppressed because
   * the timetable indicates we are still before the day's first operating window
   * or on a non-event day (off_day / all_ended).
   *
   * Reuses evaluateKindScheduleStatus across both kinds ("lottery", "goods") so
   * the banner is suppressed only when all linked kinds are off-day or before start.
   *
   * @param {Array<{ city: string, date: string, venue: string, items: Array<[string, string]> }>} venues
   * @param {{ dateStr: string, minutes: number } | Date} [nowOrParts]
   * @returns {boolean}
   */
  function shouldSuppressStaleBanner(venues, nowOrParts) {
    const venueList = Array.isArray(venues) ? venues : [];
    if (venueList.length === 0) return false;
    const nowParts =
      nowOrParts && typeof nowOrParts.dateStr === "string" && typeof nowOrParts.minutes === "number"
        ? nowOrParts
        : getTokyoNowParts(nowOrParts instanceof Date ? nowOrParts : new Date());

    const statuses = ["lottery", "goods"].map((kind) =>
      evaluateKindScheduleStatus(venueList, kind, nowParts)
    );
    const linkedStatuses = statuses.filter((s) => s && s.linked);
    if (linkedStatuses.length === 0) return false;
    return linkedStatuses.every((s) => Boolean(s.isOffDay || s.isBeforeStart || s.isMemberEarly));
  }

  return {
    POST_SCREENING_NO_TICKET_NOTE,
    POST_SCREENING_LOTTERY_NOTE,
    getTokyoNowParts,
    formatDateJa,
    formatDateJaFullWidth,
    formatMinutesHHMM,
    parseScheduleTime,
    classifyScheduleItems,
    partitionVenues,
    findNextVenue,
    getVenueDayStartMin,
    isOfficialDataStaleForScheduleDay,
    isPostScreeningSlot,
    isMemberEarlySlot,
    itemAppliesToKind,
    evaluateKindScheduleStatus,
    resolveKindDisplayMode,
    getTabBadgeText,
    shouldSuppressStaleBanner,
  };
});
