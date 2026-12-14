/**
 * Procedural Canvas 2D Queue Animation (No image assets required)
 * - Right side: Lottery festival stall (屋台風 + くじ箱) OR Goods retail store (店舗 + ショッピングバッグ)
 * - Leftward single-row or multi-row snake queue (蛇行列) with subtle depth perspective
 * - Displays up to 60 figures 1:1 when remaining <= 60; compresses to 60 figures with explicit scale badge when > 60
 * - User's figure is highlighted in green with a number bubble drawn on top
 * - Entering shop animation + exiting shoppers carrying bags on calledUpTo advance
 * - Jump + confetti burst when called (n <= calledUpTo)
 * - Respects prefers-reduced-motion, devicePixelRatio, and pauses when tab is hidden
 */

(function (root, factory) {
  const exported = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = exported;
  }
  if (root) {
    root.QueueLayout = exported.QueueLayout;
    root.QueueCanvasRenderer = exported.QueueCanvasRenderer;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const MAX_DISPLAY_QUEUE = 60;

  const SHIRT_PALETTE = [
    "#3b82f6", "#ef4444", "#8b5cf6", "#f59e0b", "#ec4899",
    "#06b6d4", "#6366f1", "#f97316", "#14b8a6", "#64748b",
  ];
  const HAIR_PALETTE = ["#1e293b", "#3f2e21", "#5c4033", "#2d2a32", "#78350f"];
  const PANTS_PALETTE = ["#334155", "#1e3a5f", "#475569", "#292524"];
  const CONFETTI_COLORS = ["#10b981", "#f59e0b", "#ef4444", "#3b82f6", "#ec4899", "#8b5cf6"];

  function hashInt(n) {
    let x = (n | 0) ^ 0x9e3779b9;
    x = Math.imul(x ^ (x >>> 16), 0x85ebca6b);
    x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35);
    return (x ^ (x >>> 16)) >>> 0;
  }

  function personStyle(ticketNum, isSelf) {
    const h = hashInt(ticketNum * 31 + 7);
    if (isSelf) {
      return {
        shirt: "#10b981",
        shirtAccent: "#059669",
        pants: "#065f46",
        hair: "#1e293b",
        hairStyle: h % 5,
        skin: "#fde6d2",
        isSelf: true,
      };
    }
    return {
      shirt: SHIRT_PALETTE[h % SHIRT_PALETTE.length],
      shirtAccent: "#0f172a",
      pants: PANTS_PALETTE[(h >>> 4) % PANTS_PALETTE.length],
      hair: HAIR_PALETTE[(h >>> 8) % HAIR_PALETTE.length],
      hairStyle: (h >>> 12) % 6,
      skin: "#fde6d2",
      isSelf: false,
    };
  }

  function formatPeoplePerFigure(ratio) {
    if (ratio >= 10) {
      return String(Math.round(ratio));
    }
    if (ratio >= 1.95) {
      const rounded = Math.round(ratio);
      if (Math.abs(ratio - rounded) < 0.05) {
        return String(rounded);
      }
      return (Math.round(ratio * 10) / 10).toFixed(1);
    }
    return Math.max(1.1, Math.ceil(ratio * 10) / 10).toFixed(1);
  }

  /**
   * Pure layout planner for the queue scene.
   * Returns shop geometry, row definitions, stanchion barriers, and positioned figures
   * (sorted back-to-front for proper painter's-algorithm rendering).
   */
  function computeQueuePlan({
    width,
    height,
    calledUpTo,
    myNumber,
    salesEnded = false,
    guidanceEnded = false,
    schedulePaused = false,
    scheduleEnded = false,
    scheduleAllEnded = false,
    scheduleBeforeStart = false,
    scheduleMemberEarly = false,
  }) {
    const w = Math.max(260, width || 640);
    const h = Math.max(180, height || 224);
    const isNarrow = w < 380;

    const shopW = Math.min(112, Math.max(82, Math.round(w * 0.27)));
    const shopH = isNarrow ? 94 : 104;
    const shopRightPad = isNarrow ? 6 : 8;
    const shopX = w - shopW - shopRightPad;
    const frontGroundY = h - 28;

    const queueRightX = shopX - (isNarrow ? 16 : 24);
    const queueLeftX = isNarrow ? 14 : 22;
    const queueWidth = Math.max(120, queueRightX - queueLeftX);

    const isSchedulePaused = Boolean(schedulePaused);
    const isFreeEntry = !isSchedulePaused && !salesEnded && Boolean(guidanceEnded);
    const isCalled =
      !isSchedulePaused &&
      !salesEnded &&
      !isFreeEntry &&
      myNumber != null &&
      calledUpTo > 0 &&
      myNumber <= calledUpTo;

    if (isSchedulePaused) {
      const horizonY = Math.min(frontGroundY - 36, 76);
      return {
        width: w,
        height: h,
        shopX,
        shopW,
        shopH,
        frontGroundY,
        horizonY,
        queueLeftX,
        queueRightX,
        mode: "paused",
        isCalled: false,
        isFreeEntry: false,
        isPaused: true,
        isEndedForDay: Boolean(scheduleEnded),
        isAllEnded: Boolean(scheduleAllEnded),
        isBeforeStart: Boolean(scheduleBeforeStart),
        isMemberEarly: Boolean(scheduleMemberEarly),
        aheadCount: 0,
        aheadFigures: 0,
        behindFigures: 0,
        totalSlots: 0,
        numRows: 0,
        cols: 0,
        isCompressed: false,
        peoplePerFigure: 1,
        compressionLabel: null,
        rows: [],
        barriers: [],
        figures: [],
      };
    }

    if (isFreeEntry) {
      const horizonY = Math.min(frontGroundY - 36, 76);
      const strollCount = isNarrow ? 4 : 6;
      const freeFigures = [];
      const selfIdx = myNumber != null ? strollCount - 1 : -1;
      for (let i = 0; i < strollCount; i++) {
        const isSelf = i === selfIdx;
        const frac = strollCount > 1 ? i / (strollCount - 1) : 0.5;
        const baseX = queueLeftX + 12 + frac * Math.max(60, queueWidth - 18);
        const depthOffset = i % 2 === 0 ? 0 : 18;
        const y = frontGroundY - depthOffset;
        const scale = (depthOffset > 0 ? 0.82 : 0.92) * (isSelf ? 1.06 : 1);
        const isExiting = !isSelf && i === 1;
        freeFigures.push({
          slot: i,
          row: 0,
          x: baseX,
          y,
          scale: Math.min(1.0, scale),
          facing: isExiting ? -1 : 1,
          ticketNum: isSelf ? myNumber : Math.max(1, calledUpTo + i + 1),
          isSelf,
          carryingBag: isExiting,
          strollPhase: i * 0.23,
        });
      }
      freeFigures.sort((a, b) => {
        if (a.y !== b.y) return a.y - b.y;
        if (a.isSelf !== b.isSelf) return a.isSelf ? 1 : -1;
        return a.slot - b.slot;
      });

      return {
        width: w,
        height: h,
        shopX,
        shopW,
        shopH,
        frontGroundY,
        horizonY,
        queueLeftX,
        queueRightX,
        mode: "free-entry",
        isCalled: false,
        isFreeEntry: true,
        isPaused: false,
        isEndedForDay: false,
        isAllEnded: false,
        isBeforeStart: false,
        isMemberEarly: false,
        aheadCount: 0,
        aheadFigures: 0,
        behindFigures: 0,
        totalSlots: freeFigures.length,
        numRows: 1,
        cols: freeFigures.length,
        isCompressed: false,
        peoplePerFigure: 1,
        compressionLabel: null,
        rows: [
          {
            index: 0,
            y: frontGroundY,
            scale: 0.92,
            spacing: 0,
            blockLeft: queueLeftX,
            blockRight: queueRightX,
            facing: 1,
          },
        ],
        barriers: [],
        figures: freeFigures,
      };
    }

    let aheadCount = null;
    let aheadFigures = 0;
    let behindFigures = 0;
    let isCompressed = false;
    let peoplePerFigure = 1;
    let compressionLabel = null;
    let mode = "generic";
    let selfSlot = null;

    if (myNumber == null) {
      mode = "generic";
      aheadFigures = Math.min(18, Math.max(8, Math.floor(queueWidth / 28)));
      behindFigures = 0;
    } else if (isCalled) {
      mode = "called";
      aheadCount = 0;
      aheadFigures = 0;
      selfSlot = 0;
      behindFigures = salesEnded || guidanceEnded
        ? 0
        : Math.min(12, Math.max(5, Math.floor(queueWidth / 34)));
    } else {
      mode = "waiting";
      const remaining = calledUpTo > 0 ? myNumber - calledUpTo : myNumber;
      aheadCount = Math.max(0, remaining - 1);
      if (remaining <= MAX_DISPLAY_QUEUE) {
        aheadFigures = aheadCount;
        isCompressed = false;
        peoplePerFigure = 1;
      } else {
        aheadFigures = MAX_DISPLAY_QUEUE - 1;
        isCompressed = true;
        peoplePerFigure = remaining / MAX_DISPLAY_QUEUE;
        compressionLabel = `1体=約${formatPeoplePerFigure(peoplePerFigure)}人（前に${aheadCount}人）`;
      }
      selfSlot = aheadFigures;
      if (salesEnded || guidanceEnded) {
        behindFigures = 0;
      } else if (aheadFigures <= 5) {
        behindFigures = Math.min(4, Math.max(2, Math.floor(queueWidth / 90)));
      } else if (aheadFigures < 40) {
        behindFigures = 3;
      } else {
        behindFigures = 2;
      }
    }

    const totalSlots =
      mode === "generic" ? aheadFigures : aheadFigures + 1 + behindFigures;

    // Choose row count (1..5) so figures remain legible across desktop and mobile
    const rowMinSpacings = [28, 22, 18, 14, 11];
    const maxRows = w < 400 ? 5 : 4;
    let numRows = 1;
    for (let r = 1; r <= maxRows; r++) {
      const capPerRow = Math.max(4, Math.floor(queueWidth / rowMinSpacings[r - 1]) + 1);
      numRows = r;
      if (totalSlots <= capPerRow * r) {
        break;
      }
    }

    const rowConfigs = {
      1: { rowStep: 0, frontScale: 0.96 },
      2: { rowStep: 34, frontScale: 0.84 },
      3: { rowStep: 27, frontScale: 0.74 },
      4: { rowStep: 22, frontScale: 0.65 },
      5: { rowStep: 19, frontScale: 0.58 },
    };
    const cfg = rowConfigs[numRows] || rowConfigs[4];
    const cols = Math.max(1, Math.ceil(totalSlots / numRows));

    const rows = [];
    for (let r = 0; r < numRows; r++) {
      const depthRatio = numRows > 1 ? r / (numRows - 1) : 0;
      const inset = depthRatio * (isNarrow ? 3 : 6);
      const rLeft = queueLeftX + inset;
      const rRight = queueRightX - inset * 0.5;
      const availW = Math.max(80, rRight - rLeft);
      const spacing = cols > 1 ? Math.min(36, availW / (cols - 1)) : 0;
      const blockWidth = (cols - 1) * spacing;
      const blockRight = rRight;
      const blockLeft = blockRight - blockWidth;
      const y = frontGroundY - r * cfg.rowStep;
      const scale = cfg.frontScale * (1 - depthRatio * 0.18);
      rows.push({
        index: r,
        y,
        scale,
        spacing,
        blockLeft,
        blockRight,
        facing: r % 2 === 0 ? 1 : -1,
      });
    }

    const backRowY = rows[rows.length - 1].y;
    const horizonY = Math.min(frontGroundY - 36, Math.max(66, backRowY - 12));

    // Build barriers between consecutive rows with alternating U-turn gaps
    const barriers = [];
    for (let r = 1; r < numRows; r++) {
      const frontRow = rows[r - 1];
      const backRow = rows[r];
      const turnOnLeft = r % 2 === 1;
      const gap = Math.min(22, Math.max(12, frontRow.spacing * 0.7));
      const x1 = turnOnLeft
        ? Math.min(frontRow.blockRight - 10, frontRow.blockLeft + gap)
        : Math.max(queueLeftX - 2, frontRow.blockLeft - 4);
      const x2 = turnOnLeft
        ? Math.min(queueRightX + 4, frontRow.blockRight + 4)
        : Math.max(frontRow.blockLeft + 10, frontRow.blockRight - gap);
      barriers.push({
        betweenRows: [r - 1, r],
        y: (frontRow.y + backRow.y) / 2,
        x1,
        x2,
      });
    }

    // Build figures positioned along the snake queue
    const figures = [];
    const baseGenericNum = Math.max(1, calledUpTo + 1);

    for (let slot = 0; slot < totalSlots; slot++) {
      const rowIdx = Math.min(numRows - 1, Math.floor(slot / cols));
      const posInRow = slot - rowIdx * cols;
      const row = rows[rowIdx];
      const x =
        row.index % 2 === 0
          ? row.blockRight - posInRow * row.spacing
          : row.blockLeft + posInRow * row.spacing;

      const isSelf = selfSlot !== null && slot === selfSlot;
      let ticketNum;
      if (mode === "generic") {
        ticketNum = baseGenericNum + slot;
      } else if (mode === "called") {
        ticketNum = myNumber + slot;
      } else if (isSelf) {
        ticketNum = myNumber;
      } else if (slot < selfSlot) {
        if (!isCompressed) {
          ticketNum = myNumber - (aheadFigures - slot);
        } else {
          const frac = aheadFigures > 1 ? slot / (aheadFigures - 1) : 0;
          ticketNum = calledUpTo + 1 + Math.round(frac * Math.max(0, aheadCount - 1));
        }
      } else {
        ticketNum = myNumber + (slot - selfSlot);
      }

      // Emphasize self slightly so the green figure is always easy to spot in crowds
      const figureScale = isSelf ? Math.min(1.0, Math.max(row.scale * 1.18, 0.72)) : row.scale;

      figures.push({
        slot,
        row: rowIdx,
        x,
        y: row.y,
        scale: figureScale,
        facing: isSelf && mode === "called" ? 1 : row.facing,
        ticketNum,
        isSelf,
      });
    }

    // Sort back-to-front (highest row index first), with self drawn last within their row
    figures.sort((a, b) => {
      if (a.row !== b.row) return b.row - a.row;
      if (a.isSelf !== b.isSelf) return a.isSelf ? 1 : -1;
      return a.slot - b.slot;
    });

    return {
      width: w,
      height: h,
      shopX,
      shopW,
      shopH,
      frontGroundY,
      horizonY,
      queueLeftX,
      queueRightX,
      mode,
      isCalled,
      isFreeEntry: false,
      isPaused: false,
      isEndedForDay: false,
      isAllEnded: false,
      aheadCount,
      aheadFigures,
      behindFigures,
      totalSlots,
      numRows,
      cols,
      isCompressed,
      peoplePerFigure,
      compressionLabel,
      rows,
      barriers,
      figures,
    };
  }

  function roundRect(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function formatCanvasFont(sizePx, weight = "bold", family = "sans-serif") {
    const rounded = Math.round(sizePx * 10) / 10;
    const w = weight === undefined || weight === null ? "bold" : String(weight);
    return `${w ? `${w} ` : ""}${rounded}px ${family || "sans-serif"}`;
  }

  function fitTextToWidth(ctx, text, {
    maxWidth,
    baseSize,
    minSize = 6,
    weight = "bold",
    family = "sans-serif",
  }) {
    const str = String(text == null ? "" : text);
    const limit = Math.max(1, Number.isFinite(maxWidth) ? maxWidth : 100);
    const base = Number.isFinite(baseSize) && baseSize > 0 ? baseSize : 11;
    const min = Number.isFinite(minSize) && minSize > 0 ? Math.min(base, minSize) : 6;

    let size = base;
    let font = formatCanvasFont(size, weight, family);
    ctx.font = font;
    let width = ctx.measureText(str).width;

    if (width > limit && size > min) {
      size = Math.max(min, Math.floor(size * (limit / width) * 2) / 2);
      font = formatCanvasFont(size, weight, family);
      ctx.font = font;
      width = ctx.measureText(str).width;

      while (width > limit && size > min) {
        size = Math.max(min, Math.round((size - 0.5) * 10) / 10);
        font = formatCanvasFont(size, weight, family);
        ctx.font = font;
        width = ctx.measureText(str).width;
      }
    }

    let fittedText = str;
    if (width > limit && fittedText.length > 1) {
      const ellipsis = "…";
      let lo = 1;
      let hi = fittedText.length - 1;
      let best = ellipsis;
      let bestW = ctx.measureText(ellipsis).width;
      while (lo <= hi) {
        const mid = Math.floor((lo + hi) / 2);
        const candidate = fittedText.slice(0, mid) + ellipsis;
        const cw = ctx.measureText(candidate).width;
        if (cw <= limit) {
          best = candidate;
          bestW = cw;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      fittedText = best;
      width = bestW;
    }

    return {
      text: fittedText,
      fontSize: size,
      font,
      width,
    };
  }

  function fitBoxWithText(ctx, text, {
    minBoxWidth = 0,
    maxBoxWidth,
    padX = 6,
    baseSize,
    minSize = 6,
    weight = "bold",
    family = "sans-serif",
  }) {
    const pad = Number.isFinite(padX) && padX >= 0 ? padX : 6;
    const maxW = Math.max(pad * 2 + 4, Number.isFinite(maxBoxWidth) ? maxBoxWidth : 100);
    const minW = Math.min(maxW, Math.max(0, Number.isFinite(minBoxWidth) ? minBoxWidth : 0));
    const maxTextW = Math.max(1, maxW - pad * 2);

    const fitted = fitTextToWidth(ctx, text, {
      maxWidth: maxTextW,
      baseSize,
      minSize,
      weight,
      family,
    });
    const boxWidth = Math.min(maxW, Math.max(minW, Math.ceil(fitted.width) + pad * 2));

    return {
      ...fitted,
      boxWidth,
      padX: pad,
    };
  }

  class QueueCanvasRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.width = 640;
      this.height = 224;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);

      this.state = {
        kind: "lottery",
        calledUpTo: 0,
        myNumber: null,
        salesEnded: false,
        guidanceEnded: false,
        schedulePaused: false,
        scheduleEnded: false,
        scheduleAllEnded: false,
        scheduleBeforeStart: false,
        scheduleMemberEarly: false,
        pauseNotice: "",
      };

      this.enteringPeople = [];
      this.exitingPeople = [];
      this.confetti = [];
      this.wasCalled = false;
      this.rafId = null;
      this.lastTime = 0;
      this.elapsed = 0;

      this.reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
      this.reducedMotion = this.reducedMotionQuery.matches;

      this._onResize = () => this.resize();
      this._onVisibility = () => this._handleVisibility();
      this._onMotionChange = (e) => {
        this.reducedMotion = e.matches;
        if (this.reducedMotion) {
          this.stop();
          this.renderFrame(0);
        } else if (!document.hidden) {
          this.start();
        }
      };

      window.addEventListener("resize", this._onResize);
      document.addEventListener("visibilitychange", this._onVisibility);
      if (this.reducedMotionQuery.addEventListener) {
        this.reducedMotionQuery.addEventListener("change", this._onMotionChange);
      }

      this.resize();
      if (!this.reducedMotion && !document.hidden) {
        this.start();
      } else {
        this.renderFrame(0);
      }
    }

    resize() {
      const rect = this.canvas.getBoundingClientRect();
      this.width = Math.max(280, Math.round(rect.width || 640));
      this.height = Math.max(190, Math.round(rect.height || 224));
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.canvas.width = Math.round(this.width * this.dpr);
      this.canvas.height = Math.round(this.height * this.dpr);
      this.renderFrame(0);
    }

    updateState(next) {
      const prevCalled = this.state.calledUpTo;
      const prevKind = this.state.kind;
      const prevMyNum = this.state.myNumber;

      this.state = { ...this.state, ...next };

      const isEffectivePaused = Boolean(this.state.schedulePaused);

      if (isEffectivePaused) {
        this.enteringPeople = [];
        this.exitingPeople = [];
        this.confetti = [];
      } else if (prevKind === this.state.kind && this.state.calledUpTo > prevCalled && prevCalled > 0) {
        // Trigger entering + exiting shoppers animation when calledUpTo advances on same kind
        const diff = Math.min(4, Math.max(1, Math.ceil((this.state.calledUpTo - prevCalled) / 5)));
        for (let i = 0; i < diff; i++) {
          this._spawnEntering(prevCalled + i + 1, i * 0.22);
        }
      }

      // Check transition to "called" state for user's number
      const isNowCalled =
        !this.state.salesEnded &&
        !this.state.guidanceEnded &&
        !isEffectivePaused &&
        this.state.myNumber != null &&
        this.state.calledUpTo > 0 &&
        this.state.myNumber <= this.state.calledUpTo;

      if (
        isNowCalled &&
        (!this.wasCalled || prevKind !== this.state.kind || prevMyNum !== this.state.myNumber)
      ) {
        this._spawnConfetti();
      }
      this.wasCalled = isNowCalled;

      if (this.reducedMotion) {
        this.renderFrame(0);
      }
    }

    _getShopX(w) {
      const width = w || this.width;
      const shopW = Math.min(112, Math.max(82, Math.round(width * 0.27)));
      const pad = width < 380 ? 6 : 8;
      return width - shopW - pad;
    }

    _spawnEntering(ticketNum, delay) {
      const shopX = this._getShopX(this.width);
      this.enteringPeople.push({
        style: personStyle(ticketNum, false),
        x: shopX - 42 - delay * 36,
        targetX: shopX + 24,
        delay,
        progress: 0,
        ticketNum,
      });
    }

    _spawnExiting(style) {
      const shopX = this._getShopX(this.width);
      this.exitingPeople.push({
        style,
        x: shopX + 30,
        yOffset: 10,
        speed: 44 + Math.random() * 18,
        alpha: 1,
      });
    }

    _spawnConfetti() {
      if (this.reducedMotion) return;
      const centerX = this._getShopX(this.width) - 32;
      for (let i = 0; i < 42; i++) {
        const angle = -Math.PI * (0.15 + Math.random() * 0.7);
        const speed = 70 + Math.random() * 130;
        this.confetti.push({
          x: centerX + (Math.random() - 0.5) * 60,
          y: this.height - 65,
          vx: Math.cos(angle) * speed,
          vy: Math.sin(angle) * speed - 35,
          size: 4 + Math.random() * 4,
          color: CONFETTI_COLORS[i % CONFETTI_COLORS.length],
          rot: Math.random() * Math.PI * 2,
          vrot: (Math.random() - 0.5) * 10,
          life: 1.8 + Math.random() * 0.9,
        });
      }
    }

    _handleVisibility() {
      if (document.hidden) {
        this.stop();
      } else if (!this.reducedMotion) {
        this.start();
      }
    }

    start() {
      if (this.rafId != null) return;
      this.lastTime = performance.now();
      const tick = (now) => {
        const dt = Math.min(0.05, Math.max(0, (now - this.lastTime) / 1000));
        this.lastTime = now;
        this.elapsed += dt;
        this.renderFrame(dt);
        this.rafId = requestAnimationFrame(tick);
      };
      this.rafId = requestAnimationFrame(tick);
    }

    stop() {
      if (this.rafId != null) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }

    /**
     * Render a crisp, aspect-accurate snapshot onto a dedicated offscreen canvas
     * for embedding into the 1200x630 share card PNG without stretching/squashing.
     */
    createExportCanvas(logicalWidth, logicalHeight, dpr) {
      const exportDpr = dpr || 2;
      const w = Math.max(280, Math.round(logicalWidth || 951));
      const h = Math.max(190, Math.round(logicalHeight || 224));
      const offscreen = document.createElement("canvas");
      offscreen.width = Math.round(w * exportDpr);
      offscreen.height = Math.round(h * exportDpr);
      const offCtx = offscreen.getContext("2d");

      this._renderSceneToContext(offCtx, w, h, exportDpr, 0, false);
      return offscreen;
    }

    renderFrame(dt) {
      this._renderSceneToContext(this.ctx, this.width, this.height, this.dpr, dt, true);
    }

    _renderSceneToContext(ctx, w, h, dpr, dt, animateEffects) {
      const plan = computeQueuePlan({
        width: w,
        height: h,
        calledUpTo: this.state.calledUpTo,
        myNumber: this.state.myNumber,
        salesEnded: this.state.salesEnded,
        guidanceEnded: this.state.guidanceEnded,
        schedulePaused: this.state.schedulePaused,
        scheduleEnded: this.state.scheduleEnded,
        scheduleAllEnded: this.state.scheduleAllEnded,
        scheduleBeforeStart: this.state.scheduleBeforeStart,
        scheduleMemberEarly: this.state.scheduleMemberEarly,
      });

      ctx.save();
      ctx.scale(dpr, dpr);

      // Background sky & plaza pavement
      this._drawBackground(ctx, plan);

      // Shop / Stall on right edge
      this._drawShop(ctx, plan);

      // Multi-row snake queue with depth & barriers (or open free-entry / closed paused scene)
      if (plan.mode === "paused") {
        this._drawPausedScene(ctx, plan);
      } else if (plan.mode === "free-entry") {
        this._drawFreeEntryScene(ctx, plan, animateEffects);
      } else {
        this._drawQueue(ctx, plan);
      }

      if (animateEffects && plan.mode !== "free-entry" && plan.mode !== "paused") {
        // Entering animation figures
        this._updateAndDrawEntering(ctx, dt, plan.frontGroundY);

        // Exiting figures with bags (in foreground lane)
        this._updateAndDrawExiting(ctx, dt, plan.frontGroundY);

        // Confetti
        this._updateAndDrawConfetti(ctx, dt);
      }

      // Status / crowd scale badge (top-left)
      if (plan.mode === "paused") {
        const pillText =
          this.state.pauseNotice ||
          (plan.isAllEnded
            ? "全公演が終了しました"
            : plan.isEndedForDay
              ? "本日の受付は終了しました"
              : plan.isMemberEarly
                ? "会員先行中"
                : plan.isBeforeStart
                  ? "開始前"
                  : "休止中");
        this._drawInfoPill(ctx, 10, 8, pillText, "paused", plan.width);
      } else if (plan.mode === "free-entry") {
        this._drawInfoPill(ctx, 10, 8, "整理券なしで利用可能", "free", plan.width);
      } else if (plan.compressionLabel) {
        this._drawInfoPill(ctx, 10, 8, plan.compressionLabel, true, plan.width);
      } else if (plan.mode === "waiting" && plan.aheadCount != null && plan.aheadCount > 0) {
        this._drawInfoPill(ctx, 10, 8, `前に ${plan.aheadCount} 人（1体=1人）`, false, plan.width);
      }

      ctx.restore();
    }

    _drawBackground(ctx, plan) {
      const { width: w, height: h, horizonY, frontGroundY, shopX } = plan;
      const isLottery = this.state.kind === "lottery";

      // Sky gradient
      const skyGrad = ctx.createLinearGradient(0, 0, 0, horizonY);
      if (plan.isPaused) {
        skyGrad.addColorStop(0, "#f1f5f9");
        skyGrad.addColorStop(1, "#e2e8f0");
      } else if (isLottery) {
        skyGrad.addColorStop(0, "#fffbeb");
        skyGrad.addColorStop(1, "#fef3c7");
      } else {
        skyGrad.addColorStop(0, "#f8fafc");
        skyGrad.addColorStop(1, "#e0e7ff");
      }
      ctx.fillStyle = skyGrad;
      ctx.fillRect(0, 0, w, horizonY);

      // Plaza pavement gradient (subtle depth from horizon to foreground)
      const floorGrad = ctx.createLinearGradient(0, horizonY, 0, h);
      floorGrad.addColorStop(0, "#edf2f7");
      floorGrad.addColorStop(1, "#dbe4ee");
      ctx.fillStyle = floorGrad;
      ctx.fillRect(0, horizonY, w, h - horizonY);

      // Horizon border line
      ctx.strokeStyle = "#cbd5e1";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(0, horizonY);
      ctx.lineTo(w, horizonY);
      ctx.stroke();

      // Subtle foreground exit lane dashes
      ctx.strokeStyle = "rgba(148, 163, 184, 0.45)";
      ctx.lineWidth = 1.2;
      ctx.setLineDash([6, 6]);
      ctx.beginPath();
      ctx.moveTo(12, frontGroundY + 12);
      ctx.lineTo(Math.max(24, shopX - 8), frontGroundY + 12);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    _drawShop(ctx, plan) {
      const { shopX, shopW, shopH, frontGroundY: groundY } = plan;
      const isLottery = this.state.kind === "lottery";
      const shopY = groundY - shopH;

      if (isLottery) {
        // --- 屋台風 (Festival stall + くじ箱) ---
        ctx.fillStyle = "#92400e";
        ctx.fillRect(shopX + 5, shopY + 22, 6, shopH - 22);
        ctx.fillRect(shopX + shopW - 11, shopY + 22, 6, shopH - 22);

        // Back wall
        ctx.fillStyle = "#fef9c3";
        ctx.fillRect(shopX + 11, shopY + 26, shopW - 22, shopH - 26);

        // Wooden counter
        ctx.fillStyle = "#b45309";
        roundRect(ctx, shopX + 2, groundY - 32, shopW - 4, 32, 4);
        ctx.fill();
        ctx.fillStyle = "#d97706";
        ctx.fillRect(shopX + 2, groundY - 34, shopW - 4, 5);

        // くじ箱 (Lottery raffle box on counter)
        const boxW = Math.min(28, Math.round(shopW * 0.27));
        const boxH = 24;
        const boxX = shopX + Math.round(shopW * 0.16);
        const boxY = groundY - 58;
        ctx.fillStyle = "#dc2626";
        roundRect(ctx, boxX, boxY, boxW, boxH, 4);
        ctx.fill();
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 1.8;
        ctx.stroke();
        ctx.fillStyle = "#450a0a";
        ctx.beginPath();
        ctx.ellipse(boxX + boxW / 2, boxY + 5, boxW * 0.25, 2.8, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.save();
        const boxFit = fitTextToWidth(ctx, "くじ", {
          maxWidth: Math.max(8, boxW - 5),
          baseSize: 9,
          minSize: 5.5,
        });
        ctx.fillStyle = "#fef3c7";
        ctx.font = boxFit.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(boxFit.text, boxX + boxW / 2, boxY + 15.5);
        ctx.restore();

        // Hanging festival lantern
        const lx = shopX + shopW - Math.round(shopW * 0.22);
        const ly = shopY + 40;
        ctx.fillStyle = "#ef4444";
        ctx.beginPath();
        ctx.ellipse(lx, ly, 7, 9, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#1e293b";
        ctx.fillRect(lx - 3.5, ly - 10, 7, 2.5);
        ctx.fillRect(lx - 3.5, ly + 7.5, 7, 2.5);

        // Striped awning roof
        const stripes = 6;
        const sw = (shopW + 6) / stripes;
        for (let i = 0; i < stripes; i++) {
          ctx.fillStyle = i % 2 === 0 ? "#dc2626" : "#fffbeb";
          ctx.fillRect(shopX - 3 + i * sw, shopY + 12, sw + 0.5, 16);
        }
        ctx.strokeStyle = "#991b1b";
        ctx.lineWidth = 1.3;
        ctx.strokeRect(shopX - 3, shopY + 12, shopW + 6, 16);

        // Signboard
        const signPad = shopW < 95 ? 6 : 12;
        const signH = 19;
        const signY = shopY - 4;
        ctx.save();
        const signFit = fitBoxWithText(ctx, "インチキくじ", {
          minBoxWidth: Math.max(40, shopW - signPad * 2),
          maxBoxWidth: Math.max(40, shopW - 4),
          padX: 4,
          baseSize: shopW < 95 ? 9.5 : 11,
          minSize: 6.5,
        });
        const signX = shopX + (shopW - signFit.boxWidth) / 2;
        ctx.fillStyle = "#78350f";
        roundRect(ctx, signX, signY, signFit.boxWidth, signH, 5);
        ctx.fill();
        ctx.fillStyle = "#fef3c7";
        ctx.font = signFit.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(signFit.text, shopX + shopW / 2, signY + signH / 2);
        ctx.restore();
      } else {
        // --- 店舗 (Modern Goods Store + Shopping Bags) ---
        ctx.fillStyle = "#ffffff";
        roundRect(ctx, shopX + 3, shopY + 18, shopW - 6, shopH - 18, 6);
        ctx.fill();
        ctx.strokeStyle = "#94a3b8";
        ctx.lineWidth = 1.4;
        ctx.stroke();

        // Entrance doorway (left side of store)
        const doorW = Math.min(26, Math.round(shopW * 0.26));
        ctx.fillStyle = "#1e293b";
        roundRect(ctx, shopX + 9, groundY - 45, doorW, 45, 4);
        ctx.fill();
        ctx.fillStyle = "#38bdf8";
        ctx.globalAlpha = 0.25;
        ctx.fillRect(shopX + 12, groundY - 41, doorW - 6, 22);
        ctx.globalAlpha = 1;

        // Display window (right side)
        const winX = shopX + 13 + doorW;
        const winW = Math.max(24, shopX + shopW - 10 - winX);
        ctx.fillStyle = "#eef2ff";
        roundRect(ctx, winX, groundY - 52, winW, 34, 4);
        ctx.fill();
        ctx.strokeStyle = "#c7d2fe";
        ctx.stroke();

        // Miniature shopping bags inside window
        if (winW >= 34) {
          this._drawMiniBag(ctx, winX + 6, groundY - 32, "#4f46e5");
          this._drawMiniBag(ctx, winX + 22, groundY - 30, "#0ea5e9");
        } else {
          this._drawMiniBag(ctx, winX + winW / 2 - 5, groundY - 31, "#4f46e5");
        }

        // Striped retail awning
        const stripes = 6;
        const sw = (shopW + 6) / stripes;
        for (let i = 0; i < stripes; i++) {
          ctx.fillStyle = i % 2 === 0 ? "#4f46e5" : "#eef2ff";
          ctx.fillRect(shopX - 3 + i * sw, shopY + 14, sw + 0.5, 15);
        }
        ctx.strokeStyle = "#3730a3";
        ctx.lineWidth = 1.2;
        ctx.strokeRect(shopX - 3, shopY + 14, shopW + 6, 15);

        // Signboard
        const signPad = shopW < 95 ? 6 : 12;
        const signH = 19;
        const signY = shopY - 4;
        ctx.save();
        const signFit = fitBoxWithText(ctx, "グッズ物販", {
          minBoxWidth: Math.max(40, shopW - signPad * 2),
          maxBoxWidth: Math.max(40, shopW - 4),
          padX: 4,
          baseSize: shopW < 95 ? 9.5 : 11,
          minSize: 6.5,
        });
        const signX = shopX + (shopW - signFit.boxWidth) / 2;
        ctx.fillStyle = "#1e293b";
        roundRect(ctx, signX, signY, signFit.boxWidth, signH, 5);
        ctx.fill();
        ctx.fillStyle = "#ffffff";
        ctx.font = signFit.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(signFit.text, shopX + shopW / 2, signY + signH / 2);
        ctx.restore();
      }

      // Status banner on shop: closed shutter for paused, closed for salesEnded, open for guidanceEnded
      if (plan.isPaused) {
        this._drawShopShutter(
          ctx,
          shopX,
          shopY,
          shopW,
          shopH,
          groundY,
          plan.isEndedForDay,
          plan.isAllEnded,
          plan.isBeforeStart,
          plan.isMemberEarly
        );
      } else if (this.state.salesEnded) {
        const bannerH = 22;
        const bannerY = groundY - 58;
        ctx.save();
        const fit = fitBoxWithText(ctx, "販売終了", {
          minBoxWidth: Math.max(44, shopW - 16),
          maxBoxWidth: Math.max(44, shopW - 6),
          padX: 5,
          baseSize: 10.5,
          minSize: 6.5,
        });
        const bannerX = shopX + (shopW - fit.boxWidth) / 2;
        ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
        roundRect(ctx, bannerX, bannerY, fit.boxWidth, bannerH, 6);
        ctx.fill();
        ctx.fillStyle = "#ffffff";
        ctx.font = fit.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(fit.text, shopX + shopW / 2, bannerY + bannerH / 2);
        ctx.restore();
      } else if (this.state.guidanceEnded) {
        const bannerH = 22;
        const bannerY = groundY - 62;
        ctx.save();
        const fit = fitBoxWithText(ctx, "OPEN 券なしOK", {
          minBoxWidth: Math.max(48, shopW - 12),
          maxBoxWidth: Math.max(48, shopW - 4),
          padX: 4,
          baseSize: 10,
          minSize: 6,
        });
        const bannerX = shopX + (shopW - fit.boxWidth) / 2;
        ctx.fillStyle = "#059669";
        roundRect(ctx, bannerX, bannerY, fit.boxWidth, bannerH, 6);
        ctx.fill();
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.fillStyle = "#ffffff";
        ctx.font = fit.font;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(fit.text, shopX + shopW / 2, bannerY + bannerH / 2);
        ctx.restore();
      }
    }

    _drawShopShutter(
      ctx,
      shopX,
      shopY,
      shopW,
      shopH,
      groundY,
      isEndedForDay,
      isAllEnded,
      isBeforeStart,
      isMemberEarly
    ) {
      const shutterX = shopX + 5;
      const shutterY = shopY + 29;
      const shutterW = shopW - 10;
      const shutterH = Math.max(36, groundY - shutterY);

      ctx.save();

      // Metallic shutter body
      const grad = ctx.createLinearGradient(0, shutterY, 0, groundY);
      grad.addColorStop(0, "#cbd5e1");
      grad.addColorStop(0.5, "#94a3b8");
      grad.addColorStop(1, "#64748b");
      ctx.fillStyle = grad;
      roundRect(ctx, shutterX, shutterY, shutterW, shutterH, 3);
      ctx.fill();

      // Horizontal corrugated slats
      ctx.strokeStyle = "rgba(30, 41, 59, 0.32)";
      ctx.lineWidth = 1;
      for (let sy = shutterY + 7; sy < groundY - 6; sy += 7) {
        ctx.beginPath();
        ctx.moveTo(shutterX + 1, sy);
        ctx.lineTo(shutterX + shutterW - 1, sy);
        ctx.stroke();
      }
      ctx.strokeStyle = "rgba(255, 255, 255, 0.35)";
      for (let sy = shutterY + 8; sy < groundY - 6; sy += 7) {
        ctx.beginPath();
        ctx.moveTo(shutterX + 1, sy);
        ctx.lineTo(shutterX + shutterW - 1, sy);
        ctx.stroke();
      }

      // Shutter frame & bottom bar + handle
      ctx.strokeStyle = "#475569";
      ctx.lineWidth = 1.4;
      roundRect(ctx, shutterX, shutterY, shutterW, shutterH, 3);
      ctx.stroke();
      ctx.fillStyle = "#475569";
      ctx.fillRect(shutterX, groundY - 5, shutterW, 5);
      ctx.fillStyle = "#e2e8f0";
      roundRect(ctx, shopX + shopW / 2 - 9, groundY - 12, 18, 4, 2);
      ctx.fill();

      // Hanging "開始前" / "会員先行中" / "休止中" / "本日終了" / "全公演終了" signboard plaque
      const shutterLabel = isAllEnded
        ? "全公演終了"
        : isEndedForDay
          ? "本日終了"
          : isMemberEarly
            ? "会員先行中"
            : isBeforeStart
              ? "開始前"
              : "休止中";
      const plaqueFit = fitBoxWithText(ctx, shutterLabel, {
        minBoxWidth: Math.min(shutterW - 8, 64),
        maxBoxWidth: Math.max(40, shutterW - 4),
        padX: 5,
        baseSize: 10.5,
        minSize: 6.5,
      });
      const plaqueW = plaqueFit.boxWidth;
      const plaqueH = 22;
      const plaqueX = shopX + (shopW - plaqueW) / 2;
      const plaqueY = shutterY + Math.round((shutterH - plaqueH) / 2) - 4;
      const cordInset = Math.min(12, Math.max(6, plaqueW * 0.2));

      ctx.strokeStyle = "#334155";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(plaqueX + cordInset, plaqueY);
      ctx.lineTo(shopX + shopW / 2, plaqueY - 8);
      ctx.lineTo(plaqueX + plaqueW - cordInset, plaqueY);
      ctx.stroke();

      ctx.fillStyle = isEndedForDay || isAllEnded ? "#991b1b" : "#1e293b";
      roundRect(ctx, plaqueX, plaqueY, plaqueW, plaqueH, 5);
      ctx.fill();
      ctx.strokeStyle = "#f8fafc";
      ctx.lineWidth = 1.3;
      ctx.stroke();

      ctx.fillStyle = "#ffffff";
      ctx.font = plaqueFit.font;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(plaqueFit.text, shopX + shopW / 2, plaqueY + plaqueH / 2);

      ctx.restore();
    }

    _drawPausedScene(ctx, plan) {
      const {
        shopX,
        frontGroundY,
        queueLeftX,
        isEndedForDay,
        isAllEnded,
        isBeforeStart,
        isMemberEarly,
      } = plan;
      const isClosedEnded = isEndedForDay || isAllEnded;
      ctx.save();

      // Draw a neat A-frame standing sign ("開始前" / "会員先行中" / "休止中" / "受付終了" / "公演終了") on the empty plaza near the shop
      const standX = Math.max(queueLeftX + 46, shopX - 66);
      const standBaseY = frontGroundY + 2;

      // Ground shadow
      ctx.fillStyle = "rgba(15, 23, 42, 0.14)";
      ctx.beginPath();
      ctx.ellipse(standX, standBaseY, 22, 4.5, 0, 0, Math.PI * 2);
      ctx.fill();

      // A-frame legs
      ctx.strokeStyle = "#475569";
      ctx.lineWidth = 2.4;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(standX - 15, standBaseY);
      ctx.lineTo(standX - 12, standBaseY - 38);
      ctx.moveTo(standX + 15, standBaseY);
      ctx.lineTo(standX + 12, standBaseY - 38);
      ctx.stroke();

      // Signboard panel (sized via measureText, clamped within safe space between left edge and shop)
      const standLabel = isAllEnded
        ? "公演終了"
        : isEndedForDay
          ? "受付終了"
          : isMemberEarly
            ? "会員先行中"
            : isBeforeStart
              ? "開始前"
              : "休止中";
      const maxHalfW = Math.max(26, Math.min(standX - 6, shopX - 6 - standX));
      const maxPanelW = Math.min(84, Math.floor(maxHalfW * 2));
      const closedFit = fitBoxWithText(ctx, "CLOSED", {
        minBoxWidth: 54,
        maxBoxWidth: maxPanelW,
        padX: 5,
        baseSize: 7.5,
        minSize: 5.5,
      });
      const labelFit = fitBoxWithText(ctx, standLabel, {
        minBoxWidth: 54,
        maxBoxWidth: maxPanelW,
        padX: 5,
        baseSize: 10,
        minSize: 6.5,
      });
      const panelW = Math.min(maxPanelW, Math.max(54, closedFit.boxWidth, labelFit.boxWidth));
      const panelH = 30;
      const panelX = standX - panelW / 2;
      const panelY = standBaseY - 39;
      ctx.fillStyle = "#ffffff";
      roundRect(ctx, panelX, panelY, panelW, panelH, 5);
      ctx.fill();
      ctx.strokeStyle = isClosedEnded ? "#dc2626" : "#475569";
      ctx.lineWidth = 1.8;
      ctx.stroke();

      // Top color bar on sign
      ctx.fillStyle = isClosedEnded ? "#dc2626" : "#334155";
      roundRect(ctx, panelX + 2, panelY + 2, panelW - 4, 10, 3);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.font = closedFit.font;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(closedFit.text, standX, panelY + 7);

      ctx.fillStyle = isClosedEnded ? "#991b1b" : "#1e293b";
      ctx.font = labelFit.font;
      ctx.fillText(labelFit.text, standX, panelY + 21);

      // Subtle closed stanchion barrier across the empty queue lane
      const barrierLeft = Math.max(queueLeftX + 8, standX - 140);
      const barrierRight = Math.min(standX - 36, panelX - 8);
      if (barrierRight - barrierLeft >= 48) {
        this._drawBarrier(ctx, {
          x1: barrierLeft,
          x2: barrierRight,
          y: frontGroundY - 2,
        });
      }

      ctx.restore();
    }

    _drawMiniBag(ctx, x, y, color) {
      ctx.fillStyle = color;
      roundRect(ctx, x, y, 11, 12, 2);
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(x + 5.5, y, 3.2, Math.PI, 0);
      ctx.stroke();
    }

    _drawBarrier(ctx, barrier) {
      const { x1, x2, y } = barrier;
      if (x2 <= x1 + 4) return;
      ctx.save();
      // Subtle belt rope between stanchions
      ctx.strokeStyle = "rgba(100, 116, 139, 0.45)";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(x1, y - 9);
      ctx.lineTo(x2, y - 9);
      ctx.stroke();

      // Stanchion posts at both ends (and midpoint if wide)
      const postPositions = [x1, x2];
      if (x2 - x1 > 220) {
        postPositions.push((x1 + x2) / 2);
      }
      ctx.fillStyle = "#475569";
      for (const px of postPositions) {
        ctx.fillRect(px - 1.2, y - 12, 2.4, 12);
        ctx.beginPath();
        ctx.ellipse(px, y, 3.2, 1.2, 0, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    _drawQueue(ctx, plan) {
      const { numRows, barriers, figures, mode, isCalled } = plan;
      const { myNumber } = this.state;

      // Group figures by row for back-to-front rendering interleaved with barriers
      const byRow = Array.from({ length: numRows }, () => []);
      for (const fig of figures) {
        byRow[fig.row].push(fig);
      }

      let selfBubbleMeta = null;

      for (let r = numRows - 1; r >= 0; r--) {
        for (const fig of byRow[r]) {
          const style = personStyle(fig.ticketNum, fig.isSelf);
          let yOffset = 0;
          let armsUp = false;
          if (fig.isSelf && isCalled) {
            const jump = this.reducedMotion ? 0 : Math.abs(Math.sin(this.elapsed * 7.5)) * 14;
            yOffset = -jump;
            armsUp = true;
          } else if (!this.reducedMotion) {
            const amp = fig.isSelf ? 1.8 : 1.2 * fig.scale;
            yOffset = Math.sin(this.elapsed * 3 + fig.slot * 0.65) * amp;
          }

          this._drawPerson(
            ctx,
            fig.x,
            fig.y,
            style,
            yOffset,
            fig.facing,
            false,
            armsUp,
            fig.scale
          );

          if (fig.isSelf) {
            selfBubbleMeta = {
              x: fig.x,
              headTopY: fig.y + yOffset - 50 * fig.scale,
              text: isCalled ? `#${myNumber} 呼出中!` : `あなた #${myNumber}`,
            };
          }
        }

        // Draw barrier in front of row r (between r and r-1)
        if (r > 0) {
          const barrier = barriers[r - 1];
          if (barrier) {
            this._drawBarrier(ctx, barrier);
          }
        }
      }

      // Always draw user's bubble on top of all figures and barriers so it's never occluded
      if (selfBubbleMeta && mode !== "generic") {
        this._drawBubble(
          ctx,
          selfBubbleMeta.x,
          selfBubbleMeta.headTopY - 6,
          selfBubbleMeta.text,
          "#059669",
          plan.width
        );
      }
    }

    _drawFreeEntryScene(ctx, plan, animateEffects) {
      const { figures, queueLeftX, shopX } = plan;
      const travelSpan = Math.max(80, shopX + 12 - queueLeftX);
      const shouldMove = animateEffects && !this.reducedMotion;
      let selfBubbleMeta = null;

      for (const fig of figures) {
        const style = personStyle(fig.ticketNum, fig.isSelf);
        let drawX = fig.x;
        let alpha = 1;
        let yOffset = 0;

        if (shouldMove) {
          const speed = fig.isSelf ? 0.11 : fig.carryingBag ? 0.095 : 0.125;
          const t = (this.elapsed * speed + fig.strollPhase) % 1;
          if (fig.carryingBag) {
            drawX = shopX + 4 - t * travelSpan;
            alpha = t < 0.08 ? t / 0.08 : t > 0.88 ? (1 - t) / 0.12 : 1;
          } else {
            drawX = queueLeftX + t * travelSpan;
            alpha = t < 0.08 ? t / 0.08 : t > 0.86 ? (1 - t) / 0.14 : 1;
          }
          yOffset = -Math.abs(Math.sin(this.elapsed * 7.5 + fig.slot * 1.1)) * 2.8;
        }

        ctx.save();
        ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
        this._drawPerson(
          ctx,
          drawX,
          fig.y,
          style,
          yOffset,
          fig.facing,
          Boolean(fig.carryingBag),
          false,
          fig.scale
        );
        ctx.restore();

        if (fig.isSelf && alpha > 0.35) {
          selfBubbleMeta = {
            x: drawX,
            headTopY: fig.y + yOffset - 50 * fig.scale,
            text: "整理券なしOK!",
          };
        }
      }

      if (selfBubbleMeta) {
        this._drawBubble(
          ctx,
          selfBubbleMeta.x,
          selfBubbleMeta.headTopY - 6,
          selfBubbleMeta.text,
          "#059669",
          plan.width
        );
      }
    }

    _drawInfoPill(ctx, x, y, text, variant, canvasWidth) {
      const w = canvasWidth || this.width;
      const maxPillW = Math.max(60, w - x - 10);
      ctx.save();
      const fit = fitBoxWithText(ctx, text, {
        minBoxWidth: 0,
        maxBoxWidth: maxPillW,
        padX: 7,
        baseSize: 10.5,
        minSize: 6.5,
      });
      const pw = fit.boxWidth;
      const ph = 20;

      if (variant === "free") {
        ctx.fillStyle = "rgba(5, 150, 105, 0.92)";
      } else if (variant === "paused") {
        ctx.fillStyle = "rgba(51, 65, 85, 0.9)";
      } else if (variant === true) {
        ctx.fillStyle = "rgba(15, 23, 42, 0.82)";
      } else {
        ctx.fillStyle = "rgba(255, 255, 255, 0.86)";
      }
      roundRect(ctx, x, y, pw, ph, 10);
      ctx.fill();

      if (!variant) {
        ctx.strokeStyle = "rgba(148, 163, 184, 0.55)";
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      ctx.fillStyle =
        variant === "free" || variant === "paused"
          ? "#ffffff"
          : variant === true
            ? "#fef3c7"
            : "#334155";
      ctx.font = fit.font;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(fit.text, x + fit.padX, y + ph / 2);
      ctx.restore();
    }

    _updateAndDrawEntering(ctx, dt, groundY) {
      const stillActive = [];
      for (const p of this.enteringPeople) {
        if (p.delay > 0) {
          p.delay -= dt;
          stillActive.push(p);
          continue;
        }
        p.x += dt * 70;
        const walkBob = Math.abs(Math.sin(this.elapsed * 12)) * 3;
        const distLeft = p.targetX - p.x;
        const alpha = Math.max(0, Math.min(1, distLeft / 24));
        ctx.save();
        ctx.globalAlpha = alpha;
        this._drawPerson(ctx, p.x, groundY + 2, p.style, -walkBob, 1, false, false, 0.86);
        ctx.restore();
        if (p.x < p.targetX) {
          stillActive.push(p);
        } else {
          this._spawnExiting(p.style);
        }
      }
      this.enteringPeople = stillActive;
    }

    _updateAndDrawExiting(ctx, dt, groundY) {
      const stillActive = [];
      for (const p of this.exitingPeople) {
        p.x -= dt * p.speed;
        const walkBob = Math.abs(Math.sin(this.elapsed * 11)) * 2.5;
        const alpha = p.x < 40 ? Math.max(0, p.x / 40) : 1;
        ctx.save();
        ctx.globalAlpha = alpha;
        this._drawPerson(ctx, p.x, groundY + p.yOffset, p.style, -walkBob, -1, true, false, 0.86);
        ctx.restore();
        if (p.x > -20) {
          stillActive.push(p);
        }
      }
      this.exitingPeople = stillActive;
    }

    _updateAndDrawConfetti(ctx, dt) {
      const stillActive = [];
      for (const c of this.confetti) {
        c.life -= dt;
        if (c.life <= 0) continue;
        c.vy += 210 * dt;
        c.x += c.vx * dt;
        c.y += c.vy * dt;
        c.rot += c.vrot * dt;

        ctx.save();
        ctx.globalAlpha = Math.min(1, c.life);
        ctx.translate(c.x, c.y);
        ctx.rotate(c.rot);
        ctx.fillStyle = c.color;
        ctx.fillRect(-c.size / 2, -c.size / 2, c.size, c.size * 0.6);
        ctx.restore();

        stillActive.push(c);
      }
      this.confetti = stillActive;
    }

    _drawPerson(ctx, x, groundY, style, yOffset, facing, carryingBag, armsUp, scale) {
      const s = scale || 1;
      const y = groundY + yOffset;
      ctx.save();
      ctx.translate(x, y);
      ctx.scale(s, s);

      // Soft ground shadow (with highlight ring for self)
      if (style.isSelf) {
        ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
        ctx.beginPath();
        ctx.ellipse(0, -yOffset / s, 14, 4.6, 0, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = "rgba(15, 23, 42, 0.14)";
      ctx.beginPath();
      ctx.ellipse(0, -yOffset / s, 10, 3.2, 0, 0, Math.PI * 2);
      ctx.fill();

      // Legs
      ctx.strokeStyle = style.pants;
      ctx.lineWidth = 3.2;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-3.5, -13);
      ctx.lineTo(-4.5, -2);
      ctx.moveTo(3.5, -13);
      ctx.lineTo(4.5, -2);
      ctx.stroke();

      // Body / Shirt
      ctx.fillStyle = style.shirt;
      roundRect(ctx, -7.5, -31, 15, 19, 5);
      ctx.fill();
      if (style.isSelf) {
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.8;
        ctx.stroke();
      }

      // Arms
      ctx.strokeStyle = style.shirt;
      ctx.lineWidth = 3;
      ctx.beginPath();
      if (armsUp) {
        ctx.moveTo(-7, -27);
        ctx.lineTo(-13, -38);
        ctx.moveTo(7, -27);
        ctx.lineTo(13, -38);
      } else {
        ctx.moveTo(-7, -26);
        ctx.lineTo(-10, -17);
        ctx.moveTo(7, -26);
        ctx.lineTo(10, -17);
      }
      ctx.stroke();

      // Carrying bag when exiting!
      if (carryingBag) {
        const bagX = facing < 0 ? -17 : 8;
        const bagColor = this.state.kind === "lottery" ? "#f59e0b" : "#4f46e5";
        this._drawMiniBag(ctx, bagX, -19, bagColor);
      }

      // Head
      ctx.fillStyle = style.skin;
      ctx.beginPath();
      ctx.arc(0, -39, 8.2, 0, Math.PI * 2);
      ctx.fill();

      // Hair styles (0..5)
      ctx.fillStyle = style.hair;
      switch (style.hairStyle) {
        case 0: // Short rounded
          ctx.beginPath();
          ctx.arc(0, -40.5, 8.4, Math.PI * 0.95, Math.PI * 2.05);
          ctx.fill();
          break;
        case 1: // Bob
          ctx.beginPath();
          ctx.arc(0, -40, 8.6, Math.PI * 0.8, Math.PI * 2.2);
          ctx.fill();
          ctx.fillRect(-8.5, -40, 3, 7);
          ctx.fillRect(5.5, -40, 3, 7);
          break;
        case 2: // Ponytail
          ctx.beginPath();
          ctx.arc(0, -40.5, 8.3, Math.PI, Math.PI * 2);
          ctx.fill();
          ctx.beginPath();
          ctx.arc(-facing * 8, -41, 4, 0, Math.PI * 2);
          ctx.fill();
          break;
        case 3: // Spiky
          ctx.beginPath();
          ctx.moveTo(-8, -40);
          ctx.lineTo(-5, -50);
          ctx.lineTo(-1, -45);
          ctx.lineTo(2, -51);
          ctx.lineTo(6, -45);
          ctx.lineTo(8.5, -40);
          ctx.closePath();
          ctx.fill();
          break;
        case 4: // Cap
          ctx.fillStyle = style.isSelf ? "#047857" : style.shirt;
          ctx.beginPath();
          ctx.arc(0, -41, 8.5, Math.PI, Math.PI * 2);
          ctx.fill();
          ctx.fillRect(facing > 0 ? -2 : -11, -42.5, 13, 3);
          break;
        default: // Twin puffs
          ctx.beginPath();
          ctx.arc(0, -40.5, 8.3, Math.PI, Math.PI * 2);
          ctx.fill();
          ctx.beginPath();
          ctx.arc(-8, -43, 3.2, 0, Math.PI * 2);
          ctx.arc(8, -43, 3.2, 0, Math.PI * 2);
          ctx.fill();
          break;
      }

      // Eyes (looking toward facing direction)
      ctx.fillStyle = "#0f172a";
      const eyeOffset = facing * 2.2;
      ctx.beginPath();
      ctx.arc(eyeOffset - 1.5, -38.5, 1.1, 0, Math.PI * 2);
      ctx.arc(eyeOffset + 2.5, -38.5, 1.1, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore();
    }

    _drawBubble(ctx, x, y, text, bgColor, canvasWidth) {
      const w = canvasWidth || this.width;
      const margin = 6;
      const maxBubbleW = Math.max(56, w - margin * 2);
      ctx.save();
      const fit = fitBoxWithText(ctx, text, {
        minBoxWidth: 0,
        maxBoxWidth: maxBubbleW,
        padX: 7,
        baseSize: 11,
        minSize: 6.5,
      });
      const bw = fit.boxWidth;
      const bh = 21;
      const bx = Math.max(margin, Math.min(w - bw - margin, x - bw / 2));
      const by = Math.max(30, y - bh);

      // Subtle white outline so bubble pops against crowd/shop
      ctx.fillStyle = bgColor;
      roundRect(ctx, bx, by, bw, bh, 9);
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      // Pointer triangle clamped within bubble bounds
      const tipX = Math.max(bx + 8, Math.min(bx + bw - 8, x));
      ctx.fillStyle = bgColor;
      ctx.beginPath();
      ctx.moveTo(tipX - 4, by + bh - 1);
      ctx.lineTo(tipX + 4, by + bh - 1);
      ctx.lineTo(tipX, by + bh + 5);
      ctx.closePath();
      ctx.fill();

      ctx.fillStyle = "#ffffff";
      ctx.font = fit.font;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(fit.text, bx + bw / 2, by + bh / 2);
      ctx.restore();
    }
  }

  return {
    QueueLayout: {
      MAX_DISPLAY_QUEUE,
      formatPeoplePerFigure,
      computeQueuePlan,
      formatCanvasFont,
      fitTextToWidth,
      fitBoxWithText,
    },
    QueueCanvasRenderer,
  };
});
