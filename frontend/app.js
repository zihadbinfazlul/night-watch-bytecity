(function () {
  "use strict";

  const cfg = window.NIGHT_WATCH_CONFIG || {};
  const TIMEOUT_MS = Number(cfg.requestTimeoutMs) > 0 ? Number(cfg.requestTimeoutMs) : 10000;

  const apiInput = document.getElementById("api-base-url");
  const checkHealthBtn = document.getElementById("check-health-btn");
  const healthStatusEl = document.getElementById("health-status");
  const configNoteEl = document.getElementById("config-note");

  const sessionIdInput = document.getElementById("session-id");
  const startBtn = document.getElementById("btn-start-session");
  const safeBtn = document.getElementById("btn-safe-transfer");
  const holdBtn = document.getElementById("btn-hold-transfer");
  const resetBtn = document.getElementById("btn-reset-session");
  const feedbackEl = document.getElementById("action-feedback");
  const responseMetaEl = document.getElementById("response-meta");
  const responseOutputEl = document.getElementById("response-output");

  let inFlight = false;
  let sessionStarted = false;
  let sentSeq2 = false;
  let sentSeq3 = false;

  function isLocalHost(hostname) {
    return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1";
  }

  function resolveInitialBaseUrl() {
    const params = new URLSearchParams(window.location.search);
    const queryApi = params.get("api");
    if (queryApi) {
      return queryApi.trim().replace(/\/+$/, "");
    }
    if (cfg.productionApiBaseUrl && String(cfg.productionApiBaseUrl).trim()) {
      return String(cfg.productionApiBaseUrl).trim().replace(/\/+$/, "");
    }
    if (isLocalHost(window.location.hostname) && cfg.developmentApiBaseUrl) {
      return String(cfg.developmentApiBaseUrl).trim().replace(/\/+$/, "");
    }
    return "";
  }

  function validateApiBaseUrl(rawValue) {
    const trimmed = String(rawValue || "").trim().replace(/\/+$/, "");
    if (!trimmed) {
      return { ok: false, error: "Enter a backend URL before sending requests." };
    }
    let parsed;
    try {
      parsed = new URL(trimmed);
    } catch (_err) {
      return { ok: false, error: "Enter a valid URL (for example https://your-service.up.railway.app)." };
    }
    const localFrontend = isLocalHost(window.location.hostname) || window.location.protocol === "file:";
    if (!localFrontend && parsed.protocol !== "https:") {
      return { ok: false, error: "Production frontends must connect to an HTTPS backend URL." };
    }
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return { ok: false, error: "Only HTTP/HTTPS URLs are supported." };
    }
    return { ok: true, url: parsed.origin };
  }

  function newSessionId() {
    const rand = Math.random().toString(16).slice(2, 10).toUpperCase();
    return "S-UI-" + rand;
  }

  function syncButtons() {
    checkHealthBtn.disabled = inFlight;
    startBtn.disabled = inFlight || sessionStarted;
    safeBtn.disabled = inFlight || !sessionStarted || sentSeq2;
    holdBtn.disabled = inFlight || !sessionStarted || !sentSeq2 || sentSeq3;
    resetBtn.disabled = inFlight;
  }

  function setHealthStatus(kind, message) {
    healthStatusEl.className = "status-pill status-" + kind;
    healthStatusEl.textContent = message;
  }

  function setFeedback(message, isError) {
    feedbackEl.textContent = message;
    feedbackEl.style.color = isError ? "#fca5a5" : "#6ee7b7";
  }

  async function fetchWithTimeout(url, options) {
    const controller = new AbortController();
    const timer = window.setTimeout(function () {
      controller.abort();
    }, TIMEOUT_MS);
    const started = performance.now();
    try {
      const response = await fetch(url, Object.assign({}, options, { signal: controller.signal }));
      const elapsedMs = Math.round(performance.now() - started);
      let data = null;
      try {
        data = await response.json();
      } catch (_parseErr) {
        data = null;
      }
      return { response: response, data: data, elapsedMs: elapsedMs };
    } finally {
      window.clearTimeout(timer);
    }
  }

  function describeRequestError(err) {
    if (err && err.name === "AbortError") {
      return "Request timed out after " + TIMEOUT_MS + " ms.";
    }
    return "Network or CORS error: unable to reach the backend.";
  }

  async function checkHealth() {
    if (inFlight) return;
    const check = validateApiBaseUrl(apiInput.value);
    if (!check.ok) {
      setHealthStatus("error", check.error);
      return;
    }

    inFlight = true;
    syncButtons();
    setHealthStatus("loading", "Checking /health...");

    try {
      const result = await fetchWithTimeout(check.url + "/health", {
        method: "GET",
        headers: { Accept: "application/json" },
      });
      if (result.response.ok && result.data && result.data.status === "ok") {
        setHealthStatus("ok", "Healthy (HTTP 200) · " + result.elapsedMs + " ms");
      } else {
        setHealthStatus(
          "error",
          "Backend returned HTTP " + result.response.status + " instead of {\"status\":\"ok\"}."
        );
      }
    } catch (err) {
      setHealthStatus("error", describeRequestError(err));
    } finally {
      inFlight = false;
      syncButtons();
    }
  }

  async function postEvent(seq, eventPayload, onSuccess) {
    if (inFlight) return;
    const check = validateApiBaseUrl(apiInput.value);
    if (!check.ok) {
      setFeedback(check.error, true);
      return;
    }

    inFlight = true;
    syncButtons();
    setFeedback("Sending seq " + seq + " (" + eventPayload.type + ")...", false);

    try {
      const result = await fetchWithTimeout(check.url + "/decide", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(eventPayload),
      });

      responseMetaEl.textContent = "HTTP " + result.response.status + " · " + result.elapsedMs + " ms";
      responseOutputEl.textContent = result.data
        ? JSON.stringify(result.data, null, 2)
        : "Non-JSON response received.";

      if (result.response.ok && result.data) {
        onSuccess(result.data);
        setFeedback(
          eventPayload.type + " -> " + (result.data.decision || "OK") + " (HTTP " + result.response.status + ")",
          false
        );
      } else {
        const code = result.data && result.data.error ? result.data.error : "REQUEST_FAILED";
        setFeedback("Rejected with HTTP " + result.response.status + " (" + code + ").", true);
      }
    } catch (err) {
      responseMetaEl.textContent = "Request failed";
      setFeedback(describeRequestError(err), true);
    } finally {
      inFlight = false;
      syncButtons();
    }
  }

  const demoCustomer = {
    id: "C-113",
    segment: "SALARIED",
    age_band: "26-35",
    account_age_days: 1460,
    last_active_days: 1,
    avg_monthly_out: 30000,
    home_geo: "Rajshahi",
  };

  function buildEnvelope(seq, type, ts) {
    return {
      session_id: sessionIdInput.value,
      seq: seq,
      type: type,
      ts: ts,
      received_at: ts,
    };
  }

  startBtn.addEventListener("click", function () {
    const payload = Object.assign(buildEnvelope(1, "SESSION_START", "2026-12-10T22:30:00+06:00"), {
      config: {
        night_start: "2026-12-10T22:30:00+06:00",
        night_end: "2026-12-11T04:00:00+06:00",
        hold_capacity_per_hour: 5,
        gap_timeout_ms: 1500,
        accounts: [{ account_id: "A-113", customer_id: "C-113", balance: 80000 }],
        rules: {
          version: "R-UI-1",
          default: { decision: "APPROVE", reason: "NONE" },
          rules: [
            {
              id: "R-BIG-OUT",
              priority: 10,
              enabled: true,
              text: "If the amount is at least 50000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.",
            },
          ],
        },
      },
    });
    postEvent(1, payload, function () {
      sessionStarted = true;
    });
  });

  safeBtn.addEventListener("click", function () {
    const payload = Object.assign(buildEnvelope(2, "TRANSFER", "2026-12-10T22:35:00+06:00"), {
      customer: demoCustomer,
      account_id: "A-113",
      amount: 10000,
      rail: "NPSB",
      device_id: "D-ff02",
      geo: "Rajshahi",
      counterparty: {
        account_id: "X-771",
        bank: "Eastern Bank",
        name: "Rakib Traders",
        first_seen: null,
      },
      memo: "grocery bill",
    });
    postEvent(2, payload, function () {
      sentSeq2 = true;
    });
  });

  holdBtn.addEventListener("click", function () {
    const payload = Object.assign(buildEnvelope(3, "TRANSFER", "2026-12-10T22:40:00+06:00"), {
      customer: demoCustomer,
      account_id: "A-113",
      amount: 60000,
      rail: "NPSB",
      device_id: "D-ff02",
      geo: "Dhaka",
      counterparty: {
        account_id: "X-771",
        bank: "Eastern Bank",
        name: "Rakib Traders",
        first_seen: null,
      },
      memo: "urgent transfer",
    });
    postEvent(3, payload, function () {
      sentSeq3 = true;
    });
  });

  resetBtn.addEventListener("click", function () {
    if (inFlight) return;
    sessionIdInput.value = newSessionId();
    sessionStarted = false;
    sentSeq2 = false;
    sentSeq3 = false;
    responseMetaEl.textContent = "";
    responseOutputEl.textContent = "New session ready. Click Start Night (seq 1).";
    setFeedback("Ready with fresh session " + sessionIdInput.value + ".", false);
    syncButtons();
  });

  checkHealthBtn.addEventListener("click", checkHealth);

  apiInput.value = resolveInitialBaseUrl();
  sessionIdInput.value = newSessionId();
  if (isLocalHost(window.location.hostname)) {
    configNoteEl.textContent = "Local development mode detected. Update frontend/config.js with your Railway HTTPS URL for production.";
  } else {
    configNoteEl.textContent = "Production mode: configure productionApiBaseUrl in frontend/config.js with your Railway HTTPS URL.";
  }
  syncButtons();
})();

