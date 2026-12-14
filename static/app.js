/**
 * Main frontend logic for dai2-seiriken unofficial monitor PWA.
 * Works under subpath (e.g. /dai2-seiriken/) using relative URLs only.
 */

(function () {
  "use strict";

  const POLL_MS = 15000;
  const SCHEDULE_CHECK_MS = 60000;
  const STORAGE_KEY = "dai2_seiriken_prefs_v1";
  const OFFICIAL_PAGE_BASE_URL = "https://dai2group.jp/pages/seiriken";

  const KIND_LABELS = {
    lottery: "インチキくじ",
    goods: "グッズストア",
  };

  const state = {
    kind: "lottery",
    numbers: { lottery: null, goods: null },
    apiData: null,
    scheduleData: null,
    scheduleLoaded: false,
    scheduleRenderedDate: null,
    fetchError: false,
    vapidPublicKey: "",
    pushSupported: false,
    pushEnabledOnServer: false,
    subscribedKey: null, // `${kind}:${number}` when active
    swReg: null,
  };

  // DOM refs
  const el = {
    staleBanner: document.getElementById("stale-banner"),
    staleBannerText: document.getElementById("stale-banner-text"),
    tabLottery: document.getElementById("tab-lottery"),
    tabGoods: document.getElementById("tab-goods"),
    tabLotteryBadge: document.getElementById("tab-lottery-badge"),
    tabGoodsBadge: document.getElementById("tab-goods-badge"),
    numberInput: document.getElementById("ticket-number-input"),
    btnDec: document.getElementById("btn-dec"),
    btnInc: document.getElementById("btn-inc"),
    btnClear: document.getElementById("btn-clear"),
    statusCard: document.getElementById("status-card"),
    scheduleSlotBar: document.getElementById("schedule-slot-bar"),
    scheduleSlotText: document.getElementById("schedule-slot-text"),
    scheduleSlotNote: document.getElementById("schedule-slot-note"),
    statusNotice: document.getElementById("status-notice"),
    statusNoticeText: document.getElementById("status-notice-text"),
    calledHero: document.getElementById("called-hero"),
    calledHeroBadge: document.getElementById("called-hero-badge"),
    calledHeroNumber: document.getElementById("called-hero-number"),
    calledHeroSub: document.getElementById("called-hero-sub"),
    kpiGrid: document.getElementById("kpi-grid"),
    etaPanel: document.getElementById("eta-panel"),
    etaDisclaimer: document.getElementById("eta-disclaimer"),
    roundPill: document.getElementById("round-pill"),
    flagPill: document.getElementById("flag-pill"),
    updatedAtText: document.getElementById("updated-at-text"),
    calledValue: document.getElementById("called-up-to-value"),
    calledUnit: document.getElementById("called-up-to-unit"),
    remainingValue: document.getElementById("remaining-value"),
    remainingUnit: document.getElementById("remaining-unit"),
    etaValue: document.getElementById("eta-value"),
    speedBadge: document.getElementById("speed-badge"),
    queueCanvas: document.getElementById("queue-canvas"),
    canvasCaption: document.getElementById("canvas-caption"),
    gaugeLeft: document.getElementById("gauge-left-label"),
    gaugeMid: document.getElementById("gauge-mid-label"),
    gaugeRight: document.getElementById("gauge-right-label"),
    gaugeFill: document.getElementById("gauge-fill"),
    gaugeMarker: document.getElementById("gauge-marker"),
    gaugeBarRole: document.getElementById("gauge-bar-role"),
    btnShareCard: document.getElementById("btn-share-card"),
    pushStatusPill: document.getElementById("push-status-pill"),
    pushDescription: document.getElementById("push-description"),
    btnPushToggle: document.getElementById("btn-push-toggle"),
    btnPushLabel: document.getElementById("btn-push-label"),
    btnTestPush: document.getElementById("btn-test-push"),
    pushFeedback: document.getElementById("push-feedback"),
    iosPwaGuide: document.getElementById("ios-pwa-guide"),
    historyChart: document.getElementById("history-chart"),
    chartPointsCount: document.getElementById("chart-points-count"),
    scheduleNowMeta: document.getElementById("schedule-now-meta"),
    scheduleTodayContainer: document.getElementById("schedule-today-container"),
    scheduleOthersContainer: document.getElementById("schedule-others-container"),
    scheduleNotes: document.getElementById("schedule-notes"),
    scheduleSourceLink: document.getElementById("schedule-source-link"),
    officialModal: document.getElementById("official-link-modal"),
    officialModalDialog: document.getElementById("official-modal-dialog"),
    officialModalForm: document.getElementById("official-modal-form"),
    officialModalKindLottery: document.getElementById("official-modal-kind-lottery"),
    officialModalKindGoods: document.getElementById("official-modal-kind-goods"),
    officialModalNumber: document.getElementById("official-modal-number"),
    officialModalError: document.getElementById("official-modal-error"),
    officialModalCancel: document.getElementById("official-modal-cancel"),
    officialModalClose: document.getElementById("official-modal-close"),
    officialModalSubmit: document.getElementById("official-modal-submit"),
    toast: document.getElementById("toast"),
  };

  const officialModalState = {
    isOpen: false,
    kind: "lottery",
    numberTouched: false,
    triggerEl: null,
  };

  let queueRenderer = null;
  let toastTimer = null;

  function showToast(message) {
    el.toast.textContent = message;
    el.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.toast.classList.add("hidden");
    }, 2800);
  }

  function detectPlatform() {
    const ua = navigator.userAgent || "";
    const isIOS =
      /iPad|iPhone|iPod/.test(ua) ||
      (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (isIOS) return "ios";
    if (/Android/i.test(ua)) return "android";
    return "other";
  }

  function isStandalonePWA() {
    return (
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true
    );
  }

  function loadInitialPrefs() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      if (saved.kind === "goods" || saved.kind === "lottery") {
        state.kind = saved.kind;
      }
      if (saved.numbers && typeof saved.numbers === "object") {
        for (const k of ["lottery", "goods"]) {
          const n = parseTicketNumber(saved.numbers[k]);
          if (n !== null) state.numbers[k] = n;
        }
      }
      if (typeof saved.subscribedKey === "string") {
        state.subscribedKey = saved.subscribedKey;
      }
    } catch (_) {
      // Ignore malformed localStorage
    }

    // URL query ?k=lottery&n=176 takes priority (matches official page format)
    const params = new URLSearchParams(window.location.search);
    const qKind = params.get("k");
    if (qKind === "lottery" || qKind === "goods") {
      state.kind = qKind;
    }
    const qNum = parseTicketNumber(params.get("n"));
    if (qNum !== null) {
      state.numbers[state.kind] = qNum;
    }

    savePrefs();
  }

  function savePrefs() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          kind: state.kind,
          numbers: state.numbers,
          subscribedKey: state.subscribedKey,
        })
      );
    } catch (_) {
      // Ignore storage quota / private mode issues
    }
  }

  function syncUrlQuery() {
    try {
      const url = new URL(window.location.href);
      url.searchParams.set("k", state.kind);
      const num = state.numbers[state.kind];
      if (num != null) {
        url.searchParams.set("n", String(num));
      } else {
        url.searchParams.delete("n");
      }
      window.history.replaceState(null, "", url.toString());
    } catch (_) {
      // Ignore history API restrictions
    }
  }

  function isValidKind(kind) {
    return kind === "lottery" || kind === "goods";
  }

  function parseTicketNumber(raw) {
    if (raw === null || raw === undefined) return null;
    if (typeof raw === "number") {
      return Number.isInteger(raw) && raw >= 1 && raw <= 99999 ? raw : null;
    }
    const trimmed = String(raw).trim();
    if (!/^\d+$/.test(trimmed)) return null;
    const n = Number.parseInt(trimmed, 10);
    if (!Number.isSafeInteger(n) || n < 1 || n > 99999) return null;
    return n;
  }

  function buildOfficialPageUrl(kind, number) {
    const validNum = parseTicketNumber(number);
    if (!isValidKind(kind) || validNum === null) {
      return OFFICIAL_PAGE_BASE_URL;
    }
    const url = new URL(OFFICIAL_PAGE_BASE_URL);
    url.searchParams.set("k", kind);
    url.searchParams.set("n", String(validNum));
    return url.toString();
  }

  function getOfficialLinks() {
    return Array.from(
      document.querySelectorAll(
        'a[data-official-link], a[href^="https://dai2group.jp/pages/seiriken"]'
      )
    );
  }

  function syncOfficialLinks() {
    const href = buildOfficialPageUrl(state.kind, state.numbers[state.kind]);
    for (const link of getOfficialLinks()) {
      link.setAttribute("href", href);
    }
  }

  function formatJstTime(iso) {
    if (!iso) return "--:--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--:--";
    return d.toLocaleTimeString("ja-JP", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function formatRelativeAge(iso) {
    if (!iso) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (diffSec < 60) return `${diffSec}秒前`;
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `${mins}分前`;
    const hours = Math.floor(mins / 60);
    return `${hours}時間${mins % 60}分前`;
  }

  function computeWaitRangeText(estimate, remaining) {
    if (remaining <= 0) return "呼び出し中です！";
    if (!estimate) return "計測中";
    if (estimate.status !== "ok") {
      return estimate.reasonText || "計測中";
    }
    if (!estimate.rateLowPerMin || !estimate.rateHighPerMin) {
      return "計測中";
    }
    const minWait = Math.max(1, Math.floor(remaining / estimate.rateHighPerMin));
    let maxWait = Math.max(minWait, Math.ceil(remaining / estimate.rateLowPerMin));
    if (maxWait === minWait) maxWait = minWait + 1;
    return `あと約 ${minWait}〜${maxWait} 分`;
  }

  function getStatusFlagMeta(kindData, isCalled) {
    if (!kindData) return { label: "読み込み中", cls: "status-neutral" };
    if (kindData.salesEnded) return { label: "販売終了", cls: "status-ended" };
    if (kindData.guidanceEnded) return { label: "整理券なしで利用可", cls: "status-called" };
    if (isCalled) return { label: "呼び出し中！", cls: "status-called" };
    if (kindData.calledUpTo === 0) return { label: "呼出開始前", cls: "status-neutral" };
    if (kindData.distributionEnded) return { label: "配布終了（券は有効）", cls: "status-warn" };
    return { label: "呼び出し中", cls: "status-active" };
  }

  function updateAppBadge(remaining) {
    if (!("setAppBadge" in navigator)) return;
    try {
      if (typeof remaining === "number" && remaining > 0) {
        navigator.setAppBadge(remaining).catch(() => {});
      } else if ("clearAppBadge" in navigator) {
        navigator.clearAppBadge().catch(() => {});
      }
    } catch (_) {
      // Ignore badge failures
    }
  }

  function getCurrentTokyoNowParts() {
    const helper = window.ScheduleHelper;
    return helper ? helper.getTokyoNowParts(new Date()) : null;
  }

  function getKindDisplayMode(kind, kd, nowTokyo) {
    const helper = window.ScheduleHelper;
    const scheduleStatus =
      helper && state.scheduleData && Array.isArray(state.scheduleData.venues)
        ? helper.evaluateKindScheduleStatus(
            state.scheduleData.venues,
            kind,
            nowTokyo || helper.getTokyoNowParts(new Date())
          )
        : null;
    if (helper && typeof helper.resolveKindDisplayMode === "function") {
      return helper.resolveKindDisplayMode(kd, scheduleStatus, {
        stateUpdatedAt: state.apiData ? state.apiData.updatedAt : null,
      });
    }
    const isSalesEnded = Boolean(kd && kd.salesEnded);
    const isFreeEntry = !isSalesEnded && Boolean(kd && kd.guidanceEnded);
    const isDistributionEndedOnly = !isSalesEnded && !isFreeEntry && Boolean(kd && kd.distributionEnded);
    return {
      isSalesEnded,
      isFreeEntry,
      isAfterScreeningNoTicket: false,
      isDistributionEndedOnly,
      hasOfficialFlag: isSalesEnded || isFreeEntry || isDistributionEndedOnly,
      isSchedulePaused: false,
      isMemberEarly: false,
      isScheduleEndedForDay: false,
      isOffDay: false,
      isAllEnded: false,
      isBeforeStart: false,
      isStaleOfficialData: false,
      pushDisabled: isSalesEnded || isFreeEntry,
      activeSlotText: "",
      slotNoteText: "",
      pauseSummaryText: "",
      pausePillLabel: "",
      nextVenue: null,
      nextSlot: null,
      currentSlot: null,
    };
  }

  function renderUI() {
    document.body.dataset.kind = state.kind;

    const nowTokyo = getCurrentTokyoNowParts();

    // Tabs
    el.tabLottery.classList.toggle("active", state.kind === "lottery");
    el.tabLottery.setAttribute("aria-selected", String(state.kind === "lottery"));
    el.tabGoods.classList.toggle("active", state.kind === "goods");
    el.tabGoods.setAttribute("aria-selected", String(state.kind === "goods"));

    const myNumber = state.numbers[state.kind];
    if (document.activeElement !== el.numberInput) {
      el.numberInput.value = myNumber != null ? String(myNumber) : "";
    }

    syncOfficialLinks();

    const data = state.apiData;

    // Tab pills (wait until schedule.json resolves so stale off-day flags never flash)
    if (state.scheduleLoaded && data && data.ready && data.kinds) {
      for (const [k, badgeEl] of [
        ["lottery", el.tabLotteryBadge],
        ["goods", el.tabGoodsBadge],
      ]) {
        const kd = data.kinds[k];
        if (!kd) {
          badgeEl.textContent = "--";
          badgeEl.classList.remove("is-paused", "is-member-early");
          continue;
        }
        const tabMode = getKindDisplayMode(k, kd, nowTokyo);
        badgeEl.classList.toggle("is-paused", tabMode.isSchedulePaused && !tabMode.isMemberEarly);
        badgeEl.classList.toggle("is-member-early", Boolean(tabMode.isMemberEarly));
        const helper = window.ScheduleHelper;
        if (helper && typeof helper.getTabBadgeText === "function") {
          badgeEl.textContent = helper.getTabBadgeText(tabMode, kd);
        } else if (tabMode.isAllEnded) {
          badgeEl.textContent = "公演終了";
        } else if (tabMode.isScheduleEndedForDay) {
          badgeEl.textContent = "本日終了";
        } else if (tabMode.isMemberEarly) {
          badgeEl.textContent = "会員先行中";
        } else if (tabMode.isBeforeStart) {
          badgeEl.textContent = "開始前";
        } else if (tabMode.isSchedulePaused) {
          badgeEl.textContent = "休止中";
        } else if (tabMode.isSalesEnded) {
          badgeEl.textContent = "販売終了";
        } else if (tabMode.isFreeEntry) {
          badgeEl.textContent = "券なしOK";
        } else if (kd.calledUpTo === 0) {
          badgeEl.textContent = "開始前";
        } else {
          badgeEl.textContent = `#${kd.calledUpTo}`;
        }
      }
    }

    // Stale warning (suppress official-data stale warning before schedule start or on off-days)
    const scheduleHelper = window.ScheduleHelper;
    const suppressStaleBySchedule = Boolean(
      state.scheduleLoaded &&
        scheduleHelper &&
        typeof scheduleHelper.shouldSuppressStaleBanner === "function" &&
        state.scheduleData &&
        Array.isArray(state.scheduleData.venues) &&
        scheduleHelper.shouldSuppressStaleBanner(state.scheduleData.venues, nowTokyo)
    );
    const showApiStale = Boolean(state.scheduleLoaded && data && data.stale && !suppressStaleBySchedule);
    const showStale = state.fetchError || showApiStale;
    el.staleBanner.classList.toggle("hidden", !showStale);
    if (showStale) {
      el.staleBannerText.textContent = state.fetchError
        ? "サーバーへの接続に失敗しました。通信環境をご確認ください。"
        : data.staleReason || "最新データの取得に遅延が発生しています。";
    }

    // Refresh today's schedule highlight if loaded (even before /api/status resolves)
    if (state.scheduleData) {
      renderSchedule(nowTokyo);
    }

    if (!state.scheduleLoaded || !data || !data.ready || !data.kinds) {
      el.statusCard.classList.remove(
        "is-called",
        "is-near-20",
        "is-near-5",
        "is-free-entry",
        "is-schedule-paused"
      );
      if (el.calledHero) {
        el.calledHero.classList.add("hidden");
      }
      el.roundPill.classList.remove("hidden");
      el.roundPill.textContent = "第 -- 回";
      el.flagPill.textContent = "取得中";
      el.flagPill.className = "status-pill status-neutral";
      if (el.scheduleSlotBar) {
        el.scheduleSlotBar.classList.add("hidden");
        el.scheduleSlotBar.classList.remove("has-note");
      }
      if (el.scheduleSlotNote) {
        el.scheduleSlotNote.textContent = "";
        el.scheduleSlotNote.classList.add("hidden");
      }
      el.calledValue.textContent = "--";
      el.remainingValue.textContent = "--";
      el.etaValue.textContent = "データ取得中...";
      el.speedBadge.textContent = "進行速度: --";
      return;
    }

    const kd = data.kinds[state.kind];
    const calledUpTo = kd.calledUpTo;
    const mode = getKindDisplayMode(state.kind, kd, nowTokyo);
    const {
      isSalesEnded,
      isFreeEntry,
      isAfterScreeningNoTicket,
      isDistributionEndedOnly,
      isSchedulePaused,
      isMemberEarly,
      isScheduleEndedForDay,
      isOffDay,
      isAllEnded,
      isBeforeStart,
      isStaleOfficialData,
      activeSlotText,
      slotNoteText,
      pauseSummaryText,
      pausePillLabel,
      nextSlot,
    } = mode;
    const isNoFreshData = Boolean(data && data.stale_reason === "no_fresh_data");

    const isCalled =
      !isSalesEnded &&
      !isFreeEntry &&
      !isSchedulePaused &&
      myNumber != null &&
      calledUpTo > 0 &&
      myNumber <= calledUpTo;
    const remaining =
      !isSalesEnded && !isFreeEntry && !isSchedulePaused && myNumber != null
        ? Math.max(0, myNumber - calledUpTo)
        : null;
    const isNear5 =
      !isCalled &&
      !isSalesEnded &&
      !isFreeEntry &&
      !isSchedulePaused &&
      myNumber != null &&
      calledUpTo > 0 &&
      remaining != null &&
      remaining >= 1 &&
      remaining <= 5;
    const isNear20 =
      !isCalled &&
      !isNear5 &&
      !isSalesEnded &&
      !isFreeEntry &&
      !isSchedulePaused &&
      myNumber != null &&
      calledUpTo > 0 &&
      remaining != null &&
      remaining >= 6 &&
      remaining <= 20;

    el.statusCard.classList.toggle("is-called", isCalled);
    el.statusCard.classList.toggle("is-near-20", isNear20);
    el.statusCard.classList.toggle("is-near-5", isNear5);
    el.statusCard.classList.toggle("is-free-entry", isFreeEntry);
    el.statusCard.classList.toggle("is-schedule-paused", isSchedulePaused);

    if (el.calledHero) {
      if (isCalled) {
        el.calledHero.classList.remove("hidden");
        if (el.calledHeroBadge) {
          el.calledHeroBadge.textContent = `${KIND_LABELS[state.kind] || ""} 呼び出し中`.trim();
        }
        if (el.calledHeroNumber) {
          el.calledHeroNumber.textContent = `${myNumber}番`;
        }
        if (el.calledHeroSub) {
          el.calledHeroSub.textContent = `現在 ${calledUpTo}番まで呼出中・売場へ向かってください`;
        }
      } else {
        el.calledHero.classList.add("hidden");
      }
    }
    el.roundPill.classList.toggle("hidden", isOffDay || isStaleOfficialData);
    el.roundPill.textContent = `第 ${data.round} 回`;

    if (isAllEnded) {
      el.flagPill.textContent = pausePillLabel || "全公演終了";
      el.flagPill.className = "status-pill status-ended";
    } else if (isScheduleEndedForDay) {
      el.flagPill.textContent = pausePillLabel || "本日終了";
      el.flagPill.className = "status-pill status-ended";
    } else if (isMemberEarly) {
      el.flagPill.textContent = pausePillLabel || "会員先行中";
      el.flagPill.className = "status-pill status-warn";
    } else if (isBeforeStart) {
      el.flagPill.textContent = pausePillLabel || "開始前";
      el.flagPill.className = "status-pill status-paused";
    } else if (isSchedulePaused) {
      el.flagPill.textContent = pausePillLabel || "休止中";
      el.flagPill.className = "status-pill status-paused";
    } else if (isSalesEnded) {
      el.flagPill.textContent = "販売終了";
      el.flagPill.className = "status-pill status-ended";
    } else if (isFreeEntry) {
      el.flagPill.textContent = "整理券なしで利用可";
      el.flagPill.className = "status-pill status-called";
    } else {
      const flagMeta = getStatusFlagMeta(kd, isCalled);
      el.flagPill.textContent = flagMeta.label;
      el.flagPill.className = `status-pill ${flagMeta.cls}`;
    }

    const ageStr = formatRelativeAge(kd.updatedAt);
    el.updatedAtText.textContent = `公式更新 ${formatJstTime(kd.updatedAt)}${ageStr ? ` (${ageStr})` : ""}`;

    // Small active schedule slot indicator (and post-screening lottery note) when operating
    if (el.scheduleSlotBar && el.scheduleSlotText) {
      if (activeSlotText) {
        el.scheduleSlotText.textContent = activeSlotText;
        el.scheduleSlotBar.classList.remove("hidden");
        el.scheduleSlotBar.classList.toggle("has-note", Boolean(slotNoteText));
      } else {
        el.scheduleSlotText.textContent = "";
        el.scheduleSlotBar.classList.add("hidden");
        el.scheduleSlotBar.classList.remove("has-note");
      }
    }
    if (el.scheduleSlotNote) {
      if (slotNoteText) {
        el.scheduleSlotNote.textContent = slotNoteText;
        el.scheduleSlotNote.classList.remove("hidden");
      } else {
        el.scheduleSlotNote.textContent = "";
        el.scheduleSlotNote.classList.add("hidden");
      }
    }

    // Status notice banner (schedule non-operating states take priority over official flags)
    if (isSchedulePaused) {
      el.statusNoticeText.textContent =
        pauseSummaryText ||
        (isAllEnded
          ? "全公演が終了しました"
          : isScheduleEndedForDay
            ? "本日の受付は終了しました"
            : isBeforeStart
              ? "開始前"
              : "休止中");
      el.statusNotice.className =
        isAllEnded || isScheduleEndedForDay
          ? "status-notice status-notice-ended"
          : isMemberEarly
            ? "status-notice status-notice-warn"
            : "status-notice status-notice-paused";
    } else if (isSalesEnded) {
      el.statusNoticeText.textContent = "本日の販売は終了しました。";
      el.statusNotice.className = "status-notice status-notice-ended";
    } else if (isFreeEntry) {
      el.statusNoticeText.textContent = isAfterScreeningNoTicket
        ? "上映後は整理券なしの通常整列です。整理券なしでそのまま利用できます"
        : "整理券の配布・案内は終了しました。以降は整理券なしでそのまま利用できます";
      el.statusNotice.className = "status-notice status-notice-free";
    } else if (isDistributionEndedOnly) {
      el.statusNoticeText.textContent =
        "整理券の配布は終了しました。お持ちの券は引き続き順番にお呼びします";
      el.statusNotice.className = "status-notice status-notice-warn";
    } else {
      el.statusNotice.className = "status-notice hidden";
      el.statusNoticeText.textContent = "";
    }

    // Stop showing remaining count & wait time estimation when guidanceEnded, salesEnded, or schedulePaused
    const hideQueueMetrics = isFreeEntry || isSalesEnded || isSchedulePaused;
    el.kpiGrid.classList.toggle("hidden", hideQueueMetrics);
    el.etaPanel.classList.toggle("hidden", hideQueueMetrics);
    el.etaDisclaimer.classList.toggle("hidden", hideQueueMetrics);

    // Called up to
    if (isSchedulePaused) {
      el.calledValue.textContent = "--";
      el.calledValue.classList.remove("kpi-text-mode");
      el.calledUnit.textContent = "";
    } else if (calledUpTo === 0) {
      el.calledValue.textContent = "開始前";
      el.calledValue.classList.add("kpi-text-mode");
      el.calledUnit.textContent = "";
    } else {
      el.calledValue.textContent = String(calledUpTo);
      el.calledValue.classList.remove("kpi-text-mode");
      el.calledUnit.textContent = "番まで";
    }

    // Remaining
    if (isSchedulePaused || myNumber == null) {
      el.remainingValue.textContent = "--";
      el.remainingValue.classList.remove("kpi-text-mode");
      el.remainingUnit.textContent = "番";
    } else if (isCalled) {
      el.remainingValue.textContent = "呼出中!";
      el.remainingValue.classList.add("kpi-text-mode");
      el.remainingUnit.textContent = "";
    } else if (remaining != null) {
      el.remainingValue.textContent = String(remaining);
      el.remainingValue.classList.remove("kpi-text-mode");
      el.remainingUnit.textContent = "番";
    }

    // ETA & speed
    if (isSchedulePaused) {
      el.etaValue.textContent = pauseSummaryText || (isBeforeStart ? "開始前" : "休止中");
    } else if (isSalesEnded) {
      el.etaValue.textContent = "本日の販売は終了しました";
    } else if (isFreeEntry) {
      el.etaValue.textContent = isAfterScreeningNoTicket
        ? "整理券なしで入れます"
        : "整理券なしで利用できます";
    } else if (isNoFreshData) {
      el.etaValue.textContent = "情報が古い可能性があります";
    } else if (calledUpTo === 0) {
      el.etaValue.textContent = "呼出開始前です";
    } else if (myNumber == null) {
      el.etaValue.textContent = "番号を入力すると目安を表示";
    } else {
      el.etaValue.textContent = computeWaitRangeText(kd.estimate, myNumber - calledUpTo);
    }

    if (isSchedulePaused) {
      el.speedBadge.textContent = "進行速度: --";
    } else if (isNoFreshData) {
      el.speedBadge.textContent = "進行速度: --";
    } else if (kd.estimate && kd.estimate.status === "ok" && kd.estimate.ratePerMin) {
      el.speedBadge.textContent = `進行速度: 約 ${kd.estimate.ratePerMin.toFixed(1)} 番/分`;
    } else if (kd.estimate && kd.estimate.reasonText) {
      el.speedBadge.textContent = `進行速度: ${kd.estimate.reasonText}`;
    } else {
      el.speedBadge.textContent = "進行速度: 計測中";
    }

    // Distance gauge
    renderDistanceGauge(calledUpTo, myNumber, isCalled, mode);

    // Canvas caption
    if (el.canvasCaption) {
      if (isAllEnded) {
        el.canvasCaption.textContent = "※ 全公演の日程が終了しました";
      } else if (isOffDay) {
        el.canvasCaption.textContent =
          "※ 本日は開催予定がないため休止中です（次回開催時に列イメージを表示します）";
      } else if (isScheduleEndedForDay) {
        el.canvasCaption.textContent = "※ 本日のスケジュール上の受付は終了しました";
      } else if (isMemberEarly) {
        el.canvasCaption.textContent = nextSlot
          ? `※ 会員先行くじ実施中です（${nextSlot.startTime}〜の${nextSlot.label}から列イメージを表示します）`
          : "※ 会員先行くじ実施中です（整理券の運用開始後に列イメージを表示します）";
      } else if (isStaleOfficialData && !nextSlot) {
        el.canvasCaption.textContent =
          "※ 本日の公式データ更新前のため開始前として表示しています";
      } else if (isBeforeStart) {
        el.canvasCaption.textContent =
          "※ 現在は開始前です（開始時刻になると列イメージを表示します）";
      } else if (isSchedulePaused) {
        el.canvasCaption.textContent =
          "※ 現在は休止中です（次の開始時刻になると列イメージを表示します）";
      } else if (isFreeEntry) {
        el.canvasCaption.textContent =
          "※ イメージです（整理券なしでそのままご利用いただけます）";
      } else {
        el.canvasCaption.textContent =
          "※ 列の様子はイメージです（髪型・服装はランダム生成、緑色があなたです）";
      }
    }

    // Queue canvas
    if (queueRenderer) {
      const canvasPauseNotice = isMemberEarly
        ? nextSlot
          ? `会員先行中 — 整理券は${nextSlot.startTime}〜 ${nextSlot.label}`
          : "会員先行中"
        : pauseSummaryText;
      queueRenderer.updateState({
        kind: state.kind,
        calledUpTo,
        myNumber,
        salesEnded: isSalesEnded,
        guidanceEnded: isFreeEntry,
        schedulePaused: isSchedulePaused,
        scheduleEnded: isScheduleEndedForDay,
        scheduleAllEnded: isAllEnded,
        scheduleBeforeStart: isBeforeStart,
        scheduleMemberEarly: isMemberEarly,
        pauseNotice: canvasPauseNotice,
      });
    }

    // Chart (suppress stale/off-day points so previous event numbers are never shown)
    const chartHistory = isOffDay || isStaleOfficialData ? [] : kd.history || [];
    const chartEmptyMessage = getChartEmptyMessage(mode);
    renderHistoryChart(chartHistory, isOffDay || isStaleOfficialData ? null : myNumber, chartEmptyMessage);

    // App badge (clear when free-entry, ended, or paused)
    updateAppBadge(hideQueueMetrics ? 0 : remaining);

    // Push button UI
    renderPushUI(mode);
  }

  function renderDistanceGauge(calledUpTo, myNumber, isCalled, mode) {
    const {
      isSalesEnded,
      isFreeEntry,
      isSchedulePaused,
      isMemberEarly,
      isScheduleEndedForDay,
      isOffDay,
      isAllEnded,
      isBeforeStart,
      isStaleOfficialData,
      nextVenue,
      nextSlot,
    } = mode;

    if (isSchedulePaused) {
      if (isAllEnded) {
        el.gaugeLeft.textContent = "全公演終了";
        el.gaugeMid.textContent = "全公演が終了しました";
        el.gaugeRight.textContent = "お店（終了）";
      } else if (isOffDay) {
        el.gaugeLeft.textContent = "休止中";
        el.gaugeMid.textContent = nextVenue
          ? `次回は ${nextVenue.displayLabel}`
          : "現在休止中です";
        el.gaugeRight.textContent = "お店（休止中）";
      } else if (isScheduleEndedForDay) {
        el.gaugeLeft.textContent = "受付終了";
        el.gaugeMid.textContent = "本日の受付は終了しました";
        el.gaugeRight.textContent = "お店（終了）";
      } else if (isMemberEarly) {
        el.gaugeLeft.textContent = "会員先行中";
        el.gaugeMid.textContent = nextSlot
          ? `整理券は ${nextSlot.startTime}〜 ${nextSlot.label}`
          : "整理券の運用開始前です";
        el.gaugeRight.textContent = "お店（会員先行中）";
      } else if (isStaleOfficialData && !nextSlot) {
        el.gaugeLeft.textContent = "開始前";
        el.gaugeMid.textContent = "本日の公式データ更新待ち";
        el.gaugeRight.textContent = "お店（開始前）";
      } else if (isBeforeStart) {
        el.gaugeLeft.textContent = "開始前";
        el.gaugeMid.textContent = nextSlot
          ? `次は ${nextSlot.startTime}〜 ${nextSlot.label}`
          : "開始前です";
        el.gaugeRight.textContent = "お店（開始前）";
      } else {
        el.gaugeLeft.textContent = "休止中";
        el.gaugeMid.textContent = nextSlot
          ? `次は ${nextSlot.startTime}〜 ${nextSlot.label}`
          : "現在休止中です";
        el.gaugeRight.textContent = "お店（休止中）";
      }
      el.gaugeFill.style.width = "0%";
      el.gaugeMarker.style.left = "0%";
      el.gaugeBarRole.setAttribute("aria-valuenow", "0");
      return;
    }

    if (isSalesEnded) {
      el.gaugeLeft.textContent = "販売終了";
      el.gaugeMid.textContent = "本日の販売は終了しました";
      el.gaugeRight.textContent = "お店（終了）";
      el.gaugeFill.style.width = "0%";
      el.gaugeMarker.style.left = "0%";
      el.gaugeBarRole.setAttribute("aria-valuenow", "0");
      return;
    }

    if (isFreeEntry) {
      el.gaugeLeft.textContent = "整理券不要";
      el.gaugeMid.textContent = "整理券なしでそのまま利用できます";
      el.gaugeRight.textContent = "お店（営業中）";
      el.gaugeFill.style.width = "100%";
      el.gaugeMarker.style.left = "100%";
      el.gaugeBarRole.setAttribute("aria-valuenow", "100");
      return;
    }

    if (myNumber == null) {
      el.gaugeLeft.textContent = "番号未入力";
      el.gaugeMid.textContent = "番号を入力すると距離を表示";
      el.gaugeRight.textContent = calledUpTo > 0 ? `現在 ${calledUpTo}番` : "お店";
      el.gaugeFill.style.width = "0%";
      el.gaugeMarker.style.left = "0%";
      el.gaugeBarRole.setAttribute("aria-valuenow", "0");
      return;
    }

    if (isCalled) {
      el.gaugeLeft.textContent = `あなた #${myNumber}`;
      el.gaugeMid.textContent = "呼び出し中！お店へ向かってください";
      el.gaugeRight.textContent = `現在 #${calledUpTo}`;
      el.gaugeFill.style.width = "100%";
      el.gaugeMarker.style.left = "100%";
      el.gaugeBarRole.setAttribute("aria-valuenow", "100");
      return;
    }

    const remaining = Math.max(0, myNumber - calledUpTo);
    const pct = myNumber > 0 ? Math.max(4, Math.min(98, Math.round((calledUpTo / myNumber) * 100))) : 0;
    el.gaugeLeft.textContent = `あなた #${myNumber}`;
    el.gaugeMid.textContent = `あと ${remaining} 番（進行 ${pct}%）`;
    el.gaugeRight.textContent = calledUpTo > 0 ? `呼出 #${calledUpTo}` : "呼出開始前";
    el.gaugeFill.style.width = `${pct}%`;
    el.gaugeMarker.style.left = `${pct}%`;
    el.gaugeBarRole.setAttribute("aria-valuenow", String(pct));
  }

  function fitCanvasText(ctx, text, options) {
    const layoutHelper = window.ShareCardLayout;
    if (layoutHelper && typeof layoutHelper.fitTextToWidth === "function") {
      return layoutHelper.fitTextToWidth(ctx, text, options);
    }
    const opts = options || {};
    const str = String(text == null ? "" : text);
    const limit = Math.max(1, opts.maxWidth || 100);
    const weight = opts.weight === undefined ? "bold" : opts.weight;
    const minSize = opts.minSize || 6;
    let size = opts.baseSize || 12;
    let font = `${weight ? `${weight} ` : ""}${size}px sans-serif`;
    ctx.font = font;
    let width = ctx.measureText(str).width;
    while (width > limit && size > minSize) {
      size = Math.max(minSize, Math.round((size - 0.5) * 10) / 10);
      font = `${weight ? `${weight} ` : ""}${size}px sans-serif`;
      ctx.font = font;
      width = ctx.measureText(str).width;
    }
    return { text: str, fontSize: size, font, width };
  }

  function getChartEmptyMessage(mode) {
    if (!mode) return "推移データを収集中です...";
    if (mode.isAllEnded) return "全公演が終了しました";
    if (mode.isOffDay) return "現在は休止中です";
    if (mode.isMemberEarly) return "会員先行くじ実施中です";
    if (mode.isStaleOfficialData) {
      return mode.isScheduleEndedForDay ? "本日の受付は終了しました" : "現在は開始前です";
    }
    return "推移データを収集中です...";
  }

  function renderHistoryChart(history, myNumber, emptyMessage) {
    const canvas = el.historyChart;
    const ctx = canvas.getContext("2d");
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(280, Math.round(rect.width || 600));
    const h = Math.max(150, Math.round(rect.height || 170));
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    el.chartPointsCount.textContent = `${history.length}件の記録`;

    if (!history.length) {
      const emptyFit = fitCanvasText(ctx, emptyMessage || "推移データを収集中です...", {
        maxWidth: Math.max(120, w - 24),
        baseSize: 13,
        minSize: 8.5,
        weight: "600",
      });
      ctx.fillStyle = "#64748b";
      ctx.font = emptyFit.font;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(emptyFit.text, w / 2, h / 2);
      ctx.restore();
      return;
    }

    const times = history.map((p) => new Date(p.updatedAt).getTime());
    const values = history.map((p) => p.calledUpTo);

    let minT = Math.min(...times);
    let maxT = Math.max(...times);
    if (maxT - minT < 60000) {
      minT -= 60000;
      maxT += 60000;
    }

    let minV = Math.min(...values);
    let maxV = Math.max(...values);
    if (myNumber != null && myNumber >= minV && myNumber <= maxV + 40) {
      maxV = Math.max(maxV, myNumber);
    }
    if (maxV === minV) {
      minV = Math.max(0, minV - 10);
      maxV = maxV + 10;
    } else {
      const margin = Math.max(5, Math.ceil((maxV - minV) * 0.12));
      minV = Math.max(0, minV - margin);
      maxV = maxV + margin;
    }

    const yTickLabels = [];
    ctx.font = "11px sans-serif";
    let maxYTickW = 0;
    for (let i = 0; i <= 3; i++) {
      const ratio = i / 3;
      const valText = String(Math.round(maxV - (maxV - minV) * ratio));
      yTickLabels.push(valText);
      maxYTickW = Math.max(maxYTickW, ctx.measureText(valText).width);
    }

    const pad = {
      top: 18,
      right: 18,
      bottom: 28,
      left: Math.max(44, Math.min(72, Math.ceil(maxYTickW) + 12)),
    };
    const plotW = Math.max(100, w - pad.left - pad.right);
    const plotH = h - pad.top - pad.bottom;

    const toX = (t) => pad.left + ((t - minT) / (maxT - minT)) * plotW;
    const toY = (v) => pad.top + plotH - ((v - minV) / (maxV - minV)) * plotH;

    // Grid lines
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#64748b";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 3; i++) {
      const ratio = i / 3;
      const y = pad.top + plotH * ratio;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      const tickFit = fitCanvasText(ctx, yTickLabels[i], {
        maxWidth: Math.max(20, pad.left - 10),
        baseSize: 11,
        minSize: 7.5,
        weight: "",
      });
      ctx.font = tickFit.font;
      ctx.fillText(tickFit.text, pad.left - 6, y);
    }

    // Time axis labels
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    const labelCount = Math.min(4, Math.max(2, Math.floor(plotW / 86)));
    const maxTimeLabelW = Math.max(32, plotW / labelCount - 6);
    for (let i = 0; i < labelCount; i++) {
      const t = minT + ((maxT - minT) * i) / (labelCount - 1);
      const x = toX(t);
      const d = new Date(t);
      const label = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
      const timeFit = fitCanvasText(ctx, label, {
        maxWidth: maxTimeLabelW,
        baseSize: 11,
        minSize: 7.5,
        weight: "",
      });
      const halfW = timeFit.width / 2;
      const drawX = Math.max(halfW + 4, Math.min(w - halfW - 4, x));
      ctx.font = timeFit.font;
      ctx.fillText(timeFit.text, drawX, h - 8);
    }

    // User ticket reference line if inside chart range
    if (myNumber != null && myNumber >= minV && myNumber <= maxV) {
      const myY = toY(myNumber);
      ctx.save();
      ctx.strokeStyle = "#10b981";
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(pad.left, myY);
      ctx.lineTo(w - pad.right, myY);
      ctx.stroke();
      const refFit = fitCanvasText(ctx, `あなた #${myNumber}`, {
        maxWidth: Math.max(40, plotW - 6),
        baseSize: 10,
        minSize: 7,
        weight: "bold",
      });
      ctx.fillStyle = "#059669";
      ctx.font = refFit.font;
      ctx.textAlign = "right";
      const refLabelY = myY - 4 < pad.top + 8 ? myY + 12 : myY - 4;
      ctx.fillText(refFit.text, w - pad.right - 2, refLabelY);
      ctx.restore();
    }

    const accent = state.kind === "goods" ? "#4f46e5" : "#d97706";
    const areaFill = state.kind === "goods" ? "rgba(79, 70, 229, 0.12)" : "rgba(217, 119, 6, 0.14)";

    // Area fill
    if (history.length >= 2) {
      ctx.beginPath();
      ctx.moveTo(toX(times[0]), pad.top + plotH);
      for (let i = 0; i < history.length; i++) {
        ctx.lineTo(toX(times[i]), toY(values[i]));
      }
      ctx.lineTo(toX(times[times.length - 1]), pad.top + plotH);
      ctx.closePath();
      ctx.fillStyle = areaFill;
      ctx.fill();
    }

    // Line
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2.4;
    ctx.lineJoin = "round";
    ctx.beginPath();
    for (let i = 0; i < history.length; i++) {
      const x = toX(times[i]);
      const y = toY(values[i]);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    // Latest point dot
    const lastX = toX(times[times.length - 1]);
    const lastY = toY(values[values.length - 1]);
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(lastX, lastY, 4.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2.5;
    ctx.stroke();

    ctx.restore();
  }

  // --- Share Card PNG Generator ---

  async function shareOrDownloadCard() {
    const data = state.apiData;
    const kd = data && data.ready && data.kinds ? data.kinds[state.kind] : null;
    const myNumber = state.numbers[state.kind];
    const calledUpTo = kd ? kd.calledUpTo : 0;
    const mode = getKindDisplayMode(state.kind, kd, getCurrentTokyoNowParts());
    const {
      isSalesEnded,
      isFreeEntry,
      isAfterScreeningNoTicket,
      isSchedulePaused,
      isMemberEarly,
      isScheduleEndedForDay,
      isOffDay,
      isAllEnded,
      isBeforeStart,
      isStaleOfficialData,
      pauseSummaryText,
    } = mode;
    const isNoFreshData = Boolean(data && data.stale_reason === "no_fresh_data");
    const remaining = myNumber != null ? Math.max(0, myNumber - calledUpTo) : null;
    const isCalled =
      !isSalesEnded &&
      !isFreeEntry &&
      !isSchedulePaused &&
      myNumber != null &&
      calledUpTo > 0 &&
      myNumber <= calledUpTo;

    const card = document.createElement("canvas");
    card.width = 1200;
    card.height = 630;
    const ctx = card.getContext("2d");

    const isGoods = state.kind === "goods";
    const accent = isGoods ? "#4f46e5" : "#d97706";
    const softBg = isGoods ? "#eef2ff" : "#fffbeb";

    // Card background
    ctx.fillStyle = "#f8fafc";
    ctx.fillRect(0, 0, 1200, 630);

    // Top accent bar
    ctx.fillStyle = accent;
    ctx.fillRect(0, 0, 1200, 14);

    // Compute text strings and overflow-safe layout via measureText
    const roundText =
      !isOffDay && !isStaleOfficialData && data && data.round != null ? `第${data.round}回 / ` : "";
    const metaLabel = `${roundText}${kd ? formatJstTime(kd.updatedAt) : ""}`;

    let headline = "整理券モニター";
    if (isAllEnded) {
      headline = "全公演が終了しました";
    } else if (isScheduleEndedForDay) {
      headline = "本日の受付は終了しました";
    } else if (isMemberEarly) {
      headline = "会員先行くじ実施中";
    } else if (isBeforeStart) {
      headline = "開始前";
    } else if (isSchedulePaused) {
      headline = "現在休止中";
    } else if (isSalesEnded) {
      headline = "本日の販売は終了しました";
    } else if (isFreeEntry) {
      headline = "整理券なしで利用できます";
    } else if (isCalled) {
      headline = `呼び出し中！（#${myNumber}）`;
    } else if (remaining != null) {
      headline = `あと ${remaining} 番！`;
    } else if (calledUpTo > 0) {
      headline = `現在 ${calledUpTo} 番まで呼出中`;
    }

    let statsLine = "";
    if (isSchedulePaused) {
      statsLine = pauseSummaryText || (isBeforeStart ? "開始前" : "現在休止中です");
    } else if (isSalesEnded) {
      statsLine = "本日の販売は終了しました";
    } else if (isFreeEntry) {
      statsLine = isAfterScreeningNoTicket
        ? "上映後は整理券なしの通常整列です　｜　そのまま利用できます"
        : "整理券の配布・案内は終了しました　｜　そのまま利用できます";
    } else {
      const etaStr = isNoFreshData
        ? "情報が古い可能性があります"
        : myNumber != null && kd
          ? computeWaitRangeText(kd.estimate, myNumber - calledUpTo)
          : "待ち時間目安を表示";
      const myNumStr = myNumber != null ? `あなたの番号: #${myNumber}　｜　` : "";
      statsLine = `${myNumStr}現在呼出: ${calledUpTo}番まで　｜　${etaStr}`;
    }

    const layoutHelper = window.ShareCardLayout;
    const textLayout =
      layoutHelper && typeof layoutHelper.computeShareCardTextLayout === "function"
        ? layoutHelper.computeShareCardTextLayout(ctx, {
            cardWidth: card.width,
            unofficialLabel: "非公式ファンメイド",
            kindLabel: KIND_LABELS[state.kind],
            metaLabel,
            headline,
            statsText: statsLine,
            footerDisclaimer:
              "※ 列の様子はイメージです / 推定は目安であり保証するものではありません",
            footerUrl: "zyuuuukak1n.dev/dai2-seiriken/",
          })
        : null;

    // Header pill + title
    ctx.save();
    ctx.textBaseline = "middle";
    if (textLayout) {
      const up = textLayout.unofficialPill;
      ctx.fillStyle = "#e2e8f0";
      drawRoundRect(ctx, up.x, up.y, up.width, up.height, up.radius);
      ctx.fill();
      ctx.fillStyle = "#334155";
      ctx.font = up.font;
      ctx.textAlign = "center";
      ctx.fillText(up.text, up.centerX, up.centerY);

      const kp = textLayout.kindPill;
      ctx.fillStyle = accent;
      drawRoundRect(ctx, kp.x, kp.y, kp.width, kp.height, kp.radius);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.font = kp.font;
      ctx.textAlign = "center";
      ctx.fillText(kp.text, kp.centerX, kp.centerY);

      const mt = textLayout.metaText;
      ctx.textAlign = "right";
      ctx.fillStyle = "#64748b";
      ctx.font = mt.font;
      ctx.fillText(mt.text, mt.x, mt.y);

      // Headline big callout ("あと○番！" or "呼び出し中！")
      const hl = textLayout.headline;
      ctx.textAlign = "left";
      ctx.fillStyle = "#0f172a";
      ctx.font = hl.font;
      ctx.fillText(hl.text, hl.x, hl.y);

      // Sub stats box
      const sb = textLayout.statsBox;
      const st = textLayout.statsText;
      ctx.fillStyle = softBg;
      drawRoundRect(ctx, sb.x, sb.y, sb.width, sb.height, sb.radius);
      ctx.fill();
      ctx.fillStyle = "#1e293b";
      ctx.font = st.font;
      ctx.fillText(st.text, st.x, st.y);
    } else {
      ctx.fillStyle = "#e2e8f0";
      drawRoundRect(ctx, 48, 42, 196, 36, 18);
      ctx.fill();
      ctx.fillStyle = "#334155";
      ctx.font = "bold 20px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("非公式ファンメイド", 146, 60);

      ctx.fillStyle = accent;
      drawRoundRect(ctx, 258, 42, 184, 36, 18);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.fillText(KIND_LABELS[state.kind], 350, 60);

      ctx.textAlign = "right";
      ctx.fillStyle = "#64748b";
      ctx.font = "600 22px sans-serif";
      ctx.fillText(metaLabel, 1152, 60);

      const hlFit = fitCanvasText(ctx, headline, { maxWidth: 1104, baseSize: 72, minSize: 24, weight: "900" });
      ctx.textAlign = "left";
      ctx.fillStyle = "#0f172a";
      ctx.font = hlFit.font;
      ctx.fillText(hlFit.text, 48, 142);

      ctx.fillStyle = softBg;
      drawRoundRect(ctx, 48, 196, 1104, 80, 16);
      ctx.fill();
      const stFit = fitCanvasText(ctx, statsLine, { maxWidth: 1048, baseSize: 28, minSize: 13, weight: "bold" });
      ctx.fillStyle = "#1e293b";
      ctx.font = stFit.font;
      ctx.fillText(stFit.text, 76, 236);
    }
    ctx.restore();

    // Embed queue canvas illustration preserving exact aspect ratio (no vertical squashing)
    const slot = layoutHelper
      ? layoutHelper.DEFAULT_SLOT
      : { x: 48, y: 298, width: 1104, height: 260, radius: 18 };

    let sourceCanvas = el.queueCanvas;
    if (queueRenderer && typeof queueRenderer.createExportCanvas === "function") {
      const exportSize = layoutHelper
        ? layoutHelper.computeExportCanvasSize(slot, 224)
        : { width: Math.round(224 * (slot.width / slot.height)), height: 224 };
      sourceCanvas = queueRenderer.createExportCanvas(exportSize.width, exportSize.height, 2);
    }

    const srcW = sourceCanvas.width || 1104;
    const srcH = sourceCanvas.height || 260;
    const cardLayout = layoutHelper
      ? layoutHelper.computeShareCardLayout(srcW, srcH, card.width, card.height)
      : {
          canvasFrame: slot,
          canvasDrawRect: {
            x: slot.x,
            y: slot.y,
            width: slot.width,
            height: slot.height,
          },
        };
    const frame = cardLayout.canvasFrame;
    const drawRect = cardLayout.canvasDrawRect;

    ctx.save();
    drawRoundRect(ctx, frame.x, frame.y, frame.width, frame.height, frame.radius || 18);
    ctx.clip();
    ctx.fillStyle = softBg;
    ctx.fillRect(frame.x, frame.y, frame.width, frame.height);
    ctx.drawImage(sourceCanvas, drawRect.x, drawRect.y, drawRect.width, drawRect.height);
    ctx.restore();
    ctx.strokeStyle = "#cbd5e1";
    ctx.lineWidth = 2;
    drawRoundRect(ctx, frame.x, frame.y, frame.width, frame.height, frame.radius || 18);
    ctx.stroke();

    // Footer disclaimer
    ctx.save();
    ctx.fillStyle = "#64748b";
    ctx.textBaseline = "middle";
    if (textLayout) {
      const fd = textLayout.footerDisclaimer;
      ctx.font = fd.font;
      ctx.textAlign = "left";
      ctx.fillText(fd.text, fd.x, fd.y);

      const fu = textLayout.footerUrl;
      ctx.font = fu.font;
      ctx.textAlign = "right";
      ctx.fillText(fu.text, fu.x, fu.y);
    } else {
      ctx.font = "600 19px sans-serif";
      ctx.textAlign = "left";
      ctx.fillText("※ 列の様子はイメージです / 推定は目安であり保証するものではありません", 48, 594);
      ctx.textAlign = "right";
      ctx.fillText("zyuuuukak1n.dev/dai2-seiriken/", 1152, 594);
    }
    ctx.restore();

    const blob = await new Promise((resolve) => card.toBlob(resolve, "image/png"));
    if (!blob) {
      showToast("画像の生成に失敗しました");
      return;
    }

    const fileName = `dai2-seiriken-${state.kind}-${myNumber || "status"}.png`;
    const file = new File([blob], fileName, { type: "image/png" });

    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      try {
        await navigator.share({
          files: [file],
          title: "先行上映会 整理券モニター（非公式）",
          text: `${KIND_LABELS[state.kind]} ${headline}`,
        });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }

    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    showToast("共有カード画像を保存しました");
  }

  function drawRoundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  // --- Web Push Subscription ---

  function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const rawData = window.atob(base64);
    const output = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; i++) {
      output[i] = rawData.charCodeAt(i);
    }
    return output;
  }

  function setPushFeedback(message, type) {
    if (!message) {
      el.pushFeedback.classList.add("hidden");
      return;
    }
    el.pushFeedback.textContent = message;
    el.pushFeedback.className = `push-feedback ${type === "error" ? "is-error" : type === "ok" ? "is-ok" : ""}`;
  }

  function renderPushUI(modeOverride) {
    const platform = detectPlatform();
    const standalone = isStandalonePWA();
    const myNumber = state.numbers[state.kind];
    const currentKey = myNumber != null ? `${state.kind}:${myNumber}` : null;
    const isSubscribedForCurrent = currentKey != null && state.subscribedKey === currentKey;
    const kd =
      state.apiData && state.apiData.ready && state.apiData.kinds
        ? state.apiData.kinds[state.kind]
        : null;
    const mode = modeOverride || getKindDisplayMode(state.kind, kd, getCurrentTokyoNowParts());
    const {
      isSalesEnded,
      isFreeEntry,
      isAfterScreeningNoTicket,
      isSchedulePaused,
      isMemberEarly,
      isScheduleEndedForDay,
      isOffDay,
      isAllEnded,
      isBeforeStart,
      isStaleOfficialData,
      pushDisabled,
      nextVenue,
      nextSlot,
    } = mode;

    if (isAllEnded) {
      el.pushDescription.textContent =
        "全公演の日程が終了しているため、通知登録はできません。";
    } else if (isOffDay) {
      el.pushDescription.textContent = nextVenue
        ? `本日は開催予定がないため休止中です（次回は${nextVenue.displayLabel}）。開催日の受付開始後に通知登録できます。`
        : "本日は開催予定がないため休止中です。開催日の受付開始後に通知登録できます。";
    } else if (isMemberEarly) {
      const nextText = nextSlot ? `${nextSlot.startTime}〜の${nextSlot.label}` : "整理券の運用開始";
      el.pushDescription.textContent =
        `現在は会員先行くじを実施中です。事前に登録しておくと、${nextText}後に呼び出しが進んだタイミングで節目通知（あと50・20・5番・呼出時）を受け取れます。`;
    } else if (isBeforeStart) {
      if (isStaleOfficialData && !nextSlot) {
        el.pushDescription.textContent =
          "本日の公式データがまだ更新されていないため、開始前として通知登録を無効にしています。更新後に登録できます。";
      } else if (nextSlot) {
        el.pushDescription.textContent = `現在は開始前です（次は${nextSlot.startTime}〜 ${nextSlot.label}）。開始後に通知登録できます。`;
      } else {
        el.pushDescription.textContent =
          "現在は開始前のため、通知登録はできません。開始後に登録できます。";
      }
    } else if (isScheduleEndedForDay) {
      el.pushDescription.textContent =
        "本日のスケジュール上の受付は終了しているため、新規の通知登録は停止しています。";
    } else if (isSchedulePaused) {
      const nextText = nextSlot ? `次は${nextSlot.startTime}〜 ${nextSlot.label}` : "次の開始時刻";
      el.pushDescription.textContent =
        `現在は休止中です（${nextText}）。事前に登録しておくと、開始後に呼び出しが進んだタイミングで節目通知（あと50・20・5番・呼出時）を受け取れます。`;
    } else if (isSalesEnded) {
      el.pushDescription.textContent =
        "本日の販売は終了しているため、新規の通知登録はできません。";
    } else if (isFreeEntry) {
      el.pushDescription.textContent = isAfterScreeningNoTicket
        ? "上映後は整理券なしの通常整列のため、通知登録は不要です。"
        : "整理券の配布・案内は終了しており、整理券なしで利用できるため通知登録は不要です。";
    } else if (platform === "android") {
      el.pushDescription.textContent =
        "Androidでは呼び出し番号が変わるたびに通知を静かに更新し、あと50・20・5番・呼出時だけ音とバイブでお知らせします。";
    } else {
      el.pushDescription.textContent =
        "あと50番・20番・5番・呼び出し時の節目のみ通知します（回次変更・案内終了・販売終了で通知後に自動解除）。";
    }

    const needsIosHomeScreen = platform === "ios" && !standalone;
    el.iosPwaGuide.classList.toggle("hidden", !needsIosHomeScreen);

    if (isAllEnded) {
      el.pushStatusPill.textContent = "全公演終了";
      el.pushStatusPill.className = "status-pill status-ended";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "全公演が終了しました";
    } else if (isOffDay) {
      el.pushStatusPill.textContent = "休止中";
      el.pushStatusPill.className = "status-pill status-paused";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "休止中（通知登録は無効）";
    } else if (isBeforeStart) {
      el.pushStatusPill.textContent = "開始前";
      el.pushStatusPill.className = "status-pill status-paused";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "開始前のため通知登録できません";
    } else if (isScheduleEndedForDay && !isSubscribedForCurrent) {
      el.pushStatusPill.textContent = "本日終了";
      el.pushStatusPill.className = "status-pill status-ended";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "本日の受付は終了しました";
    } else if (!isSchedulePaused && isSalesEnded) {
      el.pushStatusPill.textContent = "販売終了";
      el.pushStatusPill.className = "status-pill status-ended";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "本日の販売は終了しました";
    } else if (!isSchedulePaused && isFreeEntry) {
      el.pushStatusPill.textContent = "登録不要";
      el.pushStatusPill.className = "status-pill status-called";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = true;
      el.btnPushLabel.textContent = "整理券なしで利用可能（通知不要）";
    } else if (isSubscribedForCurrent) {
      el.pushStatusPill.textContent = isSchedulePaused && !isScheduleEndedForDay ? "開始待ち ON" : "ON";
      el.pushStatusPill.className = "status-pill status-called";
      el.btnPushToggle.classList.add("is-subscribed");
      el.btnPushToggle.disabled = false;
      el.btnPushLabel.textContent = `${KIND_LABELS[state.kind]} #${myNumber} の通知を解除する`;
    } else if (isSchedulePaused) {
      el.pushStatusPill.textContent = state.subscribedKey
        ? "別番号でON"
        : isMemberEarly
          ? "会員先行中（予約可）"
          : "休止中（予約可）";
      el.pushStatusPill.className = isMemberEarly
        ? "status-pill status-warn"
        : "status-pill status-paused";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = false;
      const startPrefix = nextSlot ? `${nextSlot.startTime}〜 ` : "";
      el.btnPushLabel.textContent =
        myNumber != null
          ? `${startPrefix}開始後に通知を受け取る（#${myNumber}）`
          : "番号を入力して開始後に通知を受け取る";
    } else {
      el.pushStatusPill.textContent = state.subscribedKey ? "別番号でON" : "OFF";
      el.pushStatusPill.className = "status-pill status-neutral";
      el.btnPushToggle.classList.remove("is-subscribed");
      el.btnPushToggle.disabled = false;
      el.btnPushLabel.textContent =
        myNumber != null
          ? `${KIND_LABELS[state.kind]} #${myNumber} の通知をONにする`
          : "番号を入力して通知をONにする";
    }

    if (el.btnTestPush) {
      const canTestPush =
        Boolean(state.subscribedKey) && state.pushEnabledOnServer && !pushDisabled;
      el.btnTestPush.classList.toggle("hidden", !canTestPush);
    }
  }

  async function initPushSupport() {
    state.pushSupported =
      "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

    try {
      const resp = await fetch("./api/vapid-public-key", { cache: "no-store" });
      if (resp.ok) {
        const body = await resp.json();
        state.pushEnabledOnServer = Boolean(body.enabled && body.publicKey);
        state.vapidPublicKey = body.publicKey || "";
      }
    } catch (_) {
      // Non-fatal
    }

    if ("serviceWorker" in navigator) {
      try {
        state.swReg = await navigator.serviceWorker.register("./sw.js", {
          scope: "./",
          updateViaCache: "none",
        });
        const existingSub = await state.swReg.pushManager.getSubscription();
        if (!existingSub) {
          state.subscribedKey = null;
          savePrefs();
        }
      } catch (err) {
        console.warn("ServiceWorker registration failed:", err);
      }
    }

    renderPushUI();
  }

  async function handlePushToggle() {
    setPushFeedback("", "");
    const platform = detectPlatform();

    if (platform === "ios" && !isStandalonePWA()) {
      el.iosPwaGuide.classList.remove("hidden");
      setPushFeedback(
        "iPhone / iPad ではSafariのまま通知できません。下の案内どおり「ホーム画面に追加」してから開いてください。",
        "error"
      );
      return;
    }

    if (!state.pushSupported || !state.swReg) {
      setPushFeedback("このブラウザはWeb Push通知に対応していません。", "error");
      return;
    }

    if (!state.pushEnabledOnServer || !state.vapidPublicKey) {
      setPushFeedback("現在サーバー側のWeb Push鍵（VAPID）が未設定のため利用できません。", "error");
      return;
    }

    const myNumber = state.numbers[state.kind];
    const currentKey = myNumber != null ? `${state.kind}:${myNumber}` : null;
    const isUnSubscribing = currentKey != null && state.subscribedKey === currentKey;

    if (!isUnSubscribing) {
      const kd =
        state.apiData && state.apiData.ready && state.apiData.kinds
          ? state.apiData.kinds[state.kind]
          : null;
      const currentMode = getKindDisplayMode(state.kind, kd, getCurrentTokyoNowParts());
      if (currentMode.pushDisabled) {
        setPushFeedback(
          currentMode.pauseSummaryText
            ? `${currentMode.pauseSummaryText} のため、通知登録はできません。`
            : "現在は通知登録を利用できません。",
          "error"
        );
        return;
      }
    }

    if (myNumber == null) {
      setPushFeedback("先にあなたの整理券番号（1〜99999）を入力してください。", "error");
      el.numberInput.focus();
      return;
    }

    el.btnPushToggle.disabled = true;

    try {
      // Unsubscribe if already active for this kind & number
      if (state.subscribedKey === currentKey) {
        const sub = await state.swReg.pushManager.getSubscription();
        if (sub) {
          await fetch("./api/unsubscribe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ endpoint: sub.endpoint }),
          });
          await sub.unsubscribe();
        }
        state.subscribedKey = null;
        savePrefs();
        setPushFeedback("通知を解除しました。", "ok");
        renderPushUI();
        return;
      }

      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setPushFeedback("ブラウザの通知許可が拒否されました。設定から許可してください。", "error");
        return;
      }

      let sub = await state.swReg.pushManager.getSubscription();
      if (!sub) {
        sub = await state.swReg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(state.vapidPublicKey),
        });
      }

      // Clear any prior ticket subscription on this same endpoint before saving the new one
      if (state.subscribedKey && state.subscribedKey !== currentKey) {
        await fetch("./api/unsubscribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ endpoint: sub.endpoint }),
        });
      }

      const subJson = sub.toJSON();
      const resp = await fetch("./api/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: state.kind,
          number: myNumber,
          platform,
          subscription: {
            endpoint: subJson.endpoint,
            keys: subJson.keys,
          },
        }),
      });

      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setPushFeedback(body.detail || "通知登録に失敗しました。", "error");
        return;
      }

      state.subscribedKey = currentKey;
      savePrefs();
      const kd =
        state.apiData && state.apiData.ready && state.apiData.kinds
          ? state.apiData.kinds[state.kind]
          : null;
      const pushMode = getKindDisplayMode(state.kind, kd, getCurrentTokyoNowParts());
      if (body.alreadyCalled) {
        setPushFeedback(
          pushMode.isSchedulePaused
            ? `${KIND_LABELS[state.kind]} #${myNumber} は現在の回次ですでに呼び出し済みです。`
            : `${KIND_LABELS[state.kind]} #${myNumber} はすでに呼び出し中です！`,
          "ok"
        );
      } else if (pushMode.isSchedulePaused && pushMode.nextSlot) {
        setPushFeedback(
          `${KIND_LABELS[state.kind]} #${myNumber} の通知をONにしました（${pushMode.nextSlot.startTime}〜の開始後に呼び出しが進むと通知されます）。`,
          "ok"
        );
      } else {
        setPushFeedback(`${KIND_LABELS[state.kind]} #${myNumber} の通知をONにしました。`, "ok");
      }
      showToast("通知をONにしました");
    } catch (err) {
      console.error("Push toggle error:", err);
      setPushFeedback("通知設定中にエラーが発生しました。", "error");
    } finally {
      el.btnPushToggle.disabled = false;
      renderPushUI();
    }
  }

  async function handleTestPush() {
    setPushFeedback("", "");
    if (!state.pushSupported || !state.swReg) {
      setPushFeedback("このブラウザはWeb Push通知に対応していません。", "error");
      return;
    }
    if (!state.pushEnabledOnServer) {
      setPushFeedback("現在サーバー側のWeb Push通知が無効です。", "error");
      return;
    }

    el.btnTestPush.disabled = true;
    try {
      const sub = await state.swReg.pushManager.getSubscription();
      if (!sub) {
        state.subscribedKey = null;
        savePrefs();
        renderPushUI();
        setPushFeedback("有効な通知購読が見つかりません。もう一度通知をONにしてください。", "error");
        return;
      }

      const resp = await fetch("./api/test-push", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ endpoint: sub.endpoint }),
      });
      const body = await resp.json().catch(() => ({}));

      if (!resp.ok) {
        if (resp.status === 404 || resp.status === 410) {
          state.subscribedKey = null;
          savePrefs();
          renderPushUI();
        }
        setPushFeedback(body.detail || "テスト通知の送信に失敗しました。", "error");
        return;
      }

      setPushFeedback(
        "テスト通知を送信しました。数秒以内に届かない場合は端末の通知設定をご確認ください。",
        "ok"
      );
      showToast("テスト通知を送信しました");
    } catch (err) {
      console.error("Test push error:", err);
      setPushFeedback("テスト通知の送信中にエラーが発生しました。", "error");
    } finally {
      el.btnTestPush.disabled = false;
    }
  }

  // --- Timetable Schedule ---

  function buildScheduleTable(items, highlightNowMinutes) {
    const helper = window.ScheduleHelper;
    const table = document.createElement("table");
    table.className = "schedule-table";

    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    const thTime = document.createElement("th");
    thTime.textContent = "時刻";
    const thLabel = document.createElement("th");
    thLabel.textContent = "内容";
    headRow.appendChild(thTime);
    headRow.appendChild(thLabel);
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    const rows =
      highlightNowMinutes != null && helper
        ? helper.classifyScheduleItems(items, highlightNowMinutes)
        : (items || []).map((pair) => ({
            time: Array.isArray(pair) ? String(pair[0] || "") : "",
            label: Array.isArray(pair) ? String(pair[1] || "") : "",
            highlight: "none",
            badgeText: "",
            isPast: false,
          }));

    for (const row of rows) {
      const tr = document.createElement("tr");
      if (row.highlight === "active") {
        tr.className = "schedule-row-active";
      } else if (row.highlight === "nearest") {
        tr.className = "schedule-row-nearest";
      } else if (row.isPast) {
        tr.className = "schedule-row-past";
      }

      const tdTime = document.createElement("td");
      tdTime.className = "schedule-time-cell";
      tdTime.textContent = row.time;

      const tdLabel = document.createElement("td");
      tdLabel.className = "schedule-label-cell";
      tdLabel.textContent = row.label;

      if (row.badgeText) {
        const badge = document.createElement("span");
        badge.className =
          row.highlight === "active"
            ? "schedule-badge schedule-badge-active"
            : "schedule-badge schedule-badge-nearest";
        badge.textContent = row.badgeText;
        tdLabel.appendChild(badge);
      }

      tr.appendChild(tdTime);
      tr.appendChild(tdLabel);
      tbody.appendChild(tr);
    }

    table.appendChild(tbody);
    return table;
  }

  function createChevronSvg() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon schedule-chevron");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    poly.setAttribute("points", "6 9 12 15 18 9");
    svg.appendChild(poly);
    return svg;
  }

  function renderSchedule(nowTokyoOverride) {
    const data = state.scheduleData;
    const helper = window.ScheduleHelper;
    if (!data || !helper || !el.scheduleTodayContainer || !el.scheduleOthersContainer) return;

    const nowTokyo = nowTokyoOverride || helper.getTokyoNowParts(new Date());
    if (el.scheduleNowMeta) {
      el.scheduleNowMeta.textContent = `${helper.formatDateJa(nowTokyo.dateStr)} ${nowTokyo.timeLabel} JST`;
    }

    const { todayVenues, otherVenues } = helper.partitionVenues(data.venues, nowTokyo.dateStr);

    // Always refresh today's venue block so active/nearest highlight updates in real time
    el.scheduleTodayContainer.textContent = "";
    if (todayVenues.length > 0) {
      for (const v of todayVenues) {
        const box = document.createElement("div");
        box.className = "schedule-today-box";

        const header = document.createElement("div");
        header.className = "schedule-today-header";

        const titleSpan = document.createElement("span");
        titleSpan.className = "schedule-today-title";
        titleSpan.textContent = `本日 ${v.city}会場`;

        const venueSpan = document.createElement("span");
        venueSpan.className = "schedule-today-venue";
        venueSpan.textContent = `${helper.formatDateJa(v.date)} / ${v.venue}`;

        header.appendChild(titleSpan);
        header.appendChild(venueSpan);
        box.appendChild(header);
        box.appendChild(buildScheduleTable(v.items, nowTokyo.minutes));
        el.scheduleTodayContainer.appendChild(box);
      }
    } else {
      const nextVenue =
        typeof helper.findNextVenue === "function"
          ? helper.findNextVenue(data.venues, nowTokyo.dateStr)
          : null;
      const p = document.createElement("p");
      p.className = "schedule-empty-today";
      if (nextVenue) {
        p.textContent = `本日の上映会開催予定はありません（次回は${nextVenue.displayLabel}）。各会場の日程は下から確認できます。`;
      } else {
        p.textContent = "全公演が終了しました。各会場の日程は下から確認できます。";
      }
      el.scheduleTodayContainer.appendChild(p);
    }

    // Rebuild collapsible details & footer only on initial load or when Tokyo date rolls over
    if (state.scheduleRenderedDate !== nowTokyo.dateStr) {
      state.scheduleRenderedDate = nowTokyo.dateStr;
      el.scheduleOthersContainer.textContent = "";

      if (otherVenues.length > 0) {
        const label = document.createElement("p");
        label.className = "schedule-others-label";
        label.textContent = todayVenues.length > 0 ? "他の日程・会場" : "全日程・会場";
        el.scheduleOthersContainer.appendChild(label);

        for (const v of otherVenues) {
          const details = document.createElement("details");
          details.className = "schedule-details";

          const summary = document.createElement("summary");
          const mainWrap = document.createElement("span");
          mainWrap.className = "schedule-summary-main";

          const dateSpan = document.createElement("span");
          dateSpan.className = "schedule-summary-date";
          dateSpan.textContent = helper.formatDateJa(v.date);

          const citySpan = document.createElement("span");
          citySpan.textContent = `${v.city}会場`;

          const venueSpan = document.createElement("span");
          venueSpan.className = "schedule-summary-venue";
          venueSpan.textContent = v.venue;

          mainWrap.appendChild(dateSpan);
          mainWrap.appendChild(citySpan);
          mainWrap.appendChild(venueSpan);

          summary.appendChild(mainWrap);
          summary.appendChild(createChevronSvg());
          details.appendChild(summary);
          details.appendChild(buildScheduleTable(v.items, null));
          el.scheduleOthersContainer.appendChild(details);
        }
      }

      // Notes & official X source link
      if (el.scheduleNotes) {
        el.scheduleNotes.textContent = "";
        const notes = Array.isArray(data.notes) ? data.notes : [];
        let hasChangeNotice = false;
        for (const rawNote of notes) {
          const text = String(rawNote || "").trim();
          if (!text) continue;
          const li = document.createElement("li");
          if (text.includes("予告なく変更")) {
            hasChangeNotice = true;
            li.textContent = "タイムテーブルは予告なく変更される場合があります";
          } else {
            li.textContent = text;
          }
          el.scheduleNotes.appendChild(li);
        }
        if (!hasChangeNotice) {
          const li = document.createElement("li");
          li.textContent = "タイムテーブルは予告なく変更される場合があります";
          el.scheduleNotes.appendChild(li);
        }
      }

      if (el.scheduleSourceLink && typeof data.source === "string" && data.source.startsWith("https://")) {
        el.scheduleSourceLink.href = data.source;
      }
    }
  }

  async function fetchSchedule() {
    try {
      const resp = await fetch("./schedule.json", { cache: "no-cache" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.scheduleData = await resp.json();
    } catch (err) {
      console.warn("Failed to fetch ./schedule.json:", err);
      if (el.scheduleTodayContainer) {
        el.scheduleTodayContainer.textContent = "タイムスケジュールの読み込みに失敗しました。";
      }
    } finally {
      state.scheduleLoaded = true;
      renderUI();
    }
  }

  // --- Data Polling ---

  async function fetchStatus() {
    try {
      const resp = await fetch("./api/status", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.apiData = await resp.json();
      state.fetchError = false;
    } catch (err) {
      console.warn("Failed to fetch /api/status:", err);
      state.fetchError = true;
    }
    renderUI();
  }

  // --- Official Page Link Modal ---

  function setOfficialModalKind(nextKind) {
    if (!isValidKind(nextKind)) return;
    officialModalState.kind = nextKind;
    if (el.officialModalDialog) {
      el.officialModalDialog.setAttribute("data-modal-kind", nextKind);
    }
    if (el.officialModalKindLottery) {
      const isLot = nextKind === "lottery";
      el.officialModalKindLottery.classList.toggle("active", isLot);
      el.officialModalKindLottery.setAttribute("aria-checked", String(isLot));
    }
    if (el.officialModalKindGoods) {
      const isGoods = nextKind === "goods";
      el.officialModalKindGoods.classList.toggle("active", isGoods);
      el.officialModalKindGoods.setAttribute("aria-checked", String(isGoods));
    }
    if (!officialModalState.numberTouched && el.officialModalNumber) {
      const existing = state.numbers[nextKind];
      el.officialModalNumber.value = existing != null ? String(existing) : "";
    }
    validateOfficialModalForm(false);
  }

  function validateOfficialModalForm(showEmptyError) {
    const input = el.officialModalNumber;
    const raw = input ? String(input.value || "").trim() : "";
    const hasBadInput = Boolean(input && input.validity && input.validity.badInput);
    const parsed = hasBadInput ? null : parseTicketNumber(raw);
    const validKind = isValidKind(officialModalState.kind);
    const valid = validKind && parsed !== null;

    let errorMessage = "";
    if (!validKind) {
      errorMessage = "種別を選択してください。";
    } else if (hasBadInput) {
      errorMessage = "整理券番号は1〜99999の整数で入力してください。";
    } else if (raw === "") {
      if (showEmptyError || officialModalState.numberTouched) {
        errorMessage = "整理券番号を入力してください。";
      }
    } else if (parsed === null) {
      errorMessage = "整理券番号は1〜99999の整数で入力してください。";
    }

    if (el.officialModalError) {
      el.officialModalError.textContent = errorMessage;
      el.officialModalError.classList.toggle("hidden", !errorMessage);
    }
    if (input) {
      input.setAttribute("aria-invalid", errorMessage ? "true" : "false");
    }
    if (el.officialModalSubmit) {
      el.officialModalSubmit.disabled = !valid;
    }

    return {
      valid,
      kind: officialModalState.kind,
      number: parsed,
      errorMessage,
    };
  }

  function openOfficialLinkModal(triggerEl) {
    if (!el.officialModal) return;
    officialModalState.isOpen = true;
    officialModalState.triggerEl = triggerEl || null;
    officialModalState.numberTouched = false;

    const initialKind = isValidKind(state.kind) ? state.kind : "lottery";
    if (el.officialModalNumber) {
      const existing = state.numbers[initialKind];
      el.officialModalNumber.value = existing != null ? String(existing) : "";
    }
    setOfficialModalKind(initialKind);

    el.officialModal.classList.remove("hidden");
    document.body.classList.add("modal-open");

    if (el.officialModalNumber && typeof el.officialModalNumber.focus === "function") {
      el.officialModalNumber.focus();
    }
  }

  function closeOfficialLinkModal(restoreFocus) {
    if (!officialModalState.isOpen) return;
    officialModalState.isOpen = false;
    if (el.officialModal) {
      el.officialModal.classList.add("hidden");
    }
    document.body.classList.remove("modal-open");
    if (el.officialModalError) {
      el.officialModalError.textContent = "";
      el.officialModalError.classList.add("hidden");
    }
    if (el.officialModalNumber) {
      el.officialModalNumber.setAttribute("aria-invalid", "false");
    }
    const trigger = officialModalState.triggerEl;
    officialModalState.triggerEl = null;
    if (restoreFocus !== false && trigger && typeof trigger.focus === "function") {
      trigger.focus();
    }
  }

  function handleOfficialLinkClick(event) {
    const link = event.currentTarget;
    const num = parseTicketNumber(state.numbers[state.kind]);
    if (isValidKind(state.kind) && num !== null) {
      const url = buildOfficialPageUrl(state.kind, num);
      if (link) {
        link.setAttribute("href", url);
      }
      return;
    }
    event.preventDefault();
    openOfficialLinkModal(link);
  }

  function handleOfficialModalSubmit(event) {
    event.preventDefault();
    const validation = validateOfficialModalForm(true);
    if (!validation.valid) {
      if (el.officialModalNumber && typeof el.officialModalNumber.focus === "function") {
        el.officialModalNumber.focus();
      }
      return;
    }

    const kindChanged = state.kind !== validation.kind;
    state.kind = validation.kind;
    state.numbers[validation.kind] = validation.number;
    savePrefs();
    syncUrlQuery();
    if (kindChanged) {
      setPushFeedback("", "");
    }
    if (el.numberInput) {
      el.numberInput.value = String(validation.number);
    }
    renderUI();

    closeOfficialLinkModal(false);

    const targetUrl = buildOfficialPageUrl(validation.kind, validation.number);
    window.open(targetUrl, "_blank", "noopener,noreferrer");
  }

  // --- Event Listeners ---

  function setKind(nextKind) {
    if (nextKind !== "lottery" && nextKind !== "goods") return;
    state.kind = nextKind;
    savePrefs();
    syncUrlQuery();
    setPushFeedback("", "");
    renderUI();
  }

  function setCurrentNumber(nextNum) {
    state.numbers[state.kind] = nextNum;
    savePrefs();
    syncUrlQuery();
    renderUI();
  }

  function bindEvents() {
    el.tabLottery.addEventListener("click", () => setKind("lottery"));
    el.tabGoods.addEventListener("click", () => setKind("goods"));

    el.numberInput.addEventListener("input", () => {
      const raw = el.numberInput.value.trim();
      if (raw === "") {
        setCurrentNumber(null);
        return;
      }
      const parsed = parseTicketNumber(raw);
      if (parsed !== null) {
        setCurrentNumber(parsed);
      }
    });

    el.btnDec.addEventListener("click", () => {
      const cur = state.numbers[state.kind] || 1;
      setCurrentNumber(Math.max(1, cur - 1));
      el.numberInput.value = String(state.numbers[state.kind]);
    });

    el.btnInc.addEventListener("click", () => {
      const cur = state.numbers[state.kind] || 0;
      setCurrentNumber(Math.min(99999, cur + 1));
      el.numberInput.value = String(state.numbers[state.kind]);
    });

    el.btnClear.addEventListener("click", () => {
      el.numberInput.value = "";
      setCurrentNumber(null);
    });

    el.btnShareCard.addEventListener("click", shareOrDownloadCard);
    el.btnPushToggle.addEventListener("click", handlePushToggle);
    if (el.btnTestPush) {
      el.btnTestPush.addEventListener("click", handleTestPush);
    }

    for (const link of getOfficialLinks()) {
      link.addEventListener("click", handleOfficialLinkClick);
    }
    if (el.officialModalKindLottery) {
      el.officialModalKindLottery.addEventListener("click", () => setOfficialModalKind("lottery"));
      el.officialModalKindLottery.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          setOfficialModalKind("goods");
          if (el.officialModalKindGoods) el.officialModalKindGoods.focus();
        }
      });
    }
    if (el.officialModalKindGoods) {
      el.officialModalKindGoods.addEventListener("click", () => setOfficialModalKind("goods"));
      el.officialModalKindGoods.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          setOfficialModalKind("lottery");
          if (el.officialModalKindLottery) el.officialModalKindLottery.focus();
        }
      });
    }
    if (el.officialModalNumber) {
      el.officialModalNumber.addEventListener("input", () => {
        officialModalState.numberTouched = true;
        validateOfficialModalForm(false);
      });
    }
    if (el.officialModalForm) {
      el.officialModalForm.addEventListener("submit", handleOfficialModalSubmit);
    }
    if (el.officialModalCancel) {
      el.officialModalCancel.addEventListener("click", () => closeOfficialLinkModal(true));
    }
    if (el.officialModalClose) {
      el.officialModalClose.addEventListener("click", () => closeOfficialLinkModal(true));
    }
    if (el.officialModal) {
      el.officialModal.addEventListener("click", (e) => {
        if (e.target === el.officialModal) {
          closeOfficialLinkModal(true);
        }
      });
    }
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && officialModalState.isOpen) {
        e.preventDefault();
        closeOfficialLinkModal(true);
      }
    });

    window.addEventListener("resize", () => {
      if (state.scheduleLoaded && state.apiData && state.apiData.ready && state.apiData.kinds) {
        const kd = state.apiData.kinds[state.kind];
        const mode = getKindDisplayMode(state.kind, kd, getCurrentTokyoNowParts());
        const chartHistory = mode.isOffDay || mode.isStaleOfficialData ? [] : kd.history || [];
        const chartEmptyMessage = getChartEmptyMessage(mode);
        renderHistoryChart(
          chartHistory,
          mode.isOffDay || mode.isStaleOfficialData ? null : state.numbers[state.kind],
          chartEmptyMessage
        );
      }
    });

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) {
        renderUI();
        fetchStatus();
      }
    });
  }

  // --- Bootstrap ---

  function init() {
    loadInitialPrefs();
    syncUrlQuery();
    queueRenderer = new window.QueueCanvasRenderer(el.queueCanvas);
    bindEvents();
    renderUI();
    initPushSupport();
    fetchSchedule();
    fetchStatus();
    setInterval(() => {
      if (!document.hidden) {
        fetchStatus();
      }
    }, POLL_MS);
    setInterval(() => {
      if (!document.hidden && state.scheduleData) {
        renderUI();
      }
    }, SCHEDULE_CHECK_MS);
  }

  init();
})();
