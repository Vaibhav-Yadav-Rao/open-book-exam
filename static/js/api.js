/* Shared API client & formatting helpers */
window.AppState = {
  token: localStorage.getItem("openbook_token") || localStorage.getItem("aether_token") || null,
  user: null,
  activeView: "home",
  publicData: { exams: [], subjects: [], stats: {} },
};

function setAuthToken(token) {
  window.AppState.token = token;
  if (token) {
    localStorage.setItem("openbook_token", token);
    localStorage.removeItem("aether_token");
  } else {
    localStorage.removeItem("openbook_token");
    localStorage.removeItem("aether_token");
  }
}

function initTheme() {
  const saved = localStorage.getItem("openbook_theme") || "dark";
  applyTheme(saved);
}

function applyTheme(theme) {
  const mode = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", mode);
  localStorage.setItem("openbook_theme", mode);
  const lbl = document.getElementById("theme-toggle-label");
  if (lbl) lbl.textContent = mode === "light" ? "Dark Mode" : "Light Mode";
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  applyTheme(current === "dark" ? "light" : "dark");
}

let _activeReqCount = 0;
let _pillDelayTimer = null;
let _lastActionTrigger = { el: null, ts: 0 };
const _inFlightMutations = new Set();

if (typeof document !== "undefined") {
  document.addEventListener(
    "click",
    (ev) => {
      const btn = ev.target?.closest?.("button, [role='button']");
      if (btn && !btn.disabled) {
        _lastActionTrigger = { el: btn, ts: Date.now() };
      }
    },
    true
  );
  document.addEventListener(
    "submit",
    (ev) => {
      const subBtn = ev.submitter || ev.target?.querySelector?.("button[type='submit'], button:not([type])");
      if (subBtn && !subBtn.disabled) {
        _lastActionTrigger = { el: subBtn, ts: Date.now() };
      }
    },
    true
  );
}

function _inferLoadingText(method, path) {
  if (path.includes("/auth/")) return "Authenticating...";
  if (path.includes("/submit") || path.includes("/evaluate")) return "Submitting answers...";
  if (path.includes("/import/")) return "Processing import...";
  if (path.includes("/export")) return "Preparing JSON download...";
  if (path.includes("/analytics")) return "Loading analytics...";
  if (method === "GET") return "Loading...";
  if (method === "DELETE") return "Deleting...";
  return "Saving changes...";
}

function _beginUiLoading(labelText) {
  _activeReqCount += 1;
  const bar = document.getElementById("top-loading-bar");
  if (bar) bar.classList.add("active");
  const txt = document.getElementById("global-loading-text");
  if (txt && labelText) txt.textContent = labelText;
  if (!_pillDelayTimer) {
    _pillDelayTimer = setTimeout(() => {
      _pillDelayTimer = null;
      if (_activeReqCount > 0) {
        document.getElementById("global-loading-pill")?.classList.remove("hidden");
      }
    }, 180);
  }
}

function _endUiLoading() {
  _activeReqCount = Math.max(0, _activeReqCount - 1);
  if (_activeReqCount === 0) {
    if (_pillDelayTimer) {
      clearTimeout(_pillDelayTimer);
      _pillDelayTimer = null;
    }
    document.getElementById("top-loading-bar")?.classList.remove("active");
    document.getElementById("global-loading-pill")?.classList.add("hidden");
  }
}

function _lockTriggerButton() {
  const { el, ts } = _lastActionTrigger;
  _lastActionTrigger = { el: null, ts: 0 };
  if (!el || !el.isConnected || Date.now() - ts > 350 || el.dataset.loadingLocked === "1") {
    return null;
  }
  if (el.id === "nav-hamburger-btn" || el.id === "theme-toggle-btn") return null;
  el.dataset.loadingLocked = "1";
  const wasDisabled = Boolean(el.disabled);
  const origHtml = el.innerHTML;
  el.disabled = true;
  el.classList.add("is-loading");
  el.innerHTML = `<span class="btn-spinner"></span><span>Working...</span>`;
  return () => {
    if (el.isConnected) {
      el.innerHTML = origHtml;
      el.classList.remove("is-loading");
      el.disabled = wasDisabled;
    }
    delete el.dataset.loadingLocked;
  };
}

async function apiRequest(method, path, body = null, reqOpts = {}) {
  const isSilent =
    Boolean(reqOpts.silent) ||
    path === "/api/admin/badges" ||
    path.endsWith("/save") ||
    path.endsWith("/status");

  const mutKey = method !== "GET" ? `${method}:${path}` : null;
  if (!isSilent && mutKey && _inFlightMutations.has(mutKey)) {
    throw new Error("Request already in progress. Please wait...");
  }

  const headers = { "Content-Type": "application/json" };
  if (window.AppState.token) {
    headers["Authorization"] = `Bearer ${window.AppState.token}`;
  }
  const opts = { method, headers };
  if (body !== null && method !== "GET" && method !== "DELETE") {
    opts.body = JSON.stringify(body);
  }

  let releaseBtn = null;
  if (!isSilent) {
    if (mutKey) _inFlightMutations.add(mutKey);
    releaseBtn = _lockTriggerButton();
    _beginUiLoading(reqOpts.loadingText || _inferLoadingText(method, path));
  }

  try {
    let res;
    try {
      res = await fetch(path, opts);
      if (method === "GET" && res.status >= 502 && res.status <= 504) {
        await new Promise((r) => setTimeout(r, 250));
        res = await fetch(path, opts);
      }
    } catch (netErr) {
      if (method === "GET") {
        await new Promise((r) => setTimeout(r, 250));
        res = await fetch(path, opts);
      } else {
        throw netErr;
      }
    }

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  } finally {
    if (mutKey) _inFlightMutations.delete(mutKey);
    if (releaseBtn) releaseBtn();
    if (!isSilent) _endUiLoading();
  }
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(message, type = "info") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

function formatDuration(totalSeconds) {
  const s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  if (hrs > 0) return `${pad(hrs)}:${pad(mins)}:${pad(secs)}`;
  return `${pad(mins)}:${pad(secs)}`;
}

function formatReadableTime(totalSeconds) {
  const s = Math.max(0, Math.round(Number(totalSeconds) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  if (m === 0) return `${rem}s`;
  return `${m}m ${rem}s`;
}

function qTypeLabel(t) {
  const map = {
    single_choice: "Single Choice",
    multi_choice: "Multi Choice",
    numerical: "Numerical",
    one_word: "One Word",
    true_false: "True / False",
  };
  return map[t] || t;
}

function timingModeLabel(mode, totalSec) {
  if (mode === "per_section") return `Section Timed (${formatReadableTime(totalSec)})`;
  if (mode === "overall") return `Overall ${formatReadableTime(totalSec)}`;
  return "Unrestricted Time";
}

function openGenericModal(html) {
  document.getElementById("generic-modal-body").innerHTML = html;
  document.getElementById("generic-modal").classList.remove("hidden");
}

function closeGenericModal() {
  document.getElementById("generic-modal").classList.add("hidden");
}

function showConfirmDialog({
  title = "Confirm Action",
  message = "Are you sure you want to proceed?",
  confirmText = "Proceed",
  cancelText = "Cancel",
  danger = false,
} = {}) {
  return new Promise((resolve) => {
    const modal = document.getElementById("confirm-modal");
    const iconEl = document.getElementById("confirm-modal-icon");
    const titleEl = document.getElementById("confirm-modal-title");
    const msgEl = document.getElementById("confirm-modal-message");
    const okBtn = document.getElementById("confirm-modal-ok");
    const cancelBtn = document.getElementById("confirm-modal-cancel");

    titleEl.textContent = title;
    msgEl.textContent = message;
    okBtn.textContent = confirmText;
    cancelBtn.textContent = cancelText;
    cancelBtn.classList.remove("hidden");

    iconEl.textContent = danger ? "!" : "?";
    iconEl.className = danger ? "confirm-icon danger" : "confirm-icon";
    okBtn.className = danger ? "btn btn-danger" : "btn btn-primary";

    const cleanup = (result) => {
      modal.classList.add("hidden");
      okBtn.removeEventListener("click", onOk);
      cancelBtn.removeEventListener("click", onCancel);
      resolve(result);
    };

    const onOk = () => cleanup(true);
    const onCancel = () => cleanup(false);

    okBtn.addEventListener("click", onOk);
    cancelBtn.addEventListener("click", onCancel);
    modal.classList.remove("hidden");
  });
}

function showAlertDialog({
  title = "Notice",
  message = "",
  buttonText = "Understood",
  danger = true,
} = {}) {
  return new Promise((resolve) => {
    const modal = document.getElementById("confirm-modal");
    const iconEl = document.getElementById("confirm-modal-icon");
    const titleEl = document.getElementById("confirm-modal-title");
    const msgEl = document.getElementById("confirm-modal-message");
    const okBtn = document.getElementById("confirm-modal-ok");
    const cancelBtn = document.getElementById("confirm-modal-cancel");

    titleEl.textContent = title;
    msgEl.textContent = message;
    okBtn.textContent = buttonText;
    cancelBtn.classList.add("hidden");

    iconEl.textContent = "!";
    iconEl.className = danger ? "confirm-icon danger" : "confirm-icon";
    okBtn.className = danger ? "btn btn-danger" : "btn btn-primary";

    const onOk = () => {
      modal.classList.add("hidden");
      cancelBtn.classList.remove("hidden");
      okBtn.removeEventListener("click", onOk);
      resolve(true);
    };

    okBtn.addEventListener("click", onOk);
    modal.classList.remove("hidden");
  });
}
