/**
 * Admin manual state input UI controller.
 * Security: X-Admin-Token is retained strictly in page memory and never stored in browser storage.
 */
(function () {
  "use strict";

  let adminToken = "";
  let currentPlaces = { lottery: "", goods: "" };
  let lastFetchedUpdatedAtMs = 0;

  const el = {
    form: document.getElementById("admin-state-form"),
    tokenInput: document.getElementById("admin-token-input"),
    roundInput: document.getElementById("round-input"),
    btnReload: document.getElementById("btn-reload-state"),
    btnSubmit: document.getElementById("btn-submit-state"),
    currentMeta: document.getElementById("admin-current-meta"),
    feedback: document.getElementById("admin-feedback"),
    lottery: {
      calledUpTo: document.getElementById("lottery-called-up-to"),
      distributionEnded: document.getElementById("lottery-distribution-ended"),
      guidanceEnded: document.getElementById("lottery-guidance-ended"),
      salesEnded: document.getElementById("lottery-sales-ended"),
    },
    goods: {
      calledUpTo: document.getElementById("goods-called-up-to"),
      distributionEnded: document.getElementById("goods-distribution-ended"),
      guidanceEnded: document.getElementById("goods-guidance-ended"),
      salesEnded: document.getElementById("goods-sales-ended"),
    },
  };

  function setFeedback(message, type) {
    if (!el.feedback) return;
    if (!message) {
      el.feedback.textContent = "";
      el.feedback.className = "admin-feedback hidden";
      return;
    }
    el.feedback.textContent = message;
    el.feedback.className =
      type === "error"
        ? "admin-feedback is-error"
        : type === "ok"
          ? "admin-feedback is-ok"
          : "admin-feedback";
  }

  function parseNonNegativeInt(raw) {
    const trimmed = String(raw == null ? "" : raw).trim();
    if (!/^\d+$/.test(trimmed)) return null;
    const n = Number.parseInt(trimmed, 10);
    return Number.isSafeInteger(n) && n >= 0 ? n : null;
  }

  function formatJstLabel(iso) {
    if (!iso) return "--:--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--:--";
    return d.toLocaleString("ja-JP", {
      timeZone: "Asia/Tokyo",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function applyStateToForm(data) {
    if (!data || !data.ready || !data.kinds) {
      if (el.currentMeta) {
        el.currentMeta.textContent = "初期状態（データ未取得）";
      }
      return;
    }

    if (el.roundInput && Number.isInteger(data.round)) {
      el.roundInput.value = String(data.round);
    }

    let maxUpdatedMs = Date.parse(data.updatedAt || "") || 0;
    for (const kind of ["lottery", "goods"]) {
      const ks = data.kinds[kind];
      const refs = el[kind];
      if (!ks || !refs) continue;
      if (refs.calledUpTo) refs.calledUpTo.value = String(ks.calledUpTo ?? 0);
      if (refs.distributionEnded) refs.distributionEnded.checked = Boolean(ks.distributionEnded);
      if (refs.guidanceEnded) refs.guidanceEnded.checked = Boolean(ks.guidanceEnded);
      if (refs.salesEnded) refs.salesEnded.checked = Boolean(ks.salesEnded);
      currentPlaces[kind] = typeof ks.place === "string" ? ks.place : "";
      const kMs = Date.parse(ks.updatedAt || "") || 0;
      if (kMs > maxUpdatedMs) maxUpdatedMs = kMs;
    }
    lastFetchedUpdatedAtMs = maxUpdatedMs;

    if (el.currentMeta) {
      const staleLabel = data.stale ? " [stale]" : "";
      el.currentMeta.textContent = `第${data.round}回 / 更新 ${formatJstLabel(data.updatedAt)}${staleLabel}`;
    }
  }

  async function loadCurrentState() {
    try {
      const resp = await fetch("./api/state", { cache: "no-store" });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = await resp.json();
      applyStateToForm(data);
    } catch (err) {
      if (el.currentMeta) {
        el.currentMeta.textContent = "現在状態の取得に失敗しました";
      }
      setFeedback(`現在状態の取得に失敗しました: ${err && err.message ? err.message : err}`, "error");
    }
  }

  function buildPayload() {
    const round = parseNonNegativeInt(el.roundInput ? el.roundInput.value : "");
    if (round === null) {
      return { error: "回次（round）は0以上の整数で入力してください。" };
    }

    const kinds = {};
    const effectiveMs = Math.max(Date.now(), lastFetchedUpdatedAtMs + 1000);
    const updatedAtIso = new Date(effectiveMs).toISOString();

    for (const kind of ["goods", "lottery"]) {
      const refs = el[kind];
      const calledUpTo = parseNonNegativeInt(refs && refs.calledUpTo ? refs.calledUpTo.value : "");
      if (calledUpTo === null) {
        return {
          error: `${kind === "lottery" ? "インチキくじ" : "グッズストア"}の呼出済み番号は0以上の整数で入力してください。`,
        };
      }
      kinds[kind] = {
        calledUpTo,
        distributionEnded: Boolean(refs && refs.distributionEnded && refs.distributionEnded.checked),
        guidanceEnded: Boolean(refs && refs.guidanceEnded && refs.guidanceEnded.checked),
        salesEnded: Boolean(refs && refs.salesEnded && refs.salesEnded.checked),
        updatedAt: updatedAtIso,
        place: currentPlaces[kind] || "",
      };
    }

    return {
      payload: {
        schemaVersion: 1,
        round,
        kinds,
        updatedAt: updatedAtIso,
      },
    };
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setFeedback("", "");

    const token = adminToken.trim();
    if (!token) {
      setFeedback("X-Admin-Token を入力してください。", "error");
      if (el.tokenInput && typeof el.tokenInput.focus === "function") {
        el.tokenInput.focus();
      }
      return;
    }

    const built = buildPayload();
    if (built.error) {
      setFeedback(built.error, "error");
      return;
    }

    if (el.btnSubmit) el.btnSubmit.disabled = true;
    try {
      const resp = await fetch("./api/admin/state", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Admin-Token": token,
        },
        body: JSON.stringify(built.payload),
      });
      const body = await resp.json().catch(() => ({}));

      if (resp.status === 401) {
        setFeedback("認証エラー（401）: X-Admin-Token が一致しません。", "error");
        return;
      }
      if (!resp.ok) {
        setFeedback(
          `送信エラー（${resp.status}）: ${body.detail || "入力内容をご確認ください。"}`,
          "error"
        );
        return;
      }

      if (body.accepted) {
        const changed = Array.isArray(body.changedKinds) && body.changedKinds.length
          ? body.changedKinds.join(", ")
          : "なし";
        setFeedback(
          `更新を反映しました（round=${body.round}, reason=${body.reason}, changed=${changed}）。`,
          "ok"
        );
        await loadCurrentState();
      } else {
        setFeedback(
          `サーバーで拒否されました（accepted=false, reason=${body.reason || "rejected"}）。`,
          "error"
        );
      }
    } catch (err) {
      setFeedback(`通信エラーが発生しました: ${err && err.message ? err.message : err}`, "error");
    } finally {
      if (el.btnSubmit) el.btnSubmit.disabled = false;
    }
  }

  function bindEvents() {
    if (el.tokenInput) {
      el.tokenInput.addEventListener("input", () => {
        adminToken = el.tokenInput.value;
      });
    }
    if (el.btnReload) {
      el.btnReload.addEventListener("click", () => {
        setFeedback("", "");
        loadCurrentState();
      });
    }
    if (el.form) {
      el.form.addEventListener("submit", handleSubmit);
    }
  }

  function init() {
    bindEvents();
    loadCurrentState();
  }

  init();
})();
