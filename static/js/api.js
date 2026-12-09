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
  if (path.includes("/submit") || path.includes("/evaluate")) return "Submitting & Grading Answers...";
  if (path.includes("/start")) return "Preparing Exam Session...";
  if (path.includes("/clone")) return "Cloning Exam Blueprint...";
  if (path.includes("/import/")) return "Processing JSON Import...";
  if (path.includes("/export")) return "Preparing JSON Download...";
  if (path.includes("/analytics")) return "Loading Analytics...";
  if (method === "GET") return "Loading Data...";
  if (method === "DELETE") return "Deleting Record...";
  return "Saving Changes...";
}

function _beginUiLoading(labelText, immediateCard = false) {
  _activeReqCount += 1;
  const bar = document.getElementById("top-loading-bar");
  if (bar) bar.classList.add("active");
  const overlay = document.getElementById("global-loading-overlay");
  if (overlay) {
    overlay.classList.remove("hidden");
    overlay.classList.add("blocking");
    if (immediateCard) {
      overlay.classList.add("visible-card");
    }
  }
  document.body?.classList.add("app-loading-locked");
  const txt = document.getElementById("global-loading-text");
  if (txt && labelText) txt.textContent = labelText;
  if (!_pillDelayTimer && !immediateCard) {
    _pillDelayTimer = setTimeout(() => {
      _pillDelayTimer = null;
      if (_activeReqCount > 0) {
        document.getElementById("global-loading-overlay")?.classList.add("visible-card");
      }
    }, 100);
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
    const overlay = document.getElementById("global-loading-overlay");
    if (overlay) {
      overlay.classList.remove("visible-card", "blocking");
      overlay.classList.add("hidden");
    }
    document.body?.classList.remove("app-loading-locked");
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
    _beginUiLoading(reqOpts.loadingText || _inferLoadingText(method, path), method !== "GET");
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
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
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

/* Rich Content Rendering (Diagrams, Code Blocks & Math Formulas - XSS-Safe & Offline) */
function sanitizeClientImageUrl(rawUrl) {
  const val = String(rawUrl || "").trim();
  if (!val || /[<>"'\r\n]/.test(val)) return "";
  const lower = val.toLowerCase();
  if (lower.startsWith("javascript:") || lower.startsWith("vbscript:")) return "";
  if (lower.startsWith("data:")) {
    if (val.length > 600000) return "";
    return /^data:image\/(png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$/i.test(val)
      ? val.replace(/\s+/g, "")
      : "";
  }
  if (lower.startsWith("https://") || lower.startsWith("http://")) return val;
  if (val.startsWith("/") && !val.startsWith("//")) return val;
  return "";
}

const _MATH_SYMBOLS = {
  alpha: "\u03B1",
  beta: "\u03B2",
  gamma: "\u03B3",
  delta: "\u03B4",
  epsilon: "\u03B5",
  varepsilon: "\u03B5",
  theta: "\u03B8",
  lambda: "\u03BB",
  mu: "\u03BC",
  nu: "\u03BD",
  pi: "\u03C0",
  rho: "\u03C1",
  sigma: "\u03C3",
  tau: "\u03C4",
  phi: "\u03C6",
  psi: "\u03C8",
  omega: "\u03C9",
  Delta: "\u0394",
  Theta: "\u0398",
  Lambda: "\u039B",
  Sigma: "\u03A3",
  Omega: "\u03A9",
  infty: "\u221E",
  times: "\u00D7",
  cdot: "\u00B7",
  div: "\u00F7",
  pm: "\u00B1",
  mp: "\u2213",
  leq: "\u2264",
  le: "\u2264",
  geq: "\u2265",
  ge: "\u2265",
  neq: "\u2260",
  ne: "\u2260",
  approx: "\u2248",
  equiv: "\u2261",
  propto: "\u221D",
  to: "\u2192",
  rightarrow: "\u2192",
  leftarrow: "\u2190",
  Rightarrow: "\u21D2",
  leftrightarrow: "\u2194",
  in: "\u2208",
  notin: "\u2209",
  subset: "\u2282",
  subseteq: "\u2286",
  cup: "\u222A",
  cap: "\u2229",
  forall: "\u2200",
  exists: "\u2203",
  partial: "\u2202",
  nabla: "\u2207",
  int: "\u222B",
  sum: "\u2211",
  prod: "\u220F",
  circ: "\u2218",
  degree: "\u00B0",
  therefore: "\u2234",
  because: "\u2235",
  angle: "\u2220",
  perp: "\u22A5",
  parallel: "\u2225",
};

function _readBalancedGroup(str, startIdx) {
  let i = startIdx;
  while (i < str.length && str[i] === " ") i += 1;
  if (i >= str.length) return { content: "", nextIdx: i };
  if (str[i] === "{") {
    let depth = 1;
    let cur = "";
    i += 1;
    while (i < str.length && depth > 0) {
      if (str[i] === "{") depth += 1;
      else if (str[i] === "}") {
        depth -= 1;
        if (depth === 0) {
          i += 1;
          break;
        }
      }
      cur += str[i];
      i += 1;
    }
    return { content: cur, nextIdx: i };
  }
  return { content: str[i], nextIdx: i + 1 };
}

function _formatMathTokens(rawExpr) {
  const s = String(rawExpr || "");
  let out = "";
  let i = 0;
  while (i < s.length) {
    const ch = s[i];
    if (ch === "\\") {
      const m = s.slice(i + 1).match(/^([A-Za-z]+)/);
      if (m) {
        const cmd = m[1];
        i += 1 + cmd.length;
        if (cmd === "frac") {
          const numG = _readBalancedGroup(s, i);
          const denG = _readBalancedGroup(s, numG.nextIdx);
          i = denG.nextIdx;
          out += `<span class="math-frac"><span class="math-frac-num">${_formatMathTokens(numG.content)}</span><span class="math-frac-den">${_formatMathTokens(denG.content)}</span></span>`;
          continue;
        }
        if (cmd === "sqrt") {
          const argG = _readBalancedGroup(s, i);
          i = argG.nextIdx;
          out += `<span class="math-sqrt">&radic;<span class="math-sqrt-body">${_formatMathTokens(argG.content)}</span></span>`;
          continue;
        }
        if (cmd === "text" || cmd === "mathrm" || cmd === "mathbf") {
          const argG = _readBalancedGroup(s, i);
          i = argG.nextIdx;
          out += `<span>${escapeHtml(argG.content)}</span>`;
          continue;
        }
        if (_MATH_SYMBOLS[cmd]) {
          out += _MATH_SYMBOLS[cmd];
          continue;
        }
        out += escapeHtml(cmd);
        continue;
      }
      if (i + 1 < s.length) {
        out += escapeHtml(s[i + 1]);
        i += 2;
        continue;
      }
    }
    if (ch === "^" || ch === "_") {
      const tag = ch === "^" ? "sup" : "sub";
      const grp = _readBalancedGroup(s, i + 1);
      i = grp.nextIdx;
      out += `<${tag}>${_formatMathTokens(grp.content)}</${tag}>`;
      continue;
    }
    if (ch === "{" || ch === "}") {
      i += 1;
      continue;
    }
    out += escapeHtml(ch);
    i += 1;
  }
  return out;
}

function renderRichInline(text) {
  const src = String(text ?? "");
  if (!src) return "";
  const tokenRe = /(`[^`\n]+`|\$\$[\s\S]+?\$\$|(?<!\\)\$(?!\s)(?:\\\$|[^$\n])+?(?<!\s)\$)/g;
  let html = "";
  let lastIdx = 0;
  let match;
  while ((match = tokenRe.exec(src)) !== null) {
    if (match.index > lastIdx) {
      html += escapeHtml(src.slice(lastIdx, match.index)).replace(/\\\$/g, "$");
    }
    const tok = match[0];
    if (tok.startsWith("`")) {
      html += `<code class="rich-inline-code">${escapeHtml(tok.slice(1, -1))}</code>`;
    } else if (tok.startsWith("$$")) {
      const inner = tok.slice(2, -2).trim();
      html += `<div class="math-block">${_formatMathTokens(inner)}</div>`;
    } else {
      const inner = tok.slice(1, -1).replace(/\\\$/g, "$");
      html += `<span class="math-inline">${_formatMathTokens(inner)}</span>`;
    }
    lastIdx = tokenRe.lastIndex;
  }
  if (lastIdx < src.length) {
    html += escapeHtml(src.slice(lastIdx)).replace(/\\\$/g, "$");
  }
  return html;
}

function renderRichContent(text, imageUrl = "") {
  const src = String(text ?? "");
  const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let bodyHtml = "";
  let lastIdx = 0;
  let m;
  while ((m = fenceRe.exec(src)) !== null) {
    if (m.index > lastIdx) {
      const seg = src.slice(lastIdx, m.index).trim();
      if (seg) {
        bodyHtml += `<div class="rich-text-seg">${renderRichInline(seg)}</div>`;
      }
    }
    const lang = m[1] ? ` data-lang="${escapeHtml(m[1])}"` : "";
    const langTag = m[1] ? `<div class="rich-code-lang">${escapeHtml(m[1])}</div>` : "";
    bodyHtml += `<pre class="rich-code-block">${langTag}<code${lang}>${escapeHtml(m[2].replace(/\n$/, ""))}</code></pre>`;
    lastIdx = fenceRe.lastIndex;
  }
  if (lastIdx < src.length) {
    const tail = src.slice(lastIdx);
    if (tail) {
      bodyHtml += `<div class="rich-text-seg">${renderRichInline(tail)}</div>`;
    }
  }
  const safeImg = sanitizeClientImageUrl(imageUrl);
  const imgHtml = safeImg
    ? `<div class="q-diagram-wrap"><img class="q-diagram-img" src="${escapeHtml(safeImg)}" alt="Question diagram" loading="lazy" /></div>`
    : "";
  return `${bodyHtml}${imgHtml}`;
}
