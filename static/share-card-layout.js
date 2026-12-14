/**
 * Pure layout calculation for the 1200x630 share card PNG.
 * Ensures the embedded queue canvas preserves its natural aspect ratio
 * without vertical squashing or horizontal stretching.
 *
 * Works both in the browser (window.ShareCardLayout) and in Node.js (module.exports).
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.ShareCardLayout = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DEFAULT_CARD_WIDTH = 1200;
  const DEFAULT_CARD_HEIGHT = 630;
  const DEFAULT_SLOT = Object.freeze({
    x: 48,
    y: 298,
    width: 1104,
    height: 260,
    radius: 18,
  });

  /**
   * Compute an aspect-ratio-preserving destination rectangle (contain fit)
   * centered inside the target box.
   *
   * @param {number} srcWidth  Source canvas pixel width (> 0)
   * @param {number} srcHeight Source canvas pixel height (> 0)
   * @param {{ x: number, y: number, width: number, height: number }} box Target box
   * @returns {{ x: number, y: number, width: number, height: number, scale: number }}
   */
  function computeAspectFitRect(srcWidth, srcHeight, box) {
    if (
      !Number.isFinite(srcWidth) ||
      !Number.isFinite(srcHeight) ||
      srcWidth <= 0 ||
      srcHeight <= 0
    ) {
      throw new Error("srcWidth and srcHeight must be positive finite numbers");
    }
    if (
      !box ||
      !Number.isFinite(box.width) ||
      !Number.isFinite(box.height) ||
      box.width <= 0 ||
      box.height <= 0
    ) {
      throw new Error("box width and height must be positive finite numbers");
    }

    const scale = Math.min(box.width / srcWidth, box.height / srcHeight);
    const width = srcWidth * scale;
    const height = srcHeight * scale;
    const x = box.x + (box.width - width) / 2;
    const y = box.y + (box.height - height) / 2;

    return { x, y, width, height, scale };
  }

  /**
   * Compute the ideal logical dimensions for rendering a dedicated export canvas
   * that matches the share card slot's exact aspect ratio.
   *
   * @param {{ width: number, height: number }} [slot]
   * @param {number} [logicalHeight=224]
   * @returns {{ width: number, height: number }}
   */
  function computeExportCanvasSize(slot, logicalHeight) {
    const targetSlot = slot || DEFAULT_SLOT;
    const h = Number.isFinite(logicalHeight) && logicalHeight > 0 ? logicalHeight : 224;
    const w = Math.round(h * (targetSlot.width / targetSlot.height));
    return { width: w, height: h };
  }

  /**
   * Compute full share card layout coordinates for a given source canvas size.
   *
   * @param {number} srcWidth
   * @param {number} srcHeight
   * @param {number} [cardWidth=1200]
   * @param {number} [cardHeight=630]
   */
  function computeShareCardLayout(srcWidth, srcHeight, cardWidth, cardHeight) {
    const cw = cardWidth || DEFAULT_CARD_WIDTH;
    const ch = cardHeight || DEFAULT_CARD_HEIGHT;
    const canvasFrame = {
      x: DEFAULT_SLOT.x,
      y: DEFAULT_SLOT.y,
      width: cw - DEFAULT_SLOT.x * 2,
      height: DEFAULT_SLOT.height,
      radius: DEFAULT_SLOT.radius,
    };
    const canvasDrawRect = computeAspectFitRect(srcWidth, srcHeight, canvasFrame);

    return {
      cardWidth: cw,
      cardHeight: ch,
      canvasFrame,
      canvasDrawRect,
    };
  }

  /**
   * Format a CSS font string for Canvas 2D contexts.
   */
  function formatCanvasFont(sizePx, weight, family) {
    const rounded = Math.round(sizePx * 10) / 10;
    const w = weight === undefined || weight === null ? "bold" : String(weight);
    const f = family || "sans-serif";
    return `${w ? `${w} ` : ""}${rounded}px ${f}`;
  }

  /**
   * Measure text with ctx.measureText and shrink font size down to minSize
   * until it fits within maxWidth. Falls back to ellipsis truncation only if
   * the text still exceeds maxWidth at minSize.
   */
  function fitTextToWidth(ctx, text, options) {
    const opts = options || {};
    const str = String(text == null ? "" : text);
    const limit = Math.max(1, Number.isFinite(opts.maxWidth) ? opts.maxWidth : 100);
    const baseSize = Number.isFinite(opts.baseSize) && opts.baseSize > 0 ? opts.baseSize : 12;
    const minSize = Number.isFinite(opts.minSize) && opts.minSize > 0 ? Math.min(baseSize, opts.minSize) : 6;
    const weight = opts.weight === undefined ? "bold" : opts.weight;
    const family = opts.family || "sans-serif";

    let size = baseSize;
    let font = formatCanvasFont(size, weight, family);
    ctx.font = font;
    let width = ctx.measureText(str).width;

    if (width > limit && size > minSize) {
      size = Math.max(minSize, Math.floor(size * (limit / width) * 2) / 2);
      font = formatCanvasFont(size, weight, family);
      ctx.font = font;
      width = ctx.measureText(str).width;

      while (width > limit && size > minSize) {
        size = Math.max(minSize, Math.round((size - 0.5) * 10) / 10);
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

  /**
   * Fit text into a horizontal box that can expand between minBoxWidth and maxBoxWidth,
   * shrinking font size when the text would exceed maxBoxWidth - padX * 2.
   */
  function fitBoxWithText(ctx, text, options) {
    const opts = options || {};
    const padX = Number.isFinite(opts.padX) && opts.padX >= 0 ? opts.padX : 8;
    const maxW = Math.max(padX * 2 + 4, Number.isFinite(opts.maxBoxWidth) ? opts.maxBoxWidth : 100);
    const minW = Math.min(maxW, Math.max(0, Number.isFinite(opts.minBoxWidth) ? opts.minBoxWidth : 0));
    const maxTextW = Math.max(1, maxW - padX * 2);

    const fitted = fitTextToWidth(ctx, text, {
      maxWidth: maxTextW,
      baseSize: opts.baseSize,
      minSize: opts.minSize,
      weight: opts.weight,
      family: opts.family,
    });
    const boxWidth = Math.min(maxW, Math.max(minW, Math.ceil(fitted.width) + padX * 2));

    return {
      text: fitted.text,
      fontSize: fitted.fontSize,
      font: fitted.font,
      width: fitted.width,
      boxWidth,
      padX,
    };
  }

  /**
   * Compute measured, overflow-safe text and pill geometry for the 1200x630 share card.
   */
  function computeShareCardTextLayout(ctx, params) {
    const p = params || {};
    const cardWidth = p.cardWidth || DEFAULT_CARD_WIDTH;
    const marginX = 48;
    const contentWidth = cardWidth - marginX * 2;
    const rightEdge = cardWidth - marginX;

    // 1. Header pills (expand width to fit text cleanly, shrinking font only if hitting maxBoxWidth)
    const pillY = 42;
    const pillH = 36;
    const pillR = 18;
    const pillGap = 14;
    const unofficialLabel = p.unofficialLabel || "非公式ファンメイド";
    const kindLabel = p.kindLabel || "";
    const metaLabel = p.metaLabel || "";

    const unofficialFit = fitBoxWithText(ctx, unofficialLabel, {
      minBoxWidth: 196,
      maxBoxWidth: Math.min(320, Math.floor(contentWidth * 0.34)),
      padX: 18,
      baseSize: 20,
      minSize: 12,
      weight: "bold",
    });
    const unofficialPill = {
      x: marginX,
      y: pillY,
      width: unofficialFit.boxWidth,
      height: pillH,
      radius: pillR,
      centerX: marginX + unofficialFit.boxWidth / 2,
      centerY: pillY + pillH / 2,
      text: unofficialFit.text,
      font: unofficialFit.font,
      fontSize: unofficialFit.fontSize,
      textWidth: unofficialFit.width,
      boxWidth: unofficialFit.boxWidth,
      padX: unofficialFit.padX,
    };

    const kindX = unofficialPill.x + unofficialPill.width + pillGap;
    const kindMaxBoxW = Math.max(120, Math.min(300, Math.floor(contentWidth * 0.3)));
    const kindFit = fitBoxWithText(ctx, kindLabel, {
      minBoxWidth: 168,
      maxBoxWidth: kindMaxBoxW,
      padX: 18,
      baseSize: 20,
      minSize: 12,
      weight: "bold",
    });
    const kindPill = {
      x: kindX,
      y: pillY,
      width: kindFit.boxWidth,
      height: pillH,
      radius: pillR,
      centerX: kindX + kindFit.boxWidth / 2,
      centerY: pillY + pillH / 2,
      text: kindFit.text,
      font: kindFit.font,
      fontSize: kindFit.fontSize,
      textWidth: kindFit.width,
      boxWidth: kindFit.boxWidth,
      padX: kindFit.padX,
    };

    // 2. Top-right round / time meta (never collides with kindPill)
    const metaGap = 16;
    const metaMaxW = Math.max(100, rightEdge - (kindPill.x + kindPill.width + metaGap));
    const metaFit = fitTextToWidth(ctx, metaLabel, {
      maxWidth: metaMaxW,
      baseSize: 22,
      minSize: 12,
      weight: "600",
    });
    const metaText = {
      x: rightEdge,
      y: pillY + pillH / 2,
      maxWidth: metaMaxW,
      ...metaFit,
    };

    // 3. Headline callout
    const headlineFit = fitTextToWidth(ctx, p.headline || "", {
      maxWidth: contentWidth,
      baseSize: 72,
      minSize: 24,
      weight: "900",
    });
    const headline = {
      x: marginX,
      y: 142,
      maxWidth: contentWidth,
      ...headlineFit,
    };

    // 4. Sub-stats box
    const statsBox = {
      x: marginX,
      y: 196,
      width: contentWidth,
      height: 80,
      radius: 16,
      padX: 28,
    };
    const statsMaxW = statsBox.width - statsBox.padX * 2;
    const statsFit = fitTextToWidth(ctx, p.statsText || "", {
      maxWidth: statsMaxW,
      baseSize: 28,
      minSize: 13,
      weight: "bold",
    });
    const statsText = {
      x: statsBox.x + statsBox.padX,
      y: statsBox.y + statsBox.height / 2,
      maxWidth: statsMaxW,
      ...statsFit,
    };

    // 5. Footer disclaimer (left) and URL (right) with guaranteed non-overlapping gap
    const footerY = 594;
    const footerGap = 24;
    const urlMaxW = Math.floor(contentWidth * 0.36);
    const footerUrlFit = fitTextToWidth(ctx, p.footerUrl || "zyuuuukak1n.dev/dai2-seiriken/", {
      maxWidth: urlMaxW,
      baseSize: 19,
      minSize: 11,
      weight: "600",
    });
    const footerUrl = {
      x: rightEdge,
      y: footerY,
      maxWidth: urlMaxW,
      ...footerUrlFit,
    };

    const disclaimerMaxW = Math.max(180, contentWidth - footerUrl.width - footerGap);
    const footerDisclaimerFit = fitTextToWidth(
      ctx,
      p.footerDisclaimer || "※ 列の様子はイメージです / 推定は目安であり保証するものではありません",
      {
        maxWidth: disclaimerMaxW,
        baseSize: 19,
        minSize: 10,
        weight: "600",
      }
    );
    const footerDisclaimer = {
      x: marginX,
      y: footerY,
      maxWidth: disclaimerMaxW,
      ...footerDisclaimerFit,
    };

    return {
      cardWidth,
      marginX,
      contentWidth,
      unofficialPill,
      kindPill,
      metaText,
      headline,
      statsBox,
      statsText,
      footerDisclaimer,
      footerUrl,
    };
  }

  return {
    DEFAULT_CARD_WIDTH,
    DEFAULT_CARD_HEIGHT,
    DEFAULT_SLOT,
    computeAspectFitRect,
    computeExportCanvasSize,
    computeShareCardLayout,
    formatCanvasFont,
    fitTextToWidth,
    fitBoxWithText,
    computeShareCardTextLayout,
  };
});
