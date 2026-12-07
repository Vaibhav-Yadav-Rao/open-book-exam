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

document.addEventListener("DOMContentLoaded", async () => {
  initTheme();
  bindGlobalEvents();
  await loadAuthConfig();
  await restoreSession();
  await loadHomepageExams();
});

async function loadAuthConfig() {
  try {
    const cfg = await apiRequest("GET", "/api/auth/config");
    AuthConfig.google_enabled = Boolean(cfg.google_enabled && cfg.google_client_id);
    AuthConfig.google_client_id = cfg.google_client_id || "";
    if (AuthConfig.google_enabled && !AuthConfig.gsi_loaded) {
      const s = document.createElement("script");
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
  } catch {
    // Fallback to standard email/password auth
  }
}

function bindGlobalEvents() {
  document.getElementById("nav-brand").addEventListener("click", (e) => {
    e.preventDefault();
    navigateTo("home");
  });

  document.querySelectorAll(".nav-link[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => navigateTo(btn.dataset.nav));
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
    stuBtn.classList.add("hidden");
    admBtn.classList.add("hidden");
    if (heroSignupBtn) heroSignupBtn.classList.remove("hidden");
    if (heroPortalBtn) heroPortalBtn.classList.add("hidden");
    authArea.innerHTML = `
      <button class="btn btn-ghost" onclick="openAuthModal('login', 'gmail')">Sign In</button>
      <button class="btn btn-primary" onclick="openAuthModal('signup', 'gmail')">Sign Up</button>
    `;
    return;
  }

  if (heroSignupBtn) heroSignupBtn.classList.add("hidden");
  if (heroPortalBtn) {
    heroPortalBtn.classList.remove("hidden");
    heroPortalBtn.textContent = user.role === "admin" ? "Open Admin Console" : "Go to My Quizzes";
  }

  const roleLabel =
    user.role === "admin" ? "Admin" : user.role === "student" ? `Student (${user.student_id})` : "Gmail User";

  if (user.role === "admin") {
    admBtn.classList.remove("hidden");
    stuBtn.classList.add("hidden");
  } else {
    admBtn.classList.add("hidden");
    stuBtn.classList.remove("hidden");
  }

  authArea.innerHTML = `
    <div class="user-chip">
      <span class="badge ${user.role === "admin" ? "badge-rose" : "badge-cyan"}">${escapeHtml(roleLabel)}</span>
      <span class="user-chip-name">${escapeHtml(user.username)}</span>
    </div>
    <button class="btn btn-ghost btn-sm" onclick="logoutUser()">Logout</button>
  `;
}

async function logoutUser() {
  stopRunnerTimer();
  try {
    await apiRequest("POST", "/api/auth/logout");
  } catch {
    // Ignore
  }
  setAuthToken(null);
  window.AppState.user = null;
  updateNavForUser();
  navigateTo("home");
  await loadHomepageExams();
  showToast("Signed out cleanly.", "info");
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
    window.AppState.publicData = data;

    document.getElementById("stat-live-exams").textContent = data.stats.live_exams ?? 0;
    document.getElementById("stat-total-questions").textContent = data.stats.total_questions ?? 0;
    document.getElementById("stat-total-attempts").textContent = data.stats.total_attempts ?? 0;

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
    if (!data.exams.length) {
      listEl.innerHTML = `<div class="glass-card muted">No matching exams found.</div>`;
      return;
    }
    listEl.innerHTML = data.exams.map((ex) => renderExamCardHtml(ex, false)).join("");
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
  window.google.accounts.id.renderButton(target, {
    theme: document.documentElement.getAttribute("data-theme") === "light" ? "outline" : "filled_black",
    size: "large",
    width: 380,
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
