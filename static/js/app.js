/* Application Bootstrap, Router, Homepage, and 3-Role Auth Modal */

let AuthModalState = {
  mode: "login", // 'login' | 'signup'
  role: "gmail", // 'gmail' | 'student' | 'admin'
};

let AuthConfig = {
  google_enabled: false,
  google_client_id: "",
  gsi_loaded: false,
};

let NotifState = {
  items: [],
  unread: 0,
  pollHandle: null,
};

document.addEventListener("DOMContentLoaded", async () => {
  initTheme();
  bindGlobalEvents();
  await bootstrapApplication();
});

async function bootstrapApplication() {
  try {
    const boot = await apiRequest("GET", "/api/bootstrap");
    const cfg = boot.auth_config || {};
    AuthConfig.google_enabled = Boolean(cfg.google_enabled && cfg.google_client_id);
    AuthConfig.google_client_id = cfg.google_client_id || "";
    if (AuthConfig.google_enabled && !AuthConfig.gsi_loaded) {
      injectGoogleGsiScript();
    }

    if (boot.user) {
      window.AppState.user = boot.user;
    } else {
      if (window.AppState.token) setAuthToken(null);
      window.AppState.user = null;
    }
    if (boot.notifications) {
      applyNotificationsPayload(boot.notifications, false);
    }
    updateNavForUser();
    if (boot.user && typeof flushPendingSubmissionsQueue === "function") {
      flushPendingSubmissionsQueue();
    }

    if (boot.public_data) {
      applyHomepagePayload(boot.public_data);
    } else {
      await loadHomepageExams();
    }
  } catch {
    await Promise.all([loadAuthConfig(), restoreSession(), loadHomepageExams()]);
  }
}

function injectGoogleGsiScript() {
  if (AuthConfig.gsi_loaded || document.getElementById("google-gsi-sdk")) return;
  const s = document.createElement("script");
  s.id = "google-gsi-sdk";
  s.src = "https://accounts.google.com/gsi/client";
  s.async = true;
  s.defer = true;
  s.onload = () => {
    AuthConfig.gsi_loaded = true;
    if (!document.getElementById("auth-modal").classList.contains("hidden") && AuthModalState.role === "gmail") {
      mountGoogleSignInButton();
    }
  };
  document.head.appendChild(s);
}

async function loadAuthConfig() {
  try {
    const cfg = await apiRequest("GET", "/api/auth/config");
    AuthConfig.google_enabled = Boolean(cfg.google_enabled && cfg.google_client_id);
    AuthConfig.google_client_id = cfg.google_client_id || "";
    if (AuthConfig.google_enabled && !AuthConfig.gsi_loaded) {
      injectGoogleGsiScript();
    }
  } catch {
    // Fallback to standard email/password auth
  }
}

function toggleMobileNav(forceState = null) {
  const nav = document.getElementById("nav-links");
  const btn = document.getElementById("nav-hamburger-btn");
  if (!nav || !btn) return;
  const open = forceState === null ? !nav.classList.contains("open") : Boolean(forceState);
  nav.classList.toggle("open", open);
  btn.setAttribute("aria-expanded", open ? "true" : "false");
}

function bindGlobalEvents() {
  document.getElementById("nav-hamburger-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleMobileNav();
  });

  document.addEventListener("click", (e) => {
    const navbar = document.getElementById("main-navbar");
    if (navbar && !navbar.contains(e.target)) {
      toggleMobileNav(false);
    }
    const nWrap = document.getElementById("nav-notif-wrap");
    if (nWrap && !nWrap.contains(e.target)) {
      document.getElementById("nav-notif-popover")?.classList.add("hidden");
    }
  });

  document.getElementById("btn-open-help")?.addEventListener("click", () => {
    toggleMobileNav(false);
    openHelpModal();
  });
  document.getElementById("mobile-help-btn")?.addEventListener("click", () => {
    toggleMobileNav(false);
    openHelpModal();
  });

  document.getElementById("nav-brand").addEventListener("click", (e) => {
    e.preventDefault();
    toggleMobileNav(false);
    navigateTo("home");
  });

  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => {
      toggleMobileNav(false);
      navigateTo(btn.dataset.nav);
    });
  });

  document.getElementById("hero-explore-btn").addEventListener("click", () => {
    document.getElementById("home-exams-anchor").scrollIntoView({ behavior: "smooth" });
  });

  document.getElementById("theme-toggle-btn").addEventListener("click", toggleTheme);

  document.getElementById("hero-signup-btn").addEventListener("click", () => {
    openAuthModal("signup", "gmail");
  });

  document.getElementById("hero-portal-btn").addEventListener("click", () => {
    const user = window.AppState.user;
    if (user?.role === "admin") navigateTo("admin");
    else navigateTo("student-dashboard");
  });

  document.getElementById("btn-open-login").addEventListener("click", () => openAuthModal("login", "gmail"));
  document.getElementById("btn-open-signup").addEventListener("click", () => openAuthModal("signup", "gmail"));

  document.getElementById("close-auth-modal").addEventListener("click", closeAuthModal);
  document.getElementById("close-generic-modal").addEventListener("click", closeGenericModal);

  document.getElementById("auth-mode-login").addEventListener("click", () => {
    AuthModalState.mode = "login";
    renderAuthModalForm();
  });
  document.getElementById("auth-mode-signup").addEventListener("click", () => {
    AuthModalState.mode = "signup";
    renderAuthModalForm();
  });

  document.querySelectorAll(".role-tab[data-auth-role]").forEach((btn) => {
    btn.addEventListener("click", () => {
      AuthModalState.role = btn.dataset.authRole;
      renderAuthModalForm();
    });
  });

  // Homepage filters
  ["home-search", "home-filter-subject", "home-filter-scope", "home-filter-level"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => loadHomepageExams());
    document.getElementById(id).addEventListener("change", () => loadHomepageExams());
  });

  // Student dashboard filters & tabs
  ["stu-search", "stu-filter-subject", "stu-filter-scope", "stu-filter-level"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener("input", () => fetchAndRenderStudentCatalog());
      el.addEventListener("change", () => fetchAndRenderStudentCatalog());
    }
  });

  document.querySelectorAll("[data-stu-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-stu-tab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.stuTab;
      window.StudentActiveTab = tab;
      document.getElementById("stu-tab-catalog").classList.toggle("hidden", tab === "results");
      document.getElementById("stu-tab-history").classList.toggle("hidden", tab !== "results");
      if (tab === "results") {
        fetchAndRenderStudentHistory();
      } else {
        fetchAndRenderStudentCatalog(tab);
      }
    });
  });

  document.querySelectorAll("#admin-tabs .tab-pill").forEach((btn) => {
    btn.addEventListener("click", () => loadAdminDashboard(btn.dataset.admTab));
  });
}

async function restoreSession() {
  if (!window.AppState.token) {
    updateNavForUser();
    return;
  }
  try {
    const res = await apiRequest("GET", "/api/auth/me");
    window.AppState.user = res.user;
  } catch {
    setAuthToken(null);
    window.AppState.user = null;
  }
  updateNavForUser();
}

function updateNavForUser() {
  const user = window.AppState.user;
  const authArea = document.getElementById("nav-auth-area");
  const stuBtn = document.getElementById("nav-student-btn");
  const admBtn = document.getElementById("nav-admin-btn");
  const heroSignupBtn = document.getElementById("hero-signup-btn");
  const heroPortalBtn = document.getElementById("hero-portal-btn");

  if (!user) {
    stopNotificationsPolling();
    document.getElementById("nav-notif-wrap")?.classList.add("hidden");
    stuBtn.classList.add("hidden");
    admBtn.classList.add("hidden");
    if (heroSignupBtn) heroSignupBtn.classList.remove("hidden");
    if (heroPortalBtn) heroPortalBtn.classList.add("hidden");
    authArea.innerHTML = `
      <button class="btn btn-ghost btn-sm" onclick="openAuthModal('login', 'gmail')" title="Sign In" aria-label="Sign In">
        <svg class="nav-icon-svg nav-mobile-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"></path>
          <polyline points="10 17 15 12 10 7"></polyline>
          <line x1="15" y1="12" x2="3" y2="12"></line>
        </svg>
        <span class="nav-btn-label">Sign In</span>
      </button>
      <button class="btn btn-primary btn-sm" onclick="openAuthModal('signup', 'gmail')" title="Sign Up" aria-label="Sign Up">
        <svg class="nav-icon-svg nav-mobile-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"></path>
          <circle cx="8.5" cy="7" r="4"></circle>
          <line x1="20" y1="8" x2="20" y2="14"></line>
          <line x1="23" y1="11" x2="17" y2="11"></line>
        </svg>
        <span class="nav-btn-label">Sign Up</span>
      </button>
    `;
    return;
  }

  if (heroSignupBtn) heroSignupBtn.classList.add("hidden");
  if (heroPortalBtn) {
    heroPortalBtn.classList.remove("hidden");
    heroPortalBtn.textContent = user.role === "admin" ? "Open Admin Console" : "Go to My Quizzes";
  }

  const roleLabel =
    user.role === "admin" ? "Admin" : user.role === "student" ? `ID: ${user.student_id}` : "Gmail";

  if (user.role === "admin") {
    admBtn.classList.remove("hidden");
    stuBtn.classList.add("hidden");
    document.getElementById("nav-notif-wrap")?.classList.add("hidden");
    stopNotificationsPolling();
  } else {
    admBtn.classList.add("hidden");
    stuBtn.classList.remove("hidden");
    document.getElementById("nav-notif-wrap")?.classList.remove("hidden");
    renderNotificationsPopover();
    startNotificationsPolling();
  }

  authArea.innerHTML = `
    <div class="user-chip" title="${escapeHtml(user.username)} (${escapeHtml(roleLabel)})">
      <span class="badge ${user.role === "admin" ? "badge-rose" : "badge-cyan"}">${escapeHtml(roleLabel)}</span>
      <span class="user-chip-name">${escapeHtml(user.username)}</span>
    </div>
    <button class="btn btn-ghost btn-sm" onclick="logoutUser()" title="Logout" aria-label="Logout">
      <svg class="nav-icon-svg nav-mobile-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path>
        <polyline points="16 17 21 12 16 7"></polyline>
        <line x1="21" y1="12" x2="9" y2="12"></line>
      </svg>
      <span class="nav-btn-label">Logout</span>
    </button>
  `;
}

async function logoutUser() {
  stopRunnerTimer();
  stopNotificationsPolling();
  try {
    await apiRequest("POST", "/api/auth/logout");
  } catch {
    // Ignore
  }
  setAuthToken(null);
  window.AppState.user = null;
  NotifState.items = [];
  NotifState.unread = 0;
  updateNavForUser();
  navigateTo("home");
  await loadHomepageExams();
  showToast("Signed out cleanly.", "info");
}

function applyNotificationsPayload(data, notifyNew = true) {
  const prevIds = new Set((NotifState.items || []).map((n) => n.id));
  NotifState.items = data?.notifications || [];
  NotifState.unread = Number(data?.unread_count || 0);
  const badge = document.getElementById("nav-notif-badge");
  if (badge) {
    badge.textContent = NotifState.unread > 99 ? "99+" : String(NotifState.unread);
    badge.classList.toggle("hidden", NotifState.unread <= 0);
  }
  if (notifyNew) {
    const brandNew = NotifState.items.filter((n) => !n.is_read && !prevIds.has(n.id));
    if (brandNew.length > 0) {
      showToast(brandNew[0].title, "success");
    }
  }
  renderNotificationsPopover();
}

function renderNotificationsPopover() {
  const listEl = document.getElementById("nav-notif-list");
  if (!listEl) return;
  const items = NotifState.items || [];
  if (!items.length) {
    listEl.innerHTML = `<div class="muted" style="padding:14px; font-size:0.84rem;">No notifications yet.</div>`;
    return;
  }
  listEl.innerHTML = items
    .map(
      (n) => `
      <button type="button" class="notif-item ${n.is_read ? "read" : "unread"}" onclick="openNotificationItem(${n.id}, ${n.attempt_id || "null"})">
        <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
          <strong style="font-size:0.84rem;">${escapeHtml(n.title)}</strong>
          ${!n.is_read ? `<span class="badge badge-cyan" style="font-size:0.64rem;">NEW</span>` : ""}
        </div>
        <div class="muted" style="font-size:0.78rem; margin-top:3px; text-align:left;">${escapeHtml(n.message)}</div>
      </button>
    `
    )
    .join("");
}

async function refreshNotifications(silent = true, notifyNew = true) {
  if (!window.AppState.user || window.AppState.user.role === "admin") return;
  try {
    const data = await apiRequest("GET", "/api/notifications", null, { silent });
    applyNotificationsPayload(data, notifyNew);
  } catch {
    // Ignore transient errors
  }
}

function startNotificationsPolling() {
  if (NotifState.pollHandle) return;
  refreshNotifications(true, false);
  NotifState.pollHandle = setInterval(() => {
    if (!window.AppState.user || window.AppState.user.role === "admin") {
      stopNotificationsPolling();
      return;
    }
    if (document.hidden || window.AppState.activeView === "exam-runner") return;
    refreshNotifications(true, true);
  }, 25000);
}

function stopNotificationsPolling() {
  if (NotifState.pollHandle) {
    clearInterval(NotifState.pollHandle);
    NotifState.pollHandle = null;
  }
}

async function toggleNotificationsPopover(ev) {
  if (ev) ev.stopPropagation();
  const pop = document.getElementById("nav-notif-popover");
  if (!pop) return;
  const opening = pop.classList.contains("hidden");
  pop.classList.toggle("hidden", !opening);
  if (opening) {
    await refreshNotifications(true, false);
  }
}

async function openNotificationItem(notifId, attemptId) {
  document.getElementById("nav-notif-popover")?.classList.add("hidden");
  try {
    const res = await apiRequest("POST", "/api/notifications/read", { notification_id: notifId }, { silent: true });
    NotifState.items = (NotifState.items || []).map((n) => (n.id === notifId ? { ...n, is_read: true } : n));
    applyNotificationsPayload({ notifications: NotifState.items, unread_count: res.unread_count }, false);
  } catch {
    // Ignore
  }
  if (attemptId) {
    await viewAttemptResult(attemptId);
  }
}

async function markAllNotificationsRead() {
  try {
    await apiRequest("POST", "/api/notifications/read", {}, { silent: true });
    NotifState.items = (NotifState.items || []).map((n) => ({ ...n, is_read: true }));
    applyNotificationsPayload({ notifications: NotifState.items, unread_count: 0 }, false);
  } catch {
    // Ignore
  }
}

function navigateTo(viewName) {
  if (viewName !== "exam-runner") {
    stopRunnerTimer();
  }
  if (viewName !== "admin" && typeof stopAdminProctorPolling === "function") {
    stopAdminProctorPolling();
  }
  window.AppState.activeView = viewName;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  const target = document.getElementById(`view-${viewName}`);
  if (target) target.classList.add("active");

  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.nav === viewName);
  });

  if (viewName === "home") {
    loadHomepageExams();
  } else if (viewName === "student-dashboard") {
    loadStudentDashboard();
  } else if (viewName === "admin") {
    loadAdminDashboard();
  }
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function applyHomepagePayload(data) {
  window.AppState.publicData = data;

  document.getElementById("stat-live-exams").textContent = data.stats?.live_exams ?? 0;
  document.getElementById("stat-total-questions").textContent = data.stats?.total_questions ?? 0;
  document.getElementById("stat-total-attempts").textContent = data.stats?.total_attempts ?? 0;

  const subSel = document.getElementById("home-filter-subject");
  if (subSel && subSel.options.length <= 1) {
    (data.subjects || []).forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s;
      opt.textContent = s;
      subSel.appendChild(opt);
    });
  }

  const listEl = document.getElementById("home-exam-list");
  if (!data.exams?.length) {
    listEl.innerHTML = `<div class="glass-card muted">No matching exams found.</div>`;
    return;
  }
  listEl.innerHTML = data.exams.map((ex) => renderExamCardHtml(ex, false)).join("");
}

async function loadHomepageExams() {
  const search = (document.getElementById("home-search")?.value || "").trim();
  const subject = document.getElementById("home-filter-subject")?.value || "";
  const scope = document.getElementById("home-filter-scope")?.value || "";
  const level = document.getElementById("home-filter-level")?.value || "";

  const params = new URLSearchParams();
  if (search) params.set("search", search);
  if (subject) params.set("subject", subject);
  if (scope) params.set("scope", scope);
  if (level) params.set("level", level);

  try {
    const data = await apiRequest("GET", `/api/public/exams?${params.toString()}`);
    applyHomepagePayload(data);
  } catch (err) {
    document.getElementById("home-exam-list").innerHTML = `<div class="glass-card muted">${escapeHtml(err.message)}</div>`;
  }
}

/* AUTH MODAL */
function openAuthModal(mode = "login", role = "gmail") {
  AuthModalState.mode = mode;
  AuthModalState.role = role;
  document.getElementById("auth-modal").classList.remove("hidden");
  renderAuthModalForm();
}

function closeAuthModal() {
  document.getElementById("auth-modal").classList.add("hidden");
}

function renderAuthModalForm() {
  const { mode, role } = AuthModalState;
  document.getElementById("auth-mode-login").classList.toggle("active", mode === "login");
  document.getElementById("auth-mode-signup").classList.toggle("active", mode === "signup");
  document.querySelectorAll(".role-tab[data-auth-role]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.authRole === role);
  });

  const container = document.getElementById("auth-form-container");

  if (role === "gmail") {
    const gsiSection = AuthConfig.google_enabled
      ? `
        <div id="google-gsi-btn" style="display:flex; justify-content:center; margin-bottom:14px;"></div>
        <div style="text-align:center; font-size:0.74rem; color:var(--text-muted); margin-bottom:12px; letter-spacing:0.08em;">OR CONTINUE WITH PASSWORD</div>
      `
      : `
        <div class="demo-hint" style="margin-top:0; margin-bottom:14px;">
          <strong>Google OAuth:</strong> Set <code>GOOGLE_CLIENT_ID</code> in <code>.env</code> to enable 1-click Google Sign-In. You can also register/login securely with Gmail + Password below.
        </div>
      `;

    if (mode === "signup") {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Gmail User Sign Up</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Sign up with Google or register your username and Gmail address.</p>
        ${gsiSection}
        <form onsubmit="submitGmailSignup(event)">
          <div class="form-group">
            <label>Username / Display Name</label>
            <input class="input-ctrl w-full" id="auth-gm-user" required minlength="2" placeholder="Choose a display name" />
          </div>
          <div class="form-group">
            <label>Gmail Address</label>
            <input type="email" class="input-ctrl w-full" id="auth-gm-email" required placeholder="yourname@gmail.com" />
          </div>
          <div class="form-group">
            <label>Password (min 6 characters)</label>
            <input type="password" class="input-ctrl w-full" id="auth-gm-pass" required minlength="6" placeholder="Create a strong password" />
          </div>
          <button class="btn btn-primary w-full" type="submit">Register with Gmail</button>
        </form>
      `;
    } else {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Gmail User Sign In</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Sign in with your Google account or Gmail &amp; password.</p>
        ${gsiSection}
        <form onsubmit="submitGmailLogin(event)">
          <div class="form-group">
            <label>Gmail Address</label>
            <input type="email" class="input-ctrl w-full" id="auth-gm-email" required placeholder="yourname@gmail.com" />
          </div>
          <div class="form-group">
            <label>Password</label>
            <input type="password" class="input-ctrl w-full" id="auth-gm-pass" required placeholder="Enter your password" />
          </div>
          <button class="btn btn-primary w-full" type="submit">Sign In with Gmail</button>
        </form>
      `;
    }
    if (AuthConfig.google_enabled) {
      mountGoogleSignInButton();
    }
  } else if (role === "student") {
    if (mode === "signup") {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Student Registration (No Gmail Needed)</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Enter the Student ID and Registration Key provided by your Administrator, along with your Full Name and a new password.</p>
        <form onsubmit="submitStudentSignup(event)">
          <div class="form-grid-2">
            <div class="form-group">
              <label>Student ID</label>
              <input class="input-ctrl w-full mono" id="auth-stu-id" required placeholder="e.g. STU-2026-01" />
            </div>
            <div class="form-group">
              <label>Registration Key</label>
              <input class="input-ctrl w-full mono" id="auth-stu-key" required placeholder="e.g. KEY-XXXXXX" />
            </div>
          </div>
          <div class="form-group">
            <label>Your Full Name</label>
            <input class="input-ctrl w-full" id="auth-stu-name" required minlength="2" placeholder="Enter your full name" />
          </div>
          <div class="form-group">
            <label>Create Password</label>
            <input type="password" class="input-ctrl w-full" id="auth-stu-pass" required minlength="4" placeholder="Minimum 4 characters" />
          </div>
          <button class="btn btn-primary w-full" type="submit">Register &amp; Activate Student Account</button>
        </form>
      `;
    } else {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Institutional Student Sign In</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Log in with your Student ID and password (no Gmail required).</p>
        <form onsubmit="submitStudentLogin(event)">
          <div class="form-group">
            <label>Student ID</label>
            <input class="input-ctrl w-full mono" id="auth-stu-id" required placeholder="Enter your Student ID" />
          </div>
          <div class="form-group">
            <label>Password</label>
            <input type="password" class="input-ctrl w-full" id="auth-stu-pass" required />
          </div>
          <button class="btn btn-primary w-full" type="submit">Sign In as Student</button>
        </form>
      `;
    }
  } else if (role === "admin") {
    if (mode === "signup") {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Restricted Admin Sign Up</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Only authorized administrators holding the Admin Setup Key can register an Admin account.</p>
        <form onsubmit="submitAdminSignup(event)">
          <div class="form-group">
            <label>Admin Name</label>
            <input class="input-ctrl w-full" id="auth-adm-user" required placeholder="Full name" />
          </div>
          <div class="form-group">
            <label>Admin Email</label>
            <input type="email" class="input-ctrl w-full" id="auth-adm-email" required placeholder="admin@institution.edu" />
          </div>
          <div class="form-group">
            <label>Password</label>
            <input type="password" class="input-ctrl w-full" id="auth-adm-pass" required minlength="6" />
          </div>
          <div class="form-group">
            <label>Admin Authorization Key</label>
            <input type="password" class="input-ctrl w-full mono" id="auth-adm-key" required placeholder="Enter Admin Setup Key" />
          </div>
          <button class="btn btn-primary w-full" type="submit">Register Administrator</button>
        </form>
      `;
    } else {
      container.innerHTML = `
        <h3 style="margin:0 0 6px">Administrator Sign In</h3>
        <p class="muted" style="margin:0 0 14px; font-size:0.84rem">Access Exam Builder, Bulk Question Importer, Student Registry, and Cohort Analytics.</p>
        <form onsubmit="submitAdminLogin(event)">
          <div class="form-group">
            <label>Admin Email or Name</label>
            <input class="input-ctrl w-full" id="auth-adm-email" required placeholder="Enter admin email" />
          </div>
          <div class="form-group">
            <label>Password</label>
            <input type="password" class="input-ctrl w-full" id="auth-adm-pass" required />
          </div>
          <button class="btn btn-primary w-full" type="submit">Enter Admin Console</button>
        </form>
      `;
    }
  }
}

function mountGoogleSignInButton() {
  const target = document.getElementById("google-gsi-btn");
  if (!target || !AuthConfig.google_enabled || !window.google?.accounts?.id) return;
  target.innerHTML = "";
  window.google.accounts.id.initialize({
    client_id: AuthConfig.google_client_id,
    callback: handleGoogleCredentialResponse,
  });
  const gsiWidth = Math.min(360, Math.max(220, (target.parentElement?.clientWidth || window.innerWidth - 64) - 4));
  window.google.accounts.id.renderButton(target, {
    theme: document.documentElement.getAttribute("data-theme") === "light" ? "outline" : "filled_black",
    size: "large",
    width: gsiWidth,
    text: AuthModalState.mode === "signup" ? "signup_with" : "signin_with",
  });
}

async function handleGoogleCredentialResponse(response) {
  try {
    const customUser = document.getElementById("auth-gm-user")?.value?.trim() || "";
    const res = await apiRequest("POST", "/api/auth/google", {
      credential: response.credential,
      username: customUser,
    });
    const dest = res.user.role === "admin" ? "admin" : "student-dashboard";
    await handleAuthSuccess(res, dest);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function handleAuthSuccess(res, targetView) {
  setAuthToken(res.token);
  window.AppState.user = res.user;
  updateNavForUser();
  closeAuthModal();
  showToast(`Welcome, ${res.user.username}!`, "success");
  navigateTo(targetView);
}

async function submitGmailSignup(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/gmail-signup", {
      username: document.getElementById("auth-gm-user").value,
      gmail: document.getElementById("auth-gm-email").value,
      password: document.getElementById("auth-gm-pass").value,
    });
    await handleAuthSuccess(res, "student-dashboard");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function submitGmailLogin(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/gmail-login", {
      gmail: document.getElementById("auth-gm-email").value,
      password: document.getElementById("auth-gm-pass").value,
    });
    await handleAuthSuccess(res, "student-dashboard");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function submitStudentSignup(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/student-signup", {
      student_id: document.getElementById("auth-stu-id").value,
      full_name: document.getElementById("auth-stu-name").value,
      registration_key: document.getElementById("auth-stu-key").value,
      password: document.getElementById("auth-stu-pass").value,
    });
    await handleAuthSuccess(res, "student-dashboard");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function submitStudentLogin(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/student-login", {
      student_id: document.getElementById("auth-stu-id").value,
      password: document.getElementById("auth-stu-pass").value,
    });
    await handleAuthSuccess(res, "student-dashboard");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function submitAdminSignup(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/admin-signup", {
      username: document.getElementById("auth-adm-user").value,
      email: document.getElementById("auth-adm-email").value,
      password: document.getElementById("auth-adm-pass").value,
      admin_key: document.getElementById("auth-adm-key").value,
    });
    await handleAuthSuccess(res, "admin");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function submitAdminLogin(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/auth/admin-login", {
      email: document.getElementById("auth-adm-email").value,
      password: document.getElementById("auth-adm-pass").value,
    });
    await handleAuthSuccess(res, "admin");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* HELP MENU & ROLE-SPECIFIC USER GUIDES */
function getUserGuideContent(guideRole = "student") {
  const isAdmin = guideRole === "admin";
  if (isAdmin) {
    return {
      title: "Open Book Exam — Administrator User Guide",
      filenameBase: "open-book-exam-admin-guide",
      html: `
        <h4>1. Managing Subjects &amp; Student Categories</h4>
        <ul>
          <li><strong>Subject List:</strong> Open <em>Students &amp; Categories</em> to add or delete subjects. Exams categorized under a subject only appear in Live mode to students assigned that category (or <code>General</code> exams for everyone).</li>
          <li><strong>Insert Students:</strong> Click <em>+ Insert Student</em> or <em>Bulk CSV Insert</em> to enter <strong>Student ID</strong>, Batch/Class, Section, Campus Type, and a <strong>Registration Key</strong> (auto-generated if blank). Students enter their own full name and password during Student Sign Up.</li>
          <li><strong>Categorize, Block &amp; Reset:</strong> Use <em>Categorize</em> on any student row to update subject permissions or reset an activated password, or use <em>Block/Remove</em> as needed.</li>
        </ul>
        <h4>2. Creating Exams, Sections &amp; Questions</h4>
        <ul>
          <li><strong>Lifecycle Stages:</strong> Exams start in <strong>Unpublished</strong> (hidden), move to <strong>Live</strong> (fullscreen proctored &amp; ranked), and move to <strong>Attempted / Practice</strong> (unlimited unproctored practice without saving results or ranks).</li>
          <li><strong>5 Section Types:</strong> Each section enforces one type: <code>single_choice</code>, <code>multi_choice</code> (with partial credit), <code>numerical</code> (with tolerance), <code>one_word</code>, or <code>true_false</code>, with custom marks, negative marks, and section/overall/unrestricted timing.</li>
          <li><strong>Bilingual Questions:</strong> Add Secondary Language (e.g. Hindi) prompts, options, and solutions in single question modals or via Bulk Import.</li>
        </ul>
        <h4>3. Bulk Import &amp; Download Question Paper JSON</h4>
        <ul>
          <li><strong>Bulk Import Studio:</strong> Upload or paste structured <code>JSON</code> payloads (including embedded diagrams, code blocks, math, and random pool sizes), click <em>Validate &amp; Preview</em>, then <em>Commit Import</em>.</li>
          <li><strong>Download Question Paper (JSON):</strong> In <em>Exams &amp; Builder</em> or inside any Exam Builder page, click <strong>JSON &darr; / Download JSON</strong> to export the complete exam (sections, questions, answers, solutions, and bilingual text) in re-importable JSON format.</li>
        </ul>
        <h4>4. Attempt Limits, Live Monitor &amp; Proctoring</h4>
        <ul>
          <li><strong>Attempt Limits:</strong> Default live limit is <strong>1</strong>. Click <em>Limits</em> on any exam to adjust globally or override for selected students.</li>
          <li><strong>Live Test Monitor:</strong> View active live candidates with remaining overall &amp; sectional timers, attempted, marked for review, and unattempted counts in real time.</li>
          <li><strong>Proctoring Monitor:</strong> Review frozen tests (tab-switch / minimize / fullscreen exit violations) and click <strong>Resume Test</strong> (restores exact time &amp; answers in fullscreen) or <strong>Finish &amp; Submit</strong>.</li>
        </ul>
        <h4>5. Cohort Analytics &amp; Concise Student Breakdown</h4>
        <ul>
          <li><strong>Option Response Matrix:</strong> Inspect row-by-row question wording and percentage response bars (green border = correct option, red border = other options).</li>
          <li><strong>Student Ranking &amp; Concise View:</strong> Filter attempts by category/class/campus, export CSV, and click any student row for a concise row-by-row answer &amp; time breakdown.</li>
        </ul>
      `,
    };
  }

  return {
    title: "Open Book Exam — Student & Candidate User Guide",
    filenameBase: "open-book-exam-student-guide",
    html: `
      <h4>1. Signing In &amp; Account Activation</h4>
      <ul>
        <li><strong>Gmail / Google Users:</strong> Sign up or sign in with Google Sign-In or Gmail + Password.</li>
        <li><strong>Institutional Students:</strong> Open <em>Sign Up &rarr; Student ID</em>, enter the <strong>Student ID</strong> and <strong>Registration Key</strong> given by your Administrator, type your Full Name, and create your password. Afterwards use <em>Sign In &rarr; Student ID</em>.</li>
      </ul>
      <h4>2. Portal Tabs (Live, Practice &amp; Results)</h4>
      <ul>
        <li><strong>My Live Tests:</strong> Proctored exams assigned to <code>General</code> or your subject category. Live tests follow configured attempt limits (usually 1) and record official marks &amp; ranks.</li>
        <li><strong>Practice &amp; Attempted:</strong> Attempt turned-over or non-assigned tests unlimited times with no proctoring and no impact on saved ranks/database.</li>
        <li><strong>My Results:</strong> View marks, percentage, and official rank for every live exam attempted. Click any row to inspect the <strong>Top 5 Leaderboard</strong>, question-by-question answers, solutions, and time analytics.</li>
      </ul>
      <h4>3. Taking an Exam &amp; Bilingual Switch</h4>
      <ul>
        <li><strong>Question Navigator:</strong> Track progress by color — <span style="color:#34d399">Green</span> (Answered), <span style="color:#fbbf24">Amber</span> (Marked for Review), and <span style="color:#22d3ee">Cyan</span> (Current Question).</li>
        <li><strong>Bilingual Toggle:</strong> Whenever a question includes a secondary language (e.g. Hindi), an <strong>English / Hindi</strong> switch appears in the question header so you can switch languages anytime.</li>
        <li><strong>Mobile View:</strong> Tap the <strong>Navigator</strong> button inside the test runner to show or collapse the question palette on smaller screens.</li>
      </ul>
      <h4>4. Proctoring &amp; Fullscreen Rules (Live Tests)</h4>
      <ul>
        <li>Live tests start in fullscreen mode. Switching browser tabs, opening other apps, or exiting fullscreen triggers a <strong>15-second warning</strong> on the first brief switch (&le; 15s).</li>
        <li>Exceeding 15 seconds or repeating a violation freezes the exam screen and notifies the Administrator, who can either <strong>Resume</strong> your exam (preserving remaining time &amp; responses) or <strong>Finish</strong> it immediately. If remaining time expires while frozen, the test auto-submits automatically.</li>
      </ul>
    `,
  };
}

function openHelpModal(requestedRole = null) {
  const defaultRole = window.AppState.user?.role === "admin" ? "admin" : "student";
  const activeRole = requestedRole || defaultRole;
  const guide = getUserGuideContent(activeRole);
  const canSwitch = window.AppState.user?.role === "admin";

  openGenericModal(`
    <div style="margin-bottom:14px;">
      <span class="eyebrow">SUPPORT &amp; DOCUMENTATION</span>
      <h3 style="margin:4px 0 0">Help Center &amp; User Guide</h3>
    </div>

    <div class="help-contact-box">
      <div>
        <div class="eyebrow" style="margin-bottom:2px;">CONTACT US</div>
        <strong>Vaibhav Yadav</strong>
        <div class="muted" style="font-size:0.86rem">
          Email: <a href="mailto:vaibhavrao4808@gmail.com" style="color:var(--cyan); text-decoration:none; font-weight:600;">vaibhavrao4808@gmail.com</a>
        </div>
      </div>
      <a class="btn btn-outline btn-sm" href="mailto:vaibhavrao4808@gmail.com?subject=Open%20Book%20Exam%20Support">Email Support</a>
    </div>

    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:10px;">
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <strong style="font-size:0.95rem;">${escapeHtml(guide.title)}</strong>
        ${
          canSwitch
            ? `<div class="lang-switch">
                <button type="button" class="lang-btn ${activeRole === "admin" ? "active" : ""}" onclick="openHelpModal('admin')">Admin Guide</button>
                <button type="button" class="lang-btn ${activeRole === "student" ? "active" : ""}" onclick="openHelpModal('student')">Student Guide</button>
              </div>`
            : ""
        }
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <button class="btn btn-primary btn-sm" type="button" onclick="downloadUserGuide('html', '${activeRole}')">Download HTML Guide</button>
        <button class="btn btn-outline btn-sm" type="button" onclick="downloadUserGuide('txt', '${activeRole}')">Download Text (.txt)</button>
      </div>
    </div>

    <div class="help-guide-html" id="help-guide-html-view">
      ${guide.html}
    </div>
  `);
}

function downloadUserGuide(format = "html", guideRole = "student") {
  const guide = getUserGuideContent(guideRole);
  let content = "";
  let mime = "text/html;charset=utf-8";
  let ext = "html";

  if (format === "txt") {
    const tmp = document.createElement("div");
    tmp.innerHTML = guide.html;
    const lines = [
      guide.title,
      "=".repeat(guide.title.length),
      "Contact: Vaibhav Yadav <vaibhavrao4808@gmail.com>",
      "",
    ];
    tmp.querySelectorAll("h4, li").forEach((el) => {
      if (el.tagName === "H4") {
        lines.push("", el.textContent.trim(), "-".repeat(el.textContent.trim().length));
      } else {
        lines.push(`* ${el.textContent.trim().replace(/\s+/g, " ")}`);
      }
    });
    content = lines.join("\n") + "\n";
    mime = "text/plain;charset=utf-8";
    ext = "txt";
  } else {
    content = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${escapeHtml(guide.title)}</title>
  <style>
    body { font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; max-width: 820px; margin: 32px auto; padding: 0 20px; line-height: 1.65; color: #0f172a; background: #f8fafc; }
    .card { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 24px; box-shadow: 0 8px 24px rgba(15,23,42,0.06); }
    h1 { margin-top: 0; font-size: 1.5rem; color: #0e7490; }
    h4 { margin: 20px 0 6px; color: #0f172a; font-size: 1.05rem; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }
    .contact { background: #ecfeff; border: 1px solid #a5f3fc; border-radius: 8px; padding: 12px 16px; margin-bottom: 18px; }
    code { background: #f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 0.9em; }
  </style>
</head>
<body>
  <div class="card">
    <h1>${escapeHtml(guide.title)}</h1>
    <div class="contact">
      <strong>Contact Us:</strong> Vaibhav Yadav &bull; <a href="mailto:vaibhavrao4808@gmail.com">vaibhavrao4808@gmail.com</a>
    </div>
    ${guide.html}
  </div>
</body>
</html>`;
  }

  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${guide.filenameBase}.${ext}`;
  a.click();
  URL.revokeObjectURL(url);
  showToast(`Downloaded ${guide.filenameBase}.${ext}`, "success");
}
