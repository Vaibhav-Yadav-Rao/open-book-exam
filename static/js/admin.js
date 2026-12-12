/* Admin Console: Exam Builder, Bulk Importer, Student Registry, and Cohort Analytics */

let AdminState = {
  activeTab: "overview",
  editingExamId: null,
  examLifecycleFilter: "all",
  examsCache: [],
  studentsCache: [],
  subjectsCache: [],
  importPreviewData: null,
  proctorPollTimer: null,
};

function truncateWords(text, maxWords = 25) {
  const s = String(text || "").trim();
  if (!s) return "";
  const words = s.split(/\s+/);
  if (words.length <= maxWords) return s;
  return `${words.slice(0, maxWords).join(" ")}...`;
}

function buildSubjectOptionsHtml(selectedVal = "", includeGeneral = false) {
  const list = AdminState.subjectsCache || [];
  const names = new Set(list.map((s) => s.name));
  const opts = [];
  if (includeGeneral) {
    opts.push(`<option value="General" ${(!selectedVal || selectedVal.toLowerCase() === "general") ? "selected" : ""}>General (All Students)</option>`);
  }
  list.forEach((s) => {
    const sel = String(selectedVal || "").trim().toLowerCase() === s.name.trim().toLowerCase() ? "selected" : "";
    opts.push(`<option value="${escapeHtml(s.name)}" ${sel}>${escapeHtml(s.name)}</option>`);
  });
  if (selectedVal && selectedVal.toLowerCase() !== "general" && !Array.from(names).some((n) => n.toLowerCase() === selectedVal.trim().toLowerCase())) {
    opts.push(`<option value="${escapeHtml(selectedVal)}" selected>${escapeHtml(selectedVal)}</option>`);
  }
  return opts.join("");
}

function buildCategoryCheckboxesHtml(prefix, currentTagStr = "") {
  const activeSet = new Set(
    String(currentTagStr || "")
      .split(",")
      .map((x) => x.trim().toLowerCase())
      .filter(Boolean)
  );
  const subs = AdminState.subjectsCache || [];
  if (!subs.length) {
    return `<div class="muted" style="font-size:0.8rem">No subjects in Subject List yet. Add subjects in Students &amp; Categories.</div>`;
  }
  return `
    <div style="display:flex; flex-wrap:wrap; gap:8px;">
      ${subs
        .map(
          (s) => `
        <label class="sec-chip" style="cursor:pointer; display:inline-flex; align-items:center; gap:6px; padding:6px 10px;">
          <input type="checkbox" class="${prefix}-cat-chk" value="${escapeHtml(s.name)}" ${activeSet.has(s.name.trim().toLowerCase()) ? "checked" : ""} />
          <span>${escapeHtml(s.name)}</span>
        </label>`
        )
        .join("")}
    </div>
  `;
}

function stopAdminProctorPolling() {
  if (AdminState.proctorPollTimer) {
    clearInterval(AdminState.proctorPollTimer);
    AdminState.proctorPollTimer = null;
  }
}

function startAdminProctorPolling() {
  if (AdminState.proctorPollTimer) return;
  if (AdminState.activeTab !== "proctoring" && AdminState.activeTab !== "live-candidates") {
    refreshAdminBadges();
  }
  AdminState.proctorPollTimer = setInterval(async () => {
    if (window.AppState.activeView !== "admin" || window.AppState.user?.role !== "admin") {
      stopAdminProctorPolling();
      return;
    }
    if (document.hidden) return;
    if (AdminState.activeTab === "proctoring") {
      await renderAdminProctoring(true);
    } else if (AdminState.activeTab === "live-candidates") {
      await renderAdminLiveCandidates(true);
    } else {
      await refreshAdminBadges();
    }
  }, 6000);
}

async function refreshAdminBadges() {
  try {
    const counts = await apiRequest("GET", "/api/admin/badges");
    const pBtn = document.getElementById("admin-proctor-tab-btn");
    if (pBtn) {
      const cnt = counts.frozen_count || 0;
      pBtn.innerHTML = cnt > 0
        ? `Proctoring Monitor <span class="badge badge-rose">${cnt} Frozen</span>`
        : "Proctoring Monitor";
    }
    const lBtn = document.getElementById("admin-live-tab-btn");
    if (lBtn) {
      const lCnt = counts.live_candidates_count || 0;
      lBtn.innerHTML = lCnt > 0
        ? `Live Test Monitor <span class="badge badge-emerald">${lCnt} Active</span>`
        : "Live Test Monitor";
    }
  } catch {
    // Ignore silent background badge errors
  }
}

async function loadAdminDashboard(tab = null) {
  if (tab) AdminState.activeTab = tab;
  document.querySelectorAll("#admin-tabs .tab-pill").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.admTab === AdminState.activeTab);
  });
  startAdminProctorPolling();

  try {
    if (AdminState.activeTab === "overview") await renderAdminOverview();
    else if (AdminState.activeTab === "exams") await renderAdminExams();
    else if (AdminState.activeTab === "import") await renderAdminImport();
    else if (AdminState.activeTab === "students") await renderAdminStudents();
    else if (AdminState.activeTab === "live-candidates") await renderAdminLiveCandidates();
    else if (AdminState.activeTab === "analytics") await renderAdminAnalytics();
    else if (AdminState.activeTab === "proctoring") await renderAdminProctoring();
  } catch (err) {
    showToast(err.message || "Failed to load admin view.", "error");
    const box = document.getElementById("admin-content");
    if (box) {
      box.innerHTML = `
        <div class="glass-card" style="border-color:rgba(244,63,94,0.45)">
          <h3 style="margin:0 0 8px; color:var(--rose)">Unable to Load Section</h3>
          <p class="muted" style="margin:0 0 14px">${escapeHtml(err.message || "Request failed.")}</p>
          <button class="btn btn-outline btn-sm" type="button" onclick="loadAdminDashboard('${escapeHtml(AdminState.activeTab)}')">Retry</button>
        </div>
      `;
    }
  }
}

async function renderAdminOverview() {
  const data = await apiRequest("GET", "/api/admin/overview");
  const s = data.stats;
  const recent = data.recent_attempts || [];

  document.getElementById("admin-content").innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Total Exams</div>
        <div class="kpi-value" style="color:var(--cyan)">${s.total_exams}</div>
        <div class="kpi-sub">${s.live_exams} Live • ${s.attempted_exams ?? s.over_exams} Attempted • ${s.unpublished_exams ?? s.draft_exams} Unpublished</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Question Bank</div>
        <div class="kpi-value" style="color:var(--indigo)">${s.total_questions}</div>
        <div class="kpi-sub">Across all sections</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Registered Students</div>
        <div class="kpi-value" style="color:var(--emerald)">${s.students_total}</div>
        <div class="kpi-sub">${s.students_activated} Activated • ${s.students_pending} Pending Signup</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Gmail Users &amp; Attempts</div>
        <div class="kpi-value">${s.gmail_users} <span style="font-size:1rem;color:var(--text-muted)">/ ${s.total_attempts}</span></div>
        <div class="kpi-sub">Gmail Users / Total Submissions</div>
      </div>
    </div>

    <div class="glass-card">
      <div class="section-head" style="margin-bottom:14px">
        <h3 style="margin:0">Recent Candidate Submissions</h3>
        <div style="display:flex; gap:8px;">
          <button class="btn btn-outline btn-sm" onclick="loadAdminDashboard('exams')">Manage Exams</button>
          <button class="btn btn-primary btn-sm" onclick="loadAdminDashboard('import')">Bulk Import Questions</button>
        </div>
      </div>
      ${
        recent.length
          ? `<div class="table-wrap"><table class="data-table">
              <thead><tr><th>Candidate</th><th>Type</th><th>Exam</th><th>Score</th><th>Time</th><th>Action</th></tr></thead>
              <tbody>
                ${recent
                  .map(
                    (r) => `
                  <tr>
                    <td><strong>${escapeHtml(r.username)}</strong> ${r.student_id ? `<span class="mono muted">(${escapeHtml(r.student_id)})</span>` : ""}</td>
                    <td><span class="badge badge-slate">${escapeHtml(r.role)} • ${escapeHtml(r.campus_type)}</span></td>
                    <td>${escapeHtml(r.exam_title)}</td>
                    <td class="mono">${r.total_score} / ${r.max_score} (${r.percentage}%)</td>
                    <td class="mono">${formatReadableTime(r.total_time_spent_seconds)}</td>
                    <td><button class="btn btn-ghost btn-sm" onclick="viewAttemptResult(${r.id})">Inspect</button></td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
          : `<div class="muted">No submissions yet.</div>`
      }
    </div>
  `;
}

async function renderAdminExams() {
  const data = await apiRequest("GET", "/api/admin/exams");
  AdminState.examsCache = data.exams || [];
  if (data.subjects) AdminState.subjectsCache = data.subjects;

  if (AdminState.editingExamId) {
    const target = AdminState.examsCache.find((e) => e.id === AdminState.editingExamId);
    if (target) {
      renderAdminExamBuilder(target);
      return;
    }
    AdminState.editingExamId = null;
  }

  const lf = AdminState.examLifecycleFilter || "all";
  const cntLive = AdminState.examsCache.filter((e) => e.status === "live").length;
  const cntAtt = AdminState.examsCache.filter((e) => e.status === "over").length;
  const cntUnpub = AdminState.examsCache.filter((e) => e.status === "draft").length;

  const filteredExams = AdminState.examsCache.filter((ex) => {
    if (lf === "live") return ex.status === "live";
    if (lf === "attempted") return ex.status === "over";
    if (lf === "unpublished") return ex.status === "draft";
    return true;
  });

  const rowsHtml = filteredExams
    .map((ex) => {
      const statusBadge =
        ex.status === "live"
          ? `<span class="badge badge-emerald">LIVE (PROCTORED)</span>`
          : ex.status === "over"
          ? `<span class="badge badge-slate">ATTEMPTED (PRACTICE)</span>`
          : `<span class="badge badge-amber">UNPUBLISHED</span>`;
      const tCat = ex.target_category || "General";
      const relMode = ex.result_release_mode || "instant";
      const relReleased = ex.results_released !== false;
      const relBadge =
        relMode === "instant"
          ? ""
          : relReleased
          ? `<span class="badge badge-emerald">Results Released</span>`
          : relMode === "scheduled" && ex.result_release_at
          ? `<span class="badge badge-amber">Auto-Release: ${escapeHtml(new Date(ex.result_release_at).toLocaleString())}</span>`
          : `<span class="badge badge-amber">Results Pending Approval</span>`;
      return `
        <tr>
          <td>
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:3px;">
              <strong>${escapeHtml(ex.title)}</strong>
              <span class="badge badge-slate mono">ID: ${escapeHtml(ex.exam_code || `OBE-${1000 + ex.id}`)}</span>
            </div>
            <div class="muted" style="font-size:0.78rem">${ex.section_count} Sections • ${ex.total_questions} Questions • ${ex.total_marks} Marks • Limit: ${ex.max_attempts === 0 ? "Unlimited" : `${ex.max_attempts} attempt(s)`}</div>
          </td>
          <td>
            <span class="badge badge-cyan">${escapeHtml(ex.subject)}</span>
            <span class="badge badge-indigo">Target: ${escapeHtml(tCat)}</span>
            <span class="badge badge-slate">${escapeHtml(ex.scope)} • ${escapeHtml(ex.level)}</span>
          </td>
          <td>${timingModeLabel(ex.timing_mode, ex.total_time_seconds)}</td>
          <td>${statusBadge} ${relBadge}</td>
          <td class="mono">${ex.attempt_count || 0}</td>
          <td>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              <button class="btn btn-outline btn-sm" onclick="openExamBuilder(${ex.id})">Builder / Edit</button>
              ${
                !relReleased
                  ? `<button class="btn btn-success btn-sm" onclick="releaseExamResultsNow(${ex.id})" title="Declare results and notify all submitted students">Release Results</button>`
                  : ""
              }
              <button class="btn btn-ghost btn-sm" onclick="cloneExam(${ex.id})" title="Duplicate this exam as Unpublished Draft">Clone</button>
              <button class="btn btn-ghost btn-sm" onclick="downloadExamJson(${ex.id})" title="Download Question Paper as JSON">JSON &darr;</button>
              <button class="btn btn-ghost btn-sm" onclick="openAttemptLimitsModal(${ex.id})">Limits</button>
              ${
                ex.status !== "live"
                  ? `<button class="btn btn-success btn-sm" onclick="setExamStatus(${ex.id}, 'live')">Make Live</button>`
                  : `<button class="btn btn-ghost btn-sm" onclick="setExamStatus(${ex.id}, 'over')">Move to Attempted</button>`
              }
              ${
                ex.status !== "draft"
                  ? `<button class="btn btn-ghost btn-sm" onclick="setExamStatus(${ex.id}, 'draft')">Unpublish</button>`
                  : `<button class="btn btn-ghost btn-sm" onclick="setExamStatus(${ex.id}, 'over')">Move to Attempted</button>`
              }
              <button class="btn btn-danger btn-sm" onclick="deleteExam(${ex.id})">Delete</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  document.getElementById("admin-content").innerHTML = `
    <div class="glass-card">
      <div class="section-head" style="margin-bottom:14px">
        <div>
          <h3 style="margin:0">Examination Directory (Unpublished • Live • Attempted)</h3>
          <p class="muted" style="margin:4px 0 0; font-size:0.84rem">
            <strong>Live:</strong> Proctored &amp; ranked. <strong>Attempted:</strong> Unlimited unproctored practice (no DB result/rank). <strong>Unpublished:</strong> Hidden from students.
          </p>
        </div>
        <div style="display:flex; gap:8px;">
          <button class="btn btn-outline" onclick="loadAdminDashboard('import')">Import JSON</button>
          <button class="btn btn-primary" onclick="openCreateExamModal()">+ Create New Exam</button>
        </div>
      </div>

      <div class="tab-pills mb-12">
        <button class="tab-pill ${lf === "all" ? "active" : ""}" onclick="AdminState.examLifecycleFilter='all'; renderAdminExams();">All (${AdminState.examsCache.length})</button>
        <button class="tab-pill ${lf === "live" ? "active" : ""}" onclick="AdminState.examLifecycleFilter='live'; renderAdminExams();">Live (${cntLive})</button>
        <button class="tab-pill ${lf === "attempted" ? "active" : ""}" onclick="AdminState.examLifecycleFilter='attempted'; renderAdminExams();">Attempted / Practice (${cntAtt})</button>
        <button class="tab-pill ${lf === "unpublished" ? "active" : ""}" onclick="AdminState.examLifecycleFilter='unpublished'; renderAdminExams();">Unpublished (${cntUnpub})</button>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Exam Title</th><th>Subject &amp; Target Category</th><th>Timing</th><th>Lifecycle</th><th>Live Attempts</th><th>Actions</th></tr>
          </thead>
          <tbody>${rowsHtml || `<tr><td colspan="6" class="muted">No exams match this lifecycle filter.</td></tr>`}</tbody>
        </table>
      </div>
    </div>
  `;
}

function _toLocalDatetimeInputVal(isoStr) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function renderResultReleaseFieldsHtml(prefix, mode = "instant", releaseAt = "", released = true) {
  const m = mode || "instant";
  const localVal = _toLocalDatetimeInputVal(releaseAt);
  return `
    <div class="glass-card mb-12" style="padding:12px;">
      <div class="form-grid-2" style="align-items:end;">
        <div class="form-group" style="margin-bottom:0;">
          <label>Result &amp; Answer Key Release Policy</label>
          <select class="input-ctrl w-full" id="${prefix}-rel-mode" onchange="onResultReleaseModeChange('${prefix}')">
            <option value="instant" ${m === "instant" ? "selected" : ""}>Instant (Show right on submit)</option>
            <option value="manual" ${m === "manual" ? "selected" : ""}>After Admin Approval (Hold until released)</option>
            <option value="scheduled" ${m === "scheduled" ? "selected" : ""}>Scheduled Auto-Release (Time / Date)</option>
          </select>
        </div>
        <div style="font-size:0.8rem;" class="muted">
          ${
            m === "instant"
              ? "Students see score, rank &amp; solutions immediately upon submission."
              : released
              ? `<span class="badge badge-emerald">Results Declared &amp; Visible</span>`
              : `<span class="badge badge-amber">Results Currently Held</span> Students see submission confirmation until released.`
          }
        </div>
      </div>
      <div id="${prefix}-rel-sched-box" class="form-grid-2 mt-12 ${m === "scheduled" ? "" : "hidden"}" style="margin-top:10px;">
        <div class="form-group" style="margin-bottom:0;">
          <label>Auto-Release After (Minutes from now, optional)</label>
          <input type="number" min="1" class="input-ctrl w-full mono" id="${prefix}-rel-delay" placeholder="e.g. 60 (leave blank if using exact date)" />
        </div>
        <div class="form-group" style="margin-bottom:0;">
          <label>Or Exact Release Date &amp; Time</label>
          <input type="datetime-local" class="input-ctrl w-full" id="${prefix}-rel-at" value="${escapeHtml(localVal)}" />
        </div>
      </div>
    </div>
  `;
}

function onResultReleaseModeChange(prefix) {
  const mode = document.getElementById(`${prefix}-rel-mode`)?.value || "instant";
  document.getElementById(`${prefix}-rel-sched-box`)?.classList.toggle("hidden", mode !== "scheduled");
}

function readResultReleasePayload(prefix) {
  const mode = document.getElementById(`${prefix}-rel-mode`)?.value || "instant";
  const out = { result_release_mode: mode };
  if (mode === "scheduled") {
    const delayRaw = document.getElementById(`${prefix}-rel-delay`)?.value?.trim() || "";
    const dtRaw = document.getElementById(`${prefix}-rel-at`)?.value?.trim() || "";
    if (delayRaw) {
      out.result_release_delay_minutes = Math.max(1, Number(delayRaw));
    } else if (dtRaw) {
      const parsed = new Date(dtRaw);
      if (Number.isNaN(parsed.getTime())) {
        throw new Error("Please enter a valid scheduled release date and time.");
      }
      out.result_release_at = parsed.toISOString();
    } else {
      throw new Error("Enter either auto-release delay (minutes) or an exact release date/time.");
    }
  }
  return out;
}

async function releaseExamResultsNow(examId) {
  const ok = await showConfirmDialog({
    title: "Release Exam Results Now?",
    message: "This will unlock scores, rankings, and official answer keys for all submitted students and send them a notification.",
    confirmText: "Release Results",
  });
  if (!ok) return;
  try {
    const res = await apiRequest("POST", `/api/admin/exams/${examId}/release-results`, {});
    showToast(`Results released! ${res.notified_count || 0} student(s) notified.`, "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openCreateExamModal() {
  openGenericModal(`
    <h3 style="margin-top:0">Create New Assessment</h3>
    <form onsubmit="submitCreateExam(event)">
      <div class="form-grid-3">
        <div class="form-group">
          <label>Exam Title</label>
          <input class="input-ctrl w-full" id="ce-title" required placeholder="e.g. Data Structures Mid-Term" />
        </div>
        <div class="form-group">
          <label>Unique Test ID (Optional)</label>
          <input class="input-ctrl w-full mono" id="ce-exam-code" placeholder="Auto (e.g. OBE-1001)" maxlength="32" />
        </div>
        <div class="form-group">
          <label>Target Student Category (Allowed Live Group)</label>
          <select class="input-ctrl w-full" id="ce-target-cat">
            ${buildSubjectOptionsHtml("General", true)}
          </select>
        </div>
      </div>
      <div class="form-group">
        <label>Description</label>
        <textarea class="input-ctrl w-full" id="ce-desc" rows="2" placeholder="Overview shown to candidates..."></textarea>
      </div>
      <div class="form-grid-3">
        <div class="form-group">
          <label>Subject (from Subject List)</label>
          <select class="input-ctrl w-full" id="ce-subject" required>
            ${buildSubjectOptionsHtml(AdminState.subjectsCache[0]?.name || "Computer Science", false)}
          </select>
        </div>
        <div class="form-group">
          <label>Scope</label>
          <select class="input-ctrl w-full" id="ce-scope">
            <option value="Chapter">Chapter</option>
            <option value="Unit">Unit</option>
            <option value="Complete Test">Complete Test</option>
          </select>
        </div>
        <div class="form-group">
          <label>Difficulty Level</label>
          <select class="input-ctrl w-full" id="ce-level">
            <option value="Basic">Basic</option>
            <option value="Advance">Advance</option>
          </select>
        </div>
      </div>
      <div class="form-grid-3">
        <div class="form-group">
          <label>Timing Mode</label>
          <select class="input-ctrl w-full" id="ce-timing">
            <option value="overall">Overall Exam Timer</option>
            <option value="per_section">Restricted Per-Section Timers</option>
            <option value="unrestricted">Unrestricted (No Timer)</option>
          </select>
        </div>
        <div class="form-group">
          <label>Overall Time (Minutes)</label>
          <input type="number" min="0" class="input-ctrl w-full" id="ce-minutes" value="30" />
        </div>
        <div class="form-group">
          <label>Lifecycle Status</label>
          <select class="input-ctrl w-full" id="ce-status">
            <option value="draft">Unpublished (Hidden)</option>
            <option value="live">Live (Proctored)</option>
            <option value="over">Attempted (Practice)</option>
          </select>
        </div>
      </div>
      <div class="form-grid-3">
        <div class="form-group">
          <label>Attempt Limit (0 = Unlimited)</label>
          <input type="number" min="0" class="input-ctrl w-full mono" id="ce-max-attempts" value="1" />
        </div>
        <div class="form-group" style="display:flex; align-items:end; padding-bottom:8px;">
          <label><input type="checkbox" id="ce-rand-q" checked /> Randomize Questions</label>
        </div>
        <div class="form-group" style="display:flex; align-items:end; padding-bottom:8px;">
          <label><input type="checkbox" id="ce-rand-o" checked /> Randomize Options</label>
        </div>
      </div>
      ${renderResultReleaseFieldsHtml("ce", "instant", "", true)}
      <button class="btn btn-primary w-full" type="submit">Create Exam &amp; Open Builder</button>
    </form>
  `);
}

async function submitCreateExam(e) {
  e.preventDefault();
  try {
    const relPayload = readResultReleasePayload("ce");
    const customCode = (document.getElementById("ce-exam-code")?.value || "").trim();
    const res = await apiRequest("POST", "/api/admin/exams", {
      title: document.getElementById("ce-title").value,
      ...(customCode ? { exam_code: customCode } : {}),
      target_category: document.getElementById("ce-target-cat").value || "General",
      description: document.getElementById("ce-desc").value,
      subject: document.getElementById("ce-subject").value,
      scope: document.getElementById("ce-scope").value,
      level: document.getElementById("ce-level").value,
      timing_mode: document.getElementById("ce-timing").value,
      total_time_seconds: (Number(document.getElementById("ce-minutes").value) || 0) * 60,
      status: document.getElementById("ce-status").value,
      max_attempts: Number(document.getElementById("ce-max-attempts").value ?? 1),
      randomize_questions: document.getElementById("ce-rand-q").checked,
      randomize_options: document.getElementById("ce-rand-o").checked,
      ...relPayload,
    });
    closeGenericModal();
    AdminState.editingExamId = res.exam.id;
    showToast("Exam created! Add sections and questions below.", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function setExamStatus(examId, status) {
  const label = status === "live" ? "LIVE" : status === "over" ? "ATTEMPTED (PRACTICE)" : "UNPUBLISHED";
  try {
    await apiRequest("PUT", `/api/admin/exams/${examId}`, { status });
    showToast(`Exam moved to ${label}.`, "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openAdminExamFromHome(examId) {
  AdminState.activeTab = "exams";
  AdminState.editingExamId = examId;
  navigateTo("admin");
}

async function deleteExam(examId) {
  const ok = await showConfirmDialog({
    title: "Delete Examination?",
    message: "This will permanently delete the exam, all sections, questions, and submitted attempts.",
    confirmText: "Delete Exam",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("DELETE", `/api/admin/exams/${examId}`);
    if (AdminState.editingExamId === examId) AdminState.editingExamId = null;
    if (AdminState.analyticsExamId === examId) AdminState.analyticsExamId = null;
    showToast("Exam deleted permanently from all views & records.", "success");
    await renderAdminExams();
    if (typeof refreshAdminBadges === "function") refreshAdminBadges();
    if (typeof refreshNotifications === "function") refreshNotifications();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openExamBuilder(examId) {
  AdminState.editingExamId = examId;
  await renderAdminExams();
}

async function cloneExam(examId) {
  try {
    const res = await apiRequest("POST", `/api/admin/exams/${examId}/clone`, {});
    AdminState.editingExamId = res.exam.id;
    showToast(`Cloned exam as "${res.exam.title}" (Unpublished).`, "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message || "Unable to clone exam.", "error");
  }
}

async function downloadExamJson(examId) {
  try {
    const payload = await apiRequest("GET", `/api/admin/exams/${examId}/export`);
    const title = payload?.exam?.title || `exam_${examId}`;
    const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || `exam_${examId}`;
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast(`Downloaded ${slug}.json`, "success");
  } catch (err) {
    showToast(err.message || "Unable to export exam JSON.", "error");
  }
}

function renderAdminExamBuilder(ex) {
  const sectionsHtml = (ex.sections || [])
    .map(
      (s) => `
    <div class="glass-card mb-20" style="border-color:rgba(129,140,248,0.3)">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:10px; margin-bottom:14px;">
        <div>
          <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:6px;">
            <h3 style="margin:0">${escapeHtml(s.title)}</h3>
            <span class="badge badge-cyan">${qTypeLabel(s.question_type)} ONLY</span>
            <span class="badge badge-emerald">+${s.marks_per_question} Marks</span>
            <span class="badge badge-rose">-${s.negative_marks} Neg</span>
            <span class="badge badge-slate">${s.time_limit_seconds > 0 ? formatReadableTime(s.time_limit_seconds) : "Unrestricted"}</span>
            ${(s.questions_to_serve || 0) > 0 ? `<span class="badge badge-amber">Random Pool: Serves ${s.questions_to_serve} of ${s.pool_total_questions ?? s.questions.length}</span>` : ""}
          </div>
          <div class="muted" style="font-size:0.82rem">${escapeHtml(s.description || "No section notes")}</div>
        </div>
        <div style="display:flex; gap:8px;">
          <button class="btn btn-primary btn-sm" onclick="openAddQuestionModal(${s.id})">+ Add Question</button>
          <button class="btn btn-outline btn-sm" onclick="openEditSectionModal(${s.id}, ${ex.id})">Edit Section</button>
          <button class="btn btn-danger btn-sm" onclick="deleteSection(${s.id})">Delete Section</button>
        </div>
      </div>

      ${
        s.questions.length
          ? `<div class="table-wrap"><table class="data-table">
              <thead><tr><th>#</th><th>Prompt</th><th>Answer</th><th>Marks</th><th>Actions</th></tr></thead>
              <tbody>
                ${s.questions
                  .map(
                    (q, idx) => `
                  <tr>
                    <td class="mono">${idx + 1}</td>
                    <td>
                      <div style="max-width:480px">${renderRichContent(q.prompt, q.image_url || "")}</div>
                      <div class="muted" style="font-size:0.75rem">${escapeHtml(q.topic || "")} ${q.difficulty ? `• ${escapeHtml(q.difficulty)}` : ""}</div>
                    </td>
                    <td class="mono">${escapeHtml(
                      typeof q.correct_answer === "object" && !Array.isArray(q.correct_answer)
                        ? `${q.correct_answer.value} (±${q.correct_answer.tolerance})`
                        : Array.isArray(q.correct_answer)
                        ? q.correct_answer.join(", ")
                        : q.correct_answer
                    )}</td>
                    <td class="mono">+${q.effective_marks} / -${q.effective_negative_marks}</td>
                    <td>
                      <div style="display:flex; gap:6px; flex-wrap:wrap;">
                        <button class="btn btn-outline btn-sm" onclick="openEditQuestionModal(${q.id}, ${ex.id})">Edit</button>
                        <button class="btn btn-danger btn-sm" onclick="deleteQuestion(${q.id})">Remove</button>
                      </div>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
          : `<div class="muted" style="font-size:0.85rem">No questions in this section yet. Add manually or use Bulk Import.</div>`
      }
    </div>
  `
    )
    .join("");

  document.getElementById("admin-content").innerHTML = `
    <div class="mb-20" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
      <button class="btn btn-ghost btn-sm" onclick="AdminState.editingExamId=null; renderAdminExams();">&larr; Back to All Exams</button>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        ${
          ex.results_released === false
            ? `<button class="btn btn-success btn-sm" onclick="releaseExamResultsNow(${ex.id})">Release Results Now</button>`
            : ""
        }
        <button class="btn btn-outline btn-sm" onclick="cloneExam(${ex.id})">Clone Exam</button>
        <button class="btn btn-outline btn-sm" onclick="downloadExamJson(${ex.id})">Download JSON</button>
        <button class="btn btn-outline btn-sm" onclick="openAttemptLimitsModal(${ex.id})">Attempt Limits (${ex.max_attempts === 0 ? "∞" : ex.max_attempts})</button>
        ${
          ex.status !== "live"
            ? `<button class="btn btn-success btn-sm" onclick="setExamStatus(${ex.id}, 'live')">Make Live</button>`
            : `<button class="btn btn-ghost btn-sm" onclick="setExamStatus(${ex.id}, 'over')">Move to Attempted</button>`
        }
        ${ex.status !== "draft" ? `<button class="btn btn-ghost btn-sm" onclick="setExamStatus(${ex.id}, 'draft')">Unpublish</button>` : ""}
        <button class="btn btn-primary btn-sm" onclick="openAddSectionModal(${ex.id})">+ Add Section</button>
      </div>
    </div>

    <div class="glass-card mb-20">
      <div class="eyebrow">EXAM METADATA &amp; PARAMETERS</div>
      <form onsubmit="submitUpdateExamMeta(event, ${ex.id})">
        <div class="form-grid-3">
          <div class="form-group">
            <label>Title</label>
            <input class="input-ctrl w-full" id="ue-title" value="${escapeHtml(ex.title)}" required />
          </div>
          <div class="form-group">
            <label>Unique Test ID</label>
            <input class="input-ctrl w-full mono" id="ue-exam-code" value="${escapeHtml(ex.exam_code || `OBE-${1000 + ex.id}`)}" required maxlength="32" />
          </div>
          <div class="form-group">
            <label>Subject</label>
            <select class="input-ctrl w-full" id="ue-subject" required>
              ${buildSubjectOptionsHtml(ex.subject, false)}
            </select>
          </div>
        </div>
        <div class="form-group">
          <label>Target Student Category (Allowed Live Group)</label>
          <select class="input-ctrl w-full" id="ue-target-cat">
            ${buildSubjectOptionsHtml(ex.target_category || "General", true)}
          </select>
        </div>
        <div class="form-group">
          <label>Description</label>
          <input class="input-ctrl w-full" id="ue-desc" value="${escapeHtml(ex.description)}" />
        </div>
        <div class="form-grid-3">
          <div class="form-group">
            <label>Scope</label>
            <select class="input-ctrl w-full" id="ue-scope">
              ${["Chapter", "Unit", "Complete Test"].map((v) => `<option ${ex.scope === v ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </div>
          <div class="form-group">
            <label>Level</label>
            <select class="input-ctrl w-full" id="ue-level">
              ${["Basic", "Advance"].map((v) => `<option ${ex.level === v ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </div>
          <div class="form-group">
            <label>Timing Mode</label>
            <select class="input-ctrl w-full" id="ue-timing">
              <option value="overall" ${ex.timing_mode === "overall" ? "selected" : ""}>Overall Timer</option>
              <option value="per_section" ${ex.timing_mode === "per_section" ? "selected" : ""}>Per-Section Timers</option>
              <option value="unrestricted" ${ex.timing_mode === "unrestricted" ? "selected" : ""}>Unrestricted</option>
            </select>
          </div>
        </div>
        <div class="form-grid-3" style="align-items:end">
          <div class="form-group">
            <label>Overall Time (Minutes)</label>
            <input type="number" min="0" class="input-ctrl w-full" id="ue-minutes" value="${Math.round((ex.total_time_seconds || 0) / 60)}" />
          </div>
          <div class="form-group">
            <label>Attempt Limit (All Users, 0=∞)</label>
            <input type="number" min="0" class="input-ctrl w-full mono" id="ue-max-attempts" value="${ex.max_attempts ?? 1}" />
          </div>
          <div class="form-group">
            <label>Lifecycle Status</label>
            <select class="input-ctrl w-full" id="ue-status">
              <option value="draft" ${ex.status === "draft" ? "selected" : ""}>Unpublished (Hidden)</option>
              <option value="live" ${ex.status === "live" ? "selected" : ""}>Live (Proctored)</option>
              <option value="over" ${ex.status === "over" ? "selected" : ""}>Attempted (Practice Only)</option>
            </select>
          </div>
        </div>
        ${renderResultReleaseFieldsHtml("ue", ex.result_release_mode || "instant", ex.result_release_at || "", ex.results_released !== false)}
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; margin-top:4px; font-size:0.86rem;">
          <div style="display:flex; gap:18px;">
            <label><input type="checkbox" id="ue-rand-q" ${ex.randomize_questions ? "checked" : ""} /> Randomize Questions</label>
            <label><input type="checkbox" id="ue-rand-o" ${ex.randomize_options ? "checked" : ""} /> Randomize Options</label>
          </div>
          <button class="btn btn-primary" type="submit">Save Exam Settings</button>
        </div>
      </form>
    </div>

    ${sectionsHtml || `<div class="glass-card muted">No sections yet. Click "+ Add Section" to define a question type and marking scheme.</div>`}
  `;
}

async function submitUpdateExamMeta(e, examId) {
  e.preventDefault();
  try {
    const relPayload = readResultReleasePayload("ue");
    const customCode = (document.getElementById("ue-exam-code")?.value || "").trim();
    await apiRequest("PUT", `/api/admin/exams/${examId}`, {
      title: document.getElementById("ue-title").value,
      ...(customCode ? { exam_code: customCode } : {}),
      subject: document.getElementById("ue-subject").value,
      target_category: document.getElementById("ue-target-cat").value || "General",
      description: document.getElementById("ue-desc").value,
      scope: document.getElementById("ue-scope").value,
      level: document.getElementById("ue-level").value,
      timing_mode: document.getElementById("ue-timing").value,
      total_time_seconds: (Number(document.getElementById("ue-minutes").value) || 0) * 60,
      status: document.getElementById("ue-status").value,
      max_attempts: Number(document.getElementById("ue-max-attempts").value ?? 1),
      randomize_questions: document.getElementById("ue-rand-q").checked,
      randomize_options: document.getElementById("ue-rand-o").checked,
      ...relPayload,
    });
    showToast("Exam settings updated.", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

let AttemptLimitModalData = null;

async function openAttemptLimitsModal(examId) {
  try {
    const data = await apiRequest("GET", `/api/admin/exams/${examId}/attempt-limits`);
    AttemptLimitModalData = data;
    renderAttemptLimitsModalBody();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderAttemptLimitsModalBody() {
  const data = AttemptLimitModalData;
  if (!data) return;

  openGenericModal(`
    <h3 style="margin-top:0">Attempt Limits: ${escapeHtml(data.exam_title)}</h3>
    <p class="muted" style="font-size:0.84rem; margin-top:0">
      Default limit for all tests is <strong>1</strong>. Set <code>0</code> for unlimited attempts. Override for all users or selected users below.
    </p>

    <div class="glass-card mb-12" style="padding:14px;">
      <strong style="display:block; margin-bottom:8px;">1. Global Limit (All Users)</strong>
      <div style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
        <input type="number" min="0" id="lim-global-val" class="input-ctrl mono" style="width:110px" value="${data.max_attempts}" />
        <label style="font-size:0.82rem"><input type="checkbox" id="lim-clear-ov" /> Clear per-user overrides</label>
        <button class="btn btn-primary btn-sm" type="button" onclick="saveGlobalAttemptLimit(${data.exam_id})">Update for All Users</button>
      </div>
    </div>

    <div class="glass-card" style="padding:14px;">
      <strong style="display:block; margin-bottom:8px;">2. Selected Users Override</strong>
      <div class="filter-bar mb-12">
        <input class="input-ctrl" id="lim-user-search" placeholder="Search student/gmail..." oninput="renderAttemptLimitUsersTable()" />
        <button class="btn btn-ghost btn-sm" type="button" onclick="toggleAllLimitUsers(true)">Select All</button>
        <button class="btn btn-ghost btn-sm" type="button" onclick="toggleAllLimitUsers(false)">Clear</button>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:10px;">
        <input type="number" min="0" id="lim-selected-val" class="input-ctrl mono" style="width:120px" value="2" placeholder="Limit (0=∞)" />
        <button class="btn btn-outline btn-sm" type="button" onclick="applySelectedUserLimits(${data.exam_id}, false)">Apply Limit to Selected</button>
        <button class="btn btn-ghost btn-sm" type="button" onclick="applySelectedUserLimits(${data.exam_id}, true)">Reset Selected to Default</button>
      </div>
      <div class="table-wrap" style="max-height:260px; overflow-y:auto;" id="lim-users-table"></div>
    </div>
  `);

  renderAttemptLimitUsersTable();
}

function renderAttemptLimitUsersTable() {
  const data = AttemptLimitModalData;
  const wrap = document.getElementById("lim-users-table");
  if (!data || !wrap) return;
  const q = (document.getElementById("lim-user-search")?.value || "").toLowerCase();
  const list = data.users.filter((u) => {
    if (!q) return true;
    return `${u.username} ${u.student_id || ""} ${u.email || ""} ${u.class_name}`.toLowerCase().includes(q);
  });

  if (!list.length) {
    wrap.innerHTML = `<div class="muted" style="font-size:0.84rem">No registered students or Gmail users found yet.</div>`;
    return;
  }

  wrap.innerHTML = `
    <table class="data-table">
      <thead><tr><th></th><th>User</th><th>Identifier</th><th>Used / Limit</th></tr></thead>
      <tbody>
        ${list
          .map(
            (u) => `
          <tr>
            <td><input type="checkbox" class="lim-user-chk" value="${u.user_id}" /></td>
            <td><strong>${escapeHtml(u.username)}</strong><div class="muted" style="font-size:0.75rem">${escapeHtml(u.campus_type)}${u.class_name ? ` • ${escapeHtml(u.class_name)}` : ""}</div></td>
            <td class="mono">${escapeHtml(u.student_id || u.email || "--")}</td>
            <td class="mono">
              ${u.used_attempts} / ${u.effective_max_attempts === 0 ? "∞" : u.effective_max_attempts}
              ${u.override_max_attempts !== null ? `<span class="badge badge-indigo">Override</span>` : ""}
            </td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;
}

function toggleAllLimitUsers(checked) {
  document.querySelectorAll(".lim-user-chk").forEach((el) => {
    el.checked = checked;
  });
}

async function saveGlobalAttemptLimit(examId) {
  try {
    const val = Number(document.getElementById("lim-global-val").value);
    const clearOv = Boolean(document.getElementById("lim-clear-ov").checked);
    AttemptLimitModalData = await apiRequest("PUT", `/api/admin/exams/${examId}/attempt-limits`, {
      global_max_attempts: val,
      clear_overrides: clearOv,
    });
    showToast("Global attempt limit updated.", "success");
    renderAttemptLimitsModalBody();
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function applySelectedUserLimits(examId, resetDefault) {
  const userIds = Array.from(document.querySelectorAll(".lim-user-chk:checked")).map((el) => Number(el.value));
  if (!userIds.length) {
    showToast("Select at least one user first.", "error");
    return;
  }
  try {
    const val = resetDefault ? null : Number(document.getElementById("lim-selected-val").value);
    AttemptLimitModalData = await apiRequest("PUT", `/api/admin/exams/${examId}/attempt-limits`, {
      user_ids: userIds,
      user_max_attempts: val,
    });
    showToast(resetDefault ? "Reset selected users to exam default." : "Applied custom attempt limit to selected users.", "success");
    renderAttemptLimitsModalBody();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openAddSectionModal(examId) {
  openGenericModal(`
    <h3 style="margin-top:0">Add Section (Single Question Type)</h3>
    <form onsubmit="submitAddSection(event, ${examId})">
      <div class="form-group">
        <label>Section Title</label>
        <input class="input-ctrl w-full" id="as-title" required placeholder="e.g. Section A: Conceptual MCQ" />
      </div>
      <div class="form-group">
        <label>Section Description</label>
        <input class="input-ctrl w-full" id="as-desc" placeholder="Marking or instructions..." />
      </div>
      <div class="form-grid-2">
        <div class="form-group">
          <label>Question Type (Enforced for whole section)</label>
          <select class="input-ctrl w-full" id="as-type">
            <option value="single_choice">Single Option Correct</option>
            <option value="multi_choice">Multi Option Correct</option>
            <option value="numerical">Numerical Answer</option>
            <option value="one_word">One Word Answer</option>
            <option value="true_false">True / False</option>
          </select>
        </div>
        <div class="form-group">
          <label>Section Time Limit (Seconds, 0 = Unrestricted)</label>
          <input type="number" min="0" class="input-ctrl w-full" id="as-time" value="300" />
        </div>
      </div>
      <div class="form-grid-3">
        <div class="form-group">
          <label>Marks per Correct Question</label>
          <input type="number" step="0.25" min="0.25" class="input-ctrl w-full" id="as-marks" value="4" />
        </div>
        <div class="form-group">
          <label>Negative Marks on Wrong Answer (0 = None)</label>
          <input type="number" step="0.25" min="0" class="input-ctrl w-full" id="as-neg" value="1" />
        </div>
        <div class="form-group">
          <label>Random Pool Size (0 = Serve All)</label>
          <input type="number" min="0" class="input-ctrl w-full mono" id="as-pool" value="0" />
        </div>
      </div>
      <button class="btn btn-primary w-full" type="submit">Create Section</button>
    </form>
  `);
}

async function submitAddSection(e, examId) {
  e.preventDefault();
  try {
    await apiRequest("POST", `/api/admin/exams/${examId}/sections`, {
      title: document.getElementById("as-title").value,
      description: document.getElementById("as-desc").value,
      question_type: document.getElementById("as-type").value,
      time_limit_seconds: Number(document.getElementById("as-time").value) || 0,
      marks_per_question: Number(document.getElementById("as-marks").value) || 1,
      negative_marks: Number(document.getElementById("as-neg").value) || 0,
      questions_to_serve: Math.max(0, Number(document.getElementById("as-pool")?.value) || 0),
    });
    closeGenericModal();
    showToast("Section added!", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openEditSectionModal(secId, examId) {
  const ex = AdminState.examsCache.find((e) => e.id === examId);
  const sec = ex?.sections.find((s) => s.id === secId);
  if (!sec) return;
  openGenericModal(`
    <h3 style="margin-top:0">Edit Section</h3>
    <form onsubmit="submitEditSection(event, ${secId})">
      <div class="form-group"><label>Title</label><input class="input-ctrl w-full" id="es-title" value="${escapeHtml(sec.title)}" required /></div>
      <div class="form-group"><label>Description</label><input class="input-ctrl w-full" id="es-desc" value="${escapeHtml(sec.description)}" /></div>
      <div class="form-grid-2">
        <div class="form-group"><label>Time Limit (sec)</label><input type="number" min="0" class="input-ctrl w-full" id="es-time" value="${sec.time_limit_seconds}" /></div>
        <div class="form-group"><label>Random Pool Size (0 = All)</label><input type="number" min="0" class="input-ctrl w-full mono" id="es-pool" value="${sec.questions_to_serve || 0}" /></div>
        <div class="form-group"><label>Marks/Q</label><input type="number" step="0.25" min="0.25" class="input-ctrl w-full" id="es-marks" value="${sec.marks_per_question}" /></div>
        <div class="form-group"><label>Negative Marks</label><input type="number" step="0.25" min="0" class="input-ctrl w-full" id="es-neg" value="${sec.negative_marks}" /></div>
      </div>
      <button class="btn btn-primary w-full" type="submit">Update Section</button>
    </form>
  `);
}

async function submitEditSection(e, secId) {
  e.preventDefault();
  try {
    await apiRequest("PUT", `/api/admin/sections/${secId}`, {
      title: document.getElementById("es-title").value,
      description: document.getElementById("es-desc").value,
      time_limit_seconds: Number(document.getElementById("es-time").value) || 0,
      marks_per_question: Number(document.getElementById("es-marks").value) || 1,
      negative_marks: Number(document.getElementById("es-neg").value) || 0,
      questions_to_serve: Math.max(0, Number(document.getElementById("es-pool")?.value) || 0),
    });
    closeGenericModal();
    showToast("Section updated!", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteSection(secId) {
  const ok = await showConfirmDialog({
    title: "Delete Section?",
    message: "This will delete the section and all questions inside it, and recalculate existing attempt scores.",
    confirmText: "Delete Section",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("DELETE", `/api/admin/sections/${secId}`);
    showToast("Section deleted & scores recalculated.", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderQuestionDiagramFieldHtml(prefix, currentUrl = "") {
  const safe = sanitizeClientImageUrl(currentUrl);
  const inputId = `${prefix}-image-url`;
  const previewId = `${prefix}-image-preview`;
  return `
    <div class="glass-card mb-12" style="padding:12px;">
      <label style="display:block; font-weight:600; font-size:0.84rem; margin-bottom:6px;">
        Optional Diagram / Image (URL or PNG/JPG/WebP Upload &le; 420KB)
      </label>
      <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
        <input class="input-ctrl" style="flex:1 1 220px;" id="${inputId}" value="${escapeHtml(currentUrl || "")}"
               placeholder="https://... or upload image file" oninput="updateQuestionDiagramPreview('${inputId}', '${previewId}')" />
        <label class="btn btn-outline btn-sm" style="cursor:pointer; margin:0;">
          Upload Image
          <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden
                 onchange="onQuestionDiagramUpload(this, '${inputId}', '${previewId}')" />
        </label>
        <button type="button" class="btn btn-ghost btn-sm" onclick="clearQuestionDiagram('${inputId}', '${previewId}')">Clear</button>
      </div>
      <div id="${previewId}" style="margin-top:8px;">
        ${safe ? `<img class="q-diagram-img" src="${escapeHtml(safe)}" alt="Diagram preview" style="max-height:150px;" />` : ""}
      </div>
      <div class="muted" style="font-size:0.75rem; margin-top:4px;">
        Rich Formatting Tip: Use <code>$x^2 + \\frac{1}{2}$</code> for math formulas and <code>\`\`\`python ... \`\`\`</code> for code blocks.
      </div>
    </div>
  `;
}

function updateQuestionDiagramPreview(inputId, previewId) {
  const val = document.getElementById(inputId)?.value || "";
  const previewEl = document.getElementById(previewId);
  if (!previewEl) return;
  const safe = sanitizeClientImageUrl(val);
  previewEl.innerHTML = safe
    ? `<img class="q-diagram-img" src="${escapeHtml(safe)}" alt="Diagram preview" style="max-height:150px;" />`
    : val.trim()
    ? `<span class="muted" style="font-size:0.78rem; color:var(--rose);">Unsupported or unsafe image URL. Use https://, http://, /, or PNG/JPG/GIF/WebP base64.</span>`
    : "";
}

function clearQuestionDiagram(inputId, previewId) {
  const el = document.getElementById(inputId);
  if (el) el.value = "";
  updateQuestionDiagramPreview(inputId, previewId);
}

function onQuestionDiagramUpload(fileInput, inputId, previewId) {
  const file = fileInput.files?.[0];
  if (!file) return;
  if (file.size > 430 * 1024) {
    showToast("Image file is too large (max 420 KB).", "error");
    fileInput.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = (ev) => {
    const urlInput = document.getElementById(inputId);
    if (urlInput) {
      urlInput.value = String(ev.target?.result || "");
      updateQuestionDiagramPreview(inputId, previewId);
    }
  };
  reader.readAsDataURL(file);
}

function openAddQuestionModal(secId) {
  let sec = null;
  for (const ex of AdminState.examsCache || []) {
    sec = (ex.sections || []).find((s) => s.id === secId);
    if (sec) break;
  }
  if (!sec) return;
  const qType = sec.question_type;
  const secTitle = sec.title;
  let fieldsHtml = "";
  let altOptsHtml = "";
  if (qType === "single_choice" || qType === "multi_choice") {
    fieldsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Option A</label><input class="input-ctrl w-full" id="aq-opt-a" required /></div>
        <div class="form-group"><label>Option B</label><input class="input-ctrl w-full" id="aq-opt-b" required /></div>
        <div class="form-group"><label>Option C</label><input class="input-ctrl w-full" id="aq-opt-c" /></div>
        <div class="form-group"><label>Option D</label><input class="input-ctrl w-full" id="aq-opt-d" /></div>
      </div>
      <div class="form-group">
        <label>${qType === "single_choice" ? "Correct Option (A, B, C, or D)" : "Correct Options (pipe-separated, e.g. A|C)"}</label>
        <input class="input-ctrl w-full mono" id="aq-ans" required placeholder="${qType === "single_choice" ? "B" : "A|C"}" />
      </div>
    `;
    altOptsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Option A (Alt Language)</label><input class="input-ctrl w-full" id="aq-opt-a-alt" placeholder="विकल्प A" /></div>
        <div class="form-group"><label>Option B (Alt Language)</label><input class="input-ctrl w-full" id="aq-opt-b-alt" placeholder="विकल्प B" /></div>
        <div class="form-group"><label>Option C (Alt Language)</label><input class="input-ctrl w-full" id="aq-opt-c-alt" placeholder="विकल्प C" /></div>
        <div class="form-group"><label>Option D (Alt Language)</label><input class="input-ctrl w-full" id="aq-opt-d-alt" placeholder="विकल्प D" /></div>
      </div>
    `;
  } else if (qType === "numerical") {
    fieldsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Exact Numerical Value</label><input type="number" step="any" class="input-ctrl w-full mono" id="aq-ans" required /></div>
        <div class="form-group"><label>Allowed Tolerance (±)</label><input type="number" step="any" min="0" class="input-ctrl w-full mono" id="aq-tol" value="0.01" /></div>
      </div>
    `;
  } else if (qType === "one_word") {
    fieldsHtml = `
      <div class="form-group">
        <label>Accepted One-Word Answer(s) (separate synonyms with | )</label>
        <input class="input-ctrl w-full" id="aq-ans" required placeholder="e.g. recursion" />
      </div>
    `;
  } else if (qType === "true_false") {
    fieldsHtml = `
      <div class="form-group">
        <label>Correct Answer</label>
        <select class="input-ctrl w-full" id="aq-ans">
          <option value="True">True</option>
          <option value="False">False</option>
        </select>
      </div>
    `;
  }

  openGenericModal(`
    <h3 style="margin-top:0">Add ${qTypeLabel(qType)} Question</h3>
    <p class="muted" style="margin-top:0; font-size:0.84rem">Target Section: <strong>${escapeHtml(secTitle)}</strong></p>
    <form onsubmit="submitAddQuestion(event, ${secId}, '${qType}')">
      <div class="form-group">
        <label>Question Prompt (English / Primary)</label>
        <textarea class="input-ctrl w-full" id="aq-prompt" rows="3" required></textarea>
      </div>
      ${renderQuestionDiagramFieldHtml("aq", "")}
      ${fieldsHtml}

      <div class="glass-card mb-12" style="padding:14px;">
        <div class="form-grid-2" style="align-items:center; margin-bottom:8px;">
          <strong style="font-size:0.88rem">Optional Second Language (e.g. Hindi)</strong>
          <input class="input-ctrl w-full" id="aq-sec-lang" value="Hindi" placeholder="Language name (e.g. Hindi)" />
        </div>
        <p class="muted" style="margin:0 0 8px; font-size:0.78rem">If left blank, students will only see English. If filled, students can toggle languages mid-exam.</p>
        <div class="form-group">
          <label>Question Prompt (Secondary Language)</label>
          <textarea class="input-ctrl w-full" id="aq-prompt-alt" rows="2" placeholder="हिन्दी में प्रश्न लिखें (वैकल्पिक)..."></textarea>
        </div>
        ${altOptsHtml}
      </div>

      <div class="form-grid-2">
        <div class="form-group"><label>Topic</label><input class="input-ctrl w-full" id="aq-topic" placeholder="e.g. Dynamic Programming" /></div>
        <div class="form-group">
          <label>Difficulty</label>
          <select class="input-ctrl w-full" id="aq-diff"><option>Easy</option><option selected>Medium</option><option>Hard</option></select>
        </div>
      </div>
      <div class="form-group">
        <label>Detailed Solution / Explanation</label>
        <textarea class="input-ctrl w-full" id="aq-sol" rows="2"></textarea>
      </div>
      <button class="btn btn-primary w-full" type="submit">Add Question to Section</button>
    </form>
  `);
}

async function submitAddQuestion(e, secId, qType) {
  e.preventDefault();
  try {
    const options = [];
    const optionsAlt = [];
    if (qType === "single_choice" || qType === "multi_choice") {
      ["A", "B", "C", "D"].forEach((id) => {
        const val = document.getElementById(`aq-opt-${id.toLowerCase()}`)?.value?.trim();
        if (val) options.push({ id, text: val });
        const altVal = document.getElementById(`aq-opt-${id.toLowerCase()}-alt`)?.value?.trim();
        if (altVal) optionsAlt.push({ id, text: altVal });
      });
    }
    const promptAlt = document.getElementById("aq-prompt-alt")?.value?.trim() || "";
    const payload = {
      question_type: qType,
      prompt: document.getElementById("aq-prompt").value,
      image_url: document.getElementById("aq-image-url")?.value?.trim() || "",
      options,
      secondary_language: (promptAlt || optionsAlt.length) ? (document.getElementById("aq-sec-lang")?.value?.trim() || "Hindi") : "",
      prompt_alt: promptAlt,
      options_alt: optionsAlt,
      correct_answer: document.getElementById("aq-ans").value,
      tolerance: Number(document.getElementById("aq-tol")?.value || 0),
      topic: document.getElementById("aq-topic").value,
      difficulty: document.getElementById("aq-diff").value,
      solution: document.getElementById("aq-sol").value,
    };
    await apiRequest("POST", `/api/admin/sections/${secId}/questions`, payload);
    closeGenericModal();
    showToast("Question added!", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteQuestion(qId) {
  const ok = await showConfirmDialog({
    title: "Remove Question?",
    message: "This question will be removed and all submitted results for this exam will be recalculated automatically.",
    confirmText: "Remove Question",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("DELETE", `/api/admin/questions/${qId}`);
    showToast("Question removed & scores recalculated.", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openEditQuestionModal(qId, examId) {
  const ex = AdminState.examsCache.find((e) => e.id === examId);
  let q = null;
  for (const s of ex?.sections || []) {
    const found = (s.questions || []).find((x) => x.id === qId);
    if (found) {
      q = found;
      break;
    }
  }
  if (!q) return;

  const qType = q.question_type;
  const optMap = new Map((q.options || []).map((o) => [String(o.id).toUpperCase(), o.text]));
  const altOptMap = new Map((q.options_alt || []).map((o) => [String(o.id).toUpperCase(), o.text]));
  let fieldsHtml = "";
  let altOptsHtml = "";

  if (qType === "single_choice" || qType === "multi_choice") {
    const corrStr = Array.isArray(q.correct_answer) ? q.correct_answer.join("|") : String(q.correct_answer || "");
    fieldsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Option A</label><input class="input-ctrl w-full" id="eq-opt-a" value="${escapeHtml(optMap.get("A") || "")}" required /></div>
        <div class="form-group"><label>Option B</label><input class="input-ctrl w-full" id="eq-opt-b" value="${escapeHtml(optMap.get("B") || "")}" required /></div>
        <div class="form-group"><label>Option C</label><input class="input-ctrl w-full" id="eq-opt-c" value="${escapeHtml(optMap.get("C") || "")}" /></div>
        <div class="form-group"><label>Option D</label><input class="input-ctrl w-full" id="eq-opt-d" value="${escapeHtml(optMap.get("D") || "")}" /></div>
      </div>
      <div class="form-group">
        <label>${qType === "single_choice" ? "Correct Option (A, B, C, or D)" : "Correct Options (pipe-separated, e.g. A|C)"}</label>
        <input class="input-ctrl w-full mono" id="eq-ans" value="${escapeHtml(corrStr)}" required />
      </div>
    `;
    altOptsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Option A (Alt Language)</label><input class="input-ctrl w-full" id="eq-opt-a-alt" value="${escapeHtml(altOptMap.get("A") || "")}" /></div>
        <div class="form-group"><label>Option B (Alt Language)</label><input class="input-ctrl w-full" id="eq-opt-b-alt" value="${escapeHtml(altOptMap.get("B") || "")}" /></div>
        <div class="form-group"><label>Option C (Alt Language)</label><input class="input-ctrl w-full" id="eq-opt-c-alt" value="${escapeHtml(altOptMap.get("C") || "")}" /></div>
        <div class="form-group"><label>Option D (Alt Language)</label><input class="input-ctrl w-full" id="eq-opt-d-alt" value="${escapeHtml(altOptMap.get("D") || "")}" /></div>
      </div>
    `;
  } else if (qType === "numerical") {
    const val = typeof q.correct_answer === "object" ? q.correct_answer.value : q.correct_answer;
    const tol = typeof q.correct_answer === "object" ? (q.correct_answer.tolerance ?? 0) : 0;
    fieldsHtml = `
      <div class="form-grid-2">
        <div class="form-group"><label>Exact Numerical Value</label><input type="number" step="any" class="input-ctrl w-full mono" id="eq-ans" value="${escapeHtml(val)}" required /></div>
        <div class="form-group"><label>Allowed Tolerance (±)</label><input type="number" step="any" min="0" class="input-ctrl w-full mono" id="eq-tol" value="${escapeHtml(tol)}" /></div>
      </div>
    `;
  } else if (qType === "one_word") {
    const corrStr = Array.isArray(q.correct_answer) ? q.correct_answer.join("|") : String(q.correct_answer || "");
    fieldsHtml = `
      <div class="form-group">
        <label>Accepted One-Word Answer(s) (separate synonyms with | )</label>
        <input class="input-ctrl w-full" id="eq-ans" value="${escapeHtml(corrStr)}" required />
      </div>
    `;
  } else if (qType === "true_false") {
    const val = String(q.correct_answer || "True");
    fieldsHtml = `
      <div class="form-group">
        <label>Correct Answer</label>
        <select class="input-ctrl w-full" id="eq-ans">
          <option value="True" ${val === "True" ? "selected" : ""}>True</option>
          <option value="False" ${val === "False" ? "selected" : ""}>False</option>
        </select>
      </div>
    `;
  }

  openGenericModal(`
    <h3 style="margin-top:0">Edit ${qTypeLabel(qType)} Question</h3>
    <p class="muted" style="margin-top:0; font-size:0.84rem">Updating answers or marks automatically recalculates submitted results for this exam.</p>
    <form onsubmit="submitEditQuestion(event, ${qId}, '${qType}')">
      <div class="form-group">
        <label>Question Prompt (English / Primary)</label>
        <textarea class="input-ctrl w-full" id="eq-prompt" rows="3" required>${escapeHtml(q.prompt)}</textarea>
      </div>
      ${renderQuestionDiagramFieldHtml("eq", q.image_url || "")}
      ${fieldsHtml}

      <div class="glass-card mb-12" style="padding:14px;">
        <div class="form-grid-2" style="align-items:center; margin-bottom:8px;">
          <strong style="font-size:0.88rem">Optional Second Language (e.g. Hindi)</strong>
          <input class="input-ctrl w-full" id="eq-sec-lang" value="${escapeHtml(q.secondary_language || "Hindi")}" placeholder="Language name (e.g. Hindi)" />
        </div>
        <div class="form-group">
          <label>Question Prompt (Secondary Language)</label>
          <textarea class="input-ctrl w-full" id="eq-prompt-alt" rows="2">${escapeHtml(q.prompt_alt || "")}</textarea>
        </div>
        ${altOptsHtml}
      </div>

      <div class="form-grid-2">
        <div class="form-group"><label>Marks Override (blank = section default)</label><input type="number" step="0.25" min="0.25" class="input-ctrl w-full mono" id="eq-marks" value="${q.marks !== null && q.marks !== undefined ? q.marks : ""}" /></div>
        <div class="form-group"><label>Negative Override (blank = section default)</label><input type="number" step="0.25" min="0" class="input-ctrl w-full mono" id="eq-neg" value="${q.negative_marks !== null && q.negative_marks !== undefined ? q.negative_marks : ""}" /></div>
      </div>
      <div class="form-grid-2">
        <div class="form-group"><label>Topic</label><input class="input-ctrl w-full" id="eq-topic" value="${escapeHtml(q.topic || "")}" /></div>
        <div class="form-group">
          <label>Difficulty</label>
          <select class="input-ctrl w-full" id="eq-diff">
            ${["Easy", "Medium", "Hard"].map((d) => `<option ${q.difficulty === d ? "selected" : ""}>${d}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="form-group">
        <label>Detailed Solution / Explanation</label>
        <textarea class="input-ctrl w-full" id="eq-sol" rows="2">${escapeHtml(q.solution || "")}</textarea>
      </div>
      <button class="btn btn-primary w-full" type="submit">Save Question Changes</button>
    </form>
  `);
}

async function submitEditQuestion(e, qId, qType) {
  e.preventDefault();
  try {
    const options = [];
    const optionsAlt = [];
    if (qType === "single_choice" || qType === "multi_choice") {
      ["A", "B", "C", "D"].forEach((id) => {
        const val = document.getElementById(`eq-opt-${id.toLowerCase()}`)?.value?.trim();
        if (val) options.push({ id, text: val });
        const altVal = document.getElementById(`eq-opt-${id.toLowerCase()}-alt`)?.value?.trim();
        if (altVal) optionsAlt.push({ id, text: altVal });
      });
    }
    const promptAlt = document.getElementById("eq-prompt-alt")?.value?.trim() || "";
    const marksRaw = document.getElementById("eq-marks").value.trim();
    const negRaw = document.getElementById("eq-neg").value.trim();
    await apiRequest("PUT", `/api/admin/questions/${qId}`, {
      prompt: document.getElementById("eq-prompt").value,
      image_url: document.getElementById("eq-image-url")?.value?.trim() || "",
      options,
      secondary_language: (promptAlt || optionsAlt.length) ? (document.getElementById("eq-sec-lang")?.value?.trim() || "Hindi") : "",
      prompt_alt: promptAlt,
      options_alt: optionsAlt,
      correct_answer: document.getElementById("eq-ans").value,
      tolerance: Number(document.getElementById("eq-tol")?.value || 0),
      marks: marksRaw === "" ? null : Number(marksRaw),
      negative_marks: negRaw === "" ? null : Number(negRaw),
      topic: document.getElementById("eq-topic").value,
      difficulty: document.getElementById("eq-diff").value,
      solution: document.getElementById("eq-sol").value,
    });
    closeGenericModal();
    showToast("Question updated & exam results recalculated.", "success");
    await renderAdminExams();
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* BULK IMPORT & FORMAT GUIDE */
const SAMPLE_TEMPLATES = {
  json: `{
  "exam": {
    "title": "Modern Physics & Logic Bilingual Assessment",
    "description": "Multi-section bilingual (English + Hindi) test imported via standardized JSON format.",
    "subject": "Physics",
    "target_category": "General",
    "scope": "Unit",
    "level": "Advance",
    "timing_mode": "per_section",
    "status": "draft"
  },
  "sections": [
    {
      "title": "Section A: Quantum Optics",
      "question_type": "single_choice",
      "time_limit_seconds": 300,
      "marks_per_question": 4,
      "negative_marks": 1,
      "questions": [
        {
          "prompt": "What particle mediates the electromagnetic interaction? Consider $\\\\alpha = \\\\frac{e^2}{4\\\\pi\\\\varepsilon_0 \\\\hbar c}$.",
          "secondary_language": "Hindi",
          "prompt_alt": "विद्युतचुंबकीय अन्योन्यक्रिया (electromagnetic interaction) का माध्यम कौन-सा कण है?",
          "image_url": "",
          "options": ["Gluon", "Photon", "Boson W", "Graviton"],
          "options_alt": ["ग्लूऑन (Gluon)", "फोटॉन (Photon)", "W बोसॉन (Graviton)", "ग्रेविटॉन (Graviton)"],
          "correct_answer": "B",
          "difficulty": "Easy",
          "topic": "QED",
          "solution": "The photon is the gauge boson of electromagnetism.",
          "solution_alt": "फोटॉन विद्युतचुंबकीय बल का वाहक गेज बोसॉन है।"
        }
      ],
      "questions_to_serve": 0
    },
    {
      "title": "Section B: Calculations",
      "question_type": "numerical",
      "time_limit_seconds": 240,
      "marks_per_question": 5,
      "negative_marks": 0.5,
      "questions": [
        {
          "prompt": "Calculate de Broglie wavelength ratio if momentum doubles (enter factor as decimal).",
          "secondary_language": "Hindi",
          "prompt_alt": "यदि संवेग दोगुना हो जाए तो डी-ब्रोग्ली तरंगदैर्ध्य का अनुपात (दशमलव में) क्या होगा?",
          "correct_answer": {"value": 0.5, "tolerance": 0.01},
          "difficulty": "Medium",
          "topic": "Matter Waves",
          "solution": "lambda = h/p, so doubling p halves lambda (0.5)."
        }
      ]
    }
  ]
}`
};

async function renderAdminImport() {
  const examsRes = await apiRequest("GET", "/api/admin/exams");
  AdminState.examsCache = examsRes.exams || [];

  const secOptions = AdminState.examsCache
    .flatMap((ex) =>
      (ex.sections || []).map(
        (s) =>
          `<option value="${s.id}">${escapeHtml(ex.title)} &rarr; ${escapeHtml(s.title)} (${qTypeLabel(s.question_type)})</option>`
      )
    )
    .join("");

  document.getElementById("admin-content").innerHTML = `
    <div class="form-grid-2">
      <div class="glass-card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
          <h3 style="margin:0">Bulk Import Studio (JSON)</h3>
          <span class="badge badge-cyan">JSON Standard Only</span>
        </div>
        <div class="form-grid-2">
          <div class="form-group">
            <label>Format</label>
            <input type="text" class="input-ctrl w-full mono" value="JSON (.json)" readonly />
            <input type="hidden" id="imp-format" value="json" />
          </div>
          <div class="form-group">
            <label>Import Target</label>
            <select class="input-ctrl w-full" id="imp-target-sec">
              <option value="">Create Brand New Exam (from JSON)</option>
              ${secOptions}
            </select>
          </div>
        </div>

        <div class="form-group">
          <label>Upload <code>.json</code> File OR Paste JSON Payload Below</label>
          <div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:10px;">
            <input type="file" id="imp-file" accept=".json,application/json" class="input-ctrl" onchange="handleImportFileUpload(event)" />
            <button class="btn btn-outline btn-sm" type="button" onclick="loadImportSample()">Load JSON Template</button>
          </div>
          <textarea class="input-ctrl w-full mono" id="imp-content" rows="16" placeholder="Paste structured JSON exam or question array here..."></textarea>
        </div>

        <div style="display:flex; gap:10px; flex-wrap:wrap;">
          <button class="btn btn-outline" onclick="previewBulkImport()">1. Validate &amp; Preview</button>
          <button class="btn btn-primary" onclick="commitBulkImport()">2. Commit Import to Database</button>
        </div>
        <div id="imp-preview-box" class="mt-16"></div>
      </div>

      <div class="glass-card">
        <h3 style="margin:0 0 10px">Standardized JSON Schema &amp; Rich Objects</h3>
        <p class="muted" style="font-size:0.86rem">
          JSON is the sole bulk import format because it safely supports nested exam/section structures, embedded base64 diagram images, multi-line code blocks, LaTeX math formulas, and bilingual translations without delimiter corruption.
        </p>
        <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:16px;">
          <a class="btn btn-ghost btn-sm" href="/samples/sample_exam.json" download>Download sample_exam.json</a>
        </div>

        <div class="demo-hint mb-12" style="margin-top:0">
          <strong>Supported Question Types (<code>question_type</code>):</strong><br/>
          <code>single_choice</code> (answer: <code>"B"</code>)<br/>
          <code>multi_choice</code> (answer: <code>["A","C"]</code>)<br/>
          <code>numerical</code> (answer: <code>{"value": 2.5, "tolerance": 0.05}</code>)<br/>
          <code>one_word</code> (answer: <code>["recursion"]</code>)<br/>
          <code>true_false</code> (answer: <code>"True"</code> or <code>"False"</code>)
        </div>

        <h4 style="margin:12px 0 6px">Rich Question &amp; Section Fields</h4>
        <pre class="code-block">{
  "title": "Section A",
  "question_type": "single_choice",
  "questions_to_serve": 10,
  "questions": [
    {
      "prompt": "Evaluate $\\\\\\\\frac{4}{2}$:\\\\n\`\`\`python\\\\nprint(2)\\\\n\`\`\`",
      "image_url": "https://... or data:image/png;base64,...",
      "options": ["1", "2", "3", "4"],
      "correct_answer": "B",
      "secondary_language": "Hindi",
      "prompt_alt": "वैकल्पिक हिन्दी प्रश्न...",
      "options_alt": ["1", "2", "3", "4"]
    }
  ]
}</pre>
        <div class="demo-hint" style="margin-top:10px; font-size:0.8rem;">
          <strong>Rich Formatting Tips:</strong><br/>
          &bull; <strong>Math:</strong> Wrap inline math in <code>$x^2 + \\frac{1}{2}$</code> or block math in <code>$$...$$</code>.<br/>
          &bull; <strong>Code Blocks:</strong> Use fenced blocks <code>\`\`\`python ... \`\`\`</code> or inline <code>\`code\`</code>.<br/>
          &bull; <strong>Diagrams:</strong> Provide <code>"image_url"</code> with <code>https://</code>, <code>/path</code>, or base64 PNG/JPEG/GIF/WebP (up to 600 KB).
        </div>
      </div>
    </div>
  `;
  loadImportSample();
}

function loadImportSample() {
  const ta = document.getElementById("imp-content");
  if (ta) ta.value = SAMPLE_TEMPLATES.json || "";
}

function handleImportFileUpload(ev) {
  const file = ev.target.files?.[0];
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".json")) {
    showToast("Please select a .json file for Bulk Import.", "error");
    ev.target.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = (e) => {
    document.getElementById("imp-content").value = e.target.result;
    showToast(`Loaded ${file.name}`, "info");
  };
  reader.readAsText(file);
}

async function previewBulkImport() {
  const fmt = document.getElementById("imp-format")?.value || "json";
  const content = document.getElementById("imp-content").value;
  const targetSec = document.getElementById("imp-target-sec").value || null;
  const box = document.getElementById("imp-preview-box");
  try {
    const res = await apiRequest("POST", "/api/admin/import/preview", {
      format: fmt,
      content,
      target_section_id: targetSec,
    });
    const p = res.preview;
    if (p.mode === "questions_only") {
      box.innerHTML = `<div class="demo-hint" style="border-color:rgba(16,185,129,0.5)">
        <strong>Valid!</strong> Ready to append <strong>${p.questions.length}</strong> ${qTypeLabel(p.question_type)} questions into target section.
      </div>`;
    } else {
      const totalQ = p.sections.reduce((acc, s) => acc + s.questions.length, 0);
      box.innerHTML = `<div class="demo-hint" style="border-color:rgba(16,185,129,0.5)">
        <strong>Valid Full Exam!</strong> Title: <strong>${escapeHtml(p.exam.title)}</strong> (${escapeHtml(p.exam.subject)} • ${escapeHtml(p.exam.scope)} • ${escapeHtml(p.exam.level)})<br/>
        Sections: <strong>${p.sections.length}</strong> • Total Questions: <strong>${totalQ}</strong>
      </div>`;
    }
  } catch (err) {
    box.innerHTML = `<div class="demo-hint" style="border-color:rgba(244,63,94,0.6); color:#fecdd3"><strong>Validation Error:</strong> ${escapeHtml(err.message)}</div>`;
  }
}

async function commitBulkImport() {
  const fmt = document.getElementById("imp-format")?.value || "json";
  const content = document.getElementById("imp-content").value;
  const targetSec = document.getElementById("imp-target-sec").value || null;
  try {
    const res = await apiRequest("POST", "/api/admin/import/commit", {
      format: fmt,
      content,
      target_section_id: targetSec,
    });
    showToast(`Import succeeded! ${res.inserted_questions} questions saved.`, "success");
    AdminState.editingExamId = res.exam.id;
    loadAdminDashboard("exams");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* STUDENTS & CATEGORIES REGISTRY */
async function renderAdminStudents() {
  const [data, subData] = await Promise.all([
    apiRequest("GET", "/api/admin/students"),
    apiRequest("GET", "/api/admin/subjects"),
  ]);
  AdminState.studentsCache = data.users || [];
  AdminState.subjectsCache = subData.subjects || [];

  document.getElementById("admin-content").innerHTML = `
    <div class="glass-card mb-20">
      <div class="section-head" style="margin-bottom:12px">
        <div>
          <h3 style="margin:0">Subject &amp; Allowed Category List (${AdminState.subjectsCache.length})</h3>
          <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Add or delete subjects below. Categorize exams and students using these subjects so only allowed students receive category exams in Live mode.</p>
        </div>
        <form onsubmit="addManagedSubject(event)" style="display:flex; gap:8px; flex-wrap:wrap;">
          <input class="input-ctrl" id="new-sub-name" required placeholder="e.g. Data Science" />
          <button class="btn btn-primary btn-sm" type="submit">+ Add Subject</button>
        </form>
      </div>
      <div style="display:flex; flex-wrap:wrap; gap:8px;" id="adm-subject-pills">
        ${
          AdminState.subjectsCache.length
            ? AdminState.subjectsCache
                .map(
                  (s) => `
                <div class="sec-chip" style="display:inline-flex; align-items:center; gap:8px; padding:6px 12px;">
                  <strong>${escapeHtml(s.name)}</strong>
                  <span class="muted" style="font-size:0.74rem">${s.exam_count} exams • ${s.student_count} students</span>
                  <button type="button" class="btn btn-ghost btn-sm" style="padding:2px 6px; color:var(--rose)" onclick="deleteManagedSubject(${s.id})" title="Delete Subject">&times;</button>
                </div>`
                )
                .join("")
            : `<span class="muted">No subjects added yet.</span>`
        }
      </div>
    </div>

    <div class="glass-card mb-20">
      <div class="section-head" style="margin-bottom:14px">
        <div>
          <h3 style="margin:0">Student &amp; Candidate Registry</h3>
          <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Pre-insert institutional students (who activate with Student ID + Password without Gmail) and categorize by Class, Section, and In-Campus / Outside.</p>
        </div>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <button class="btn btn-outline btn-sm" onclick="openBulkStudentModal()">Bulk CSV Insert</button>
          <button class="btn btn-primary btn-sm" onclick="openAddStudentModal()">+ Insert Student</button>
        </div>
      </div>

      <div class="filter-bar mb-12">
        <input class="input-ctrl" id="adm-stu-search" placeholder="Search name, Student ID, Gmail..." oninput="filterAdminStudents()" />
        <select class="input-ctrl" id="adm-stu-role" onchange="filterAdminStudents()">
          <option value="">All Roles</option>
          <option value="student">Institutional Students</option>
          <option value="gmail_user">Gmail Users</option>
        </select>
        <select class="input-ctrl" id="adm-stu-campus" onchange="filterAdminStudents()">
          <option value="">In-Campus &amp; Outside</option>
          <option value="In-Campus">In-Campus</option>
          <option value="Outside">Outside</option>
        </select>
        <select class="input-ctrl" id="adm-stu-class" onchange="filterAdminStudents()">
          <option value="">All Classes</option>
          ${(data.classes || []).map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")}
        </select>
      </div>

      <div class="table-wrap" id="adm-stu-table-wrap"></div>
    </div>
  `;
  filterAdminStudents();
}

function filterAdminStudents() {
  const search = (document.getElementById("adm-stu-search")?.value || "").toLowerCase();
  const role = document.getElementById("adm-stu-role")?.value || "";
  const campus = document.getElementById("adm-stu-campus")?.value || "";
  const cls = document.getElementById("adm-stu-class")?.value || "";

  const filtered = AdminState.studentsCache.filter((u) => {
    if (role && u.role !== role) return false;
    if (campus && u.campus_type !== campus) return false;
    if (cls && u.class_name !== cls) return false;
    if (search) {
      const hay = `${u.username} ${u.student_id || ""} ${u.email || ""} ${u.category_tag || ""}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  document.getElementById("adm-stu-table-wrap").innerHTML = `
    <table class="data-table">
      <thead>
        <tr><th>Name</th><th>Identifier</th><th>Reg. Key</th><th>Role</th><th>Category (Class / Sec / Campus)</th><th>Status</th><th>Attempts</th><th>Actions</th></tr>
      </thead>
      <tbody>
        ${filtered
          .map(
            (u) => `
          <tr>
            <td><strong>${escapeHtml(u.username)}</strong></td>
            <td class="mono">${escapeHtml(u.student_id || u.email || "--")}</td>
            <td class="mono">${
              u.role === "student" && u.registration_key
                ? `<span class="sec-chip">${escapeHtml(u.registration_key)}</span> <button class="btn btn-ghost btn-sm" type="button" onclick="copyStudentRegKey(${u.id})">Copy</button>`
                : "--"
            }</td>
            <td><span class="badge ${u.role === "student" ? "badge-cyan" : "badge-indigo"}">${u.role === "student" ? "Student ID" : "Gmail User"}</span></td>
            <td>
              <span class="badge badge-slate">${escapeHtml(u.campus_type)}</span>
              ${u.class_name ? `<span class="badge badge-slate">${escapeHtml(u.class_name)}</span>` : ""}
              ${u.section_name ? `<span class="badge badge-slate">Sec ${escapeHtml(u.section_name)}</span>` : ""}
              ${u.category_tag ? `<span class="badge badge-amber">${escapeHtml(u.category_tag)}</span>` : ""}
            </td>
            <td>
              ${
                u.is_blocked
                  ? `<span class="badge badge-rose">Blocked</span>${u.block_reason ? `<div class="muted" style="font-size:0.74rem;margin-top:3px">${escapeHtml(u.block_reason)}</div>` : ""}`
                  : u.is_activated
                  ? `<span class="badge badge-emerald">Activated</span>`
                  : `<span class="badge badge-amber">Pending Signup</span>`
              }
            </td>
            <td class="mono">${u.attempt_count || 0}</td>
            <td>
              <div style="display:flex; gap:6px; flex-wrap:wrap;">
                <button class="btn btn-outline btn-sm" onclick="openEditUserCatModal(${u.id})">Categorize</button>
                ${
                  u.is_blocked
                    ? `<button class="btn btn-success btn-sm" onclick="unblockUser(${u.id})">Unblock</button>`
                    : `<button class="btn btn-ghost btn-sm" onclick="openBlockUserModal(${u.id})">Block</button>`
                }
                <button class="btn btn-danger btn-sm" onclick="deleteStudentUser(${u.id})">Remove</button>
              </div>
            </td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    </table>
  `;
}

function copyStudentRegKey(uid) {
  const u = (AdminState.studentsCache || []).find((x) => x.id === uid);
  const key = u?.registration_key || "";
  if (!key) return;
  navigator.clipboard?.writeText(key).catch(() => {});
  showToast(`Copied key: ${key}`, "info");
}

async function addManagedSubject(e) {
  e.preventDefault();
  const inp = document.getElementById("new-sub-name");
  const name = inp?.value?.trim();
  if (!name) return;
  try {
    const res = await apiRequest("POST", "/api/admin/subjects", { name });
    AdminState.subjectsCache = res.subjects || [];
    showToast(`Added subject '${name}'.`, "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteManagedSubject(subId) {
  const sub = (AdminState.subjectsCache || []).find((s) => s.id === subId);
  const name = sub?.name || "this subject";
  const ok = await showConfirmDialog({
    title: `Delete Subject '${name}'?`,
    message: "Removes this subject from the managed dropdown list. Existing historical attempts remain intact.",
    confirmText: "Delete Subject",
    danger: true,
  });
  if (!ok) return;
  try {
    const res = await apiRequest("DELETE", `/api/admin/subjects/${subId}`);
    AdminState.subjectsCache = res.subjects || [];
    showToast(`Subject '${name}' removed.`, "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openAddStudentModal() {
  openGenericModal(`
    <h3 style="margin-top:0">Insert Student into Institutional Registry</h3>
    <p class="muted" style="font-size:0.84rem">Enter the Student ID, batch/allowed subjects, and a Registration Key (or leave blank to auto-generate). The student enters their own Full Name when registering.</p>
    <form onsubmit="submitAddStudent(event)">
      <div class="form-grid-2">
        <div class="form-group"><label>Student ID</label><input class="input-ctrl w-full mono" id="ins-sid" required placeholder="e.g. STU-2026-205" /></div>
        <div class="form-group"><label>Registration Key (Auto-generated if blank)</label><input class="input-ctrl w-full mono" id="ins-key" placeholder="e.g. KEY-7A9C21" /></div>
      </div>
      <div class="form-grid-3">
        <div class="form-group"><label>Batch / Class</label><input class="input-ctrl w-full" id="ins-cls" placeholder="e.g. B.Tech CS 2026" /></div>
        <div class="form-group"><label>Section</label><input class="input-ctrl w-full" id="ins-sec" placeholder="e.g. A" /></div>
        <div class="form-group">
          <label>Campus Type</label>
          <select class="input-ctrl w-full" id="ins-campus"><option value="In-Campus">In-Campus</option><option value="Outside">Outside</option></select>
        </div>
      </div>
      <div class="form-group">
        <label>Allowed Subject Categories (Controls Category Live Tests — leave unchecked for General only)</label>
        ${buildCategoryCheckboxesHtml("ins", "")}
        <input class="input-ctrl w-full mt-12" id="ins-tag" placeholder="Or type extra custom category tag (optional)" style="margin-top:8px" />
      </div>
      <button class="btn btn-primary w-full" type="submit">Insert Student &amp; Generate Key</button>
    </form>
  `);
}

async function submitAddStudent(e) {
  e.preventDefault();
  try {
    const checked = Array.from(document.querySelectorAll(".ins-cat-chk:checked")).map((c) => c.value);
    const customTag = document.getElementById("ins-tag").value.trim();
    if (customTag && !checked.some((x) => x.toLowerCase() === customTag.toLowerCase())) {
      checked.push(customTag);
    }
    const res = await apiRequest("POST", "/api/admin/students", {
      student_id: document.getElementById("ins-sid").value,
      registration_key: document.getElementById("ins-key").value,
      class_name: document.getElementById("ins-cls").value,
      section_name: document.getElementById("ins-sec").value,
      campus_type: document.getElementById("ins-campus").value,
      category_tag: checked.join(", "),
    });
    closeGenericModal();
    showToast(`Student inserted! Registration Key: ${res.user.registration_key}`, "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openBulkStudentModal() {
  openGenericModal(`
    <h3 style="margin-top:0">Bulk Insert Students (CSV)</h3>
    <p class="muted" style="font-size:0.84rem">Paste CSV rows with headers: <code>student_id,class_name,section_name,campus_type,category_tag,registration_key</code> (leave <code>registration_key</code> blank to auto-generate). Students enter their own name on signup.</p>
    <form onsubmit="submitBulkStudents(event)">
      <div class="form-group">
        <textarea class="input-ctrl w-full mono" id="bulk-stu-csv" rows="7">student_id,class_name,section_name,campus_type,category_tag,registration_key
STU-2026-301,B.Tech CS,A,In-Campus,Honors,
STU-2026-302,Grade 12,Sci-1,Outside,Distance-Ed,KEY-CUSTOM1</textarea>
      </div>
      <button class="btn btn-primary w-full" type="submit">Insert Students</button>
    </form>
  `);
}

async function submitBulkStudents(e) {
  e.preventDefault();
  try {
    const res = await apiRequest("POST", "/api/admin/students/bulk", {
      content: document.getElementById("bulk-stu-csv").value,
    });
    closeGenericModal();
    showToast(`Inserted ${res.inserted} students (skipped ${res.skipped.length} duplicates).`, "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openEditUserCatModal(uid) {
  const u = AdminState.studentsCache.find((x) => x.id === uid);
  if (!u) return;
  const knownLower = new Set((AdminState.subjectsCache || []).map((s) => s.name.trim().toLowerCase()));
  const extraCustom = String(u.category_tag || "")
    .split(",")
    .map((x) => x.trim())
    .filter((x) => x && !knownLower.has(x.toLowerCase()))
    .join(", ");

  openGenericModal(`
    <h3 style="margin-top:0">Categorize User: ${escapeHtml(u.username)}</h3>
    <form onsubmit="submitEditUserCat(event, ${uid})">
      <div class="form-group"><label>Name</label><input class="input-ctrl w-full" id="eu-name" value="${escapeHtml(u.username)}" required /></div>
      <div class="form-grid-3">
        <div class="form-group"><label>Class</label><input class="input-ctrl w-full" id="eu-cls" value="${escapeHtml(u.class_name)}" /></div>
        <div class="form-group"><label>Section</label><input class="input-ctrl w-full" id="eu-sec" value="${escapeHtml(u.section_name)}" /></div>
        <div class="form-group">
          <label>Campus Type</label>
          <select class="input-ctrl w-full" id="eu-campus">
            <option value="In-Campus" ${u.campus_type === "In-Campus" ? "selected" : ""}>In-Campus</option>
            <option value="Outside" ${u.campus_type === "Outside" ? "selected" : ""}>Outside</option>
          </select>
        </div>
      </div>
      <div class="form-group">
        <label>Allowed Subject Categories (Controls Category Live Mode Access)</label>
        ${buildCategoryCheckboxesHtml("eu", u.category_tag || "")}
        <input class="input-ctrl w-full" id="eu-tag" value="${escapeHtml(extraCustom)}" placeholder="Extra custom tags (comma-separated, optional)" style="margin-top:8px" />
      </div>
      ${
        u.role === "student" && u.is_activated
          ? `<label style="display:block; margin-bottom:14px; font-size:0.85rem;"><input type="checkbox" id="eu-reset" /> Reset Student Password &amp; Require Re-Signup</label>`
          : ""
      }
      <button class="btn btn-primary w-full" type="submit">Save Category</button>
    </form>
  `);
}

async function submitEditUserCat(e, uid) {
  e.preventDefault();
  try {
    const selectedCats = Array.from(document.querySelectorAll(".eu-cat-chk:checked")).map((c) => c.value);
    const extraRaw = document.getElementById("eu-tag").value.trim();
    if (extraRaw) {
      extraRaw.split(",").map((x) => x.trim()).filter(Boolean).forEach((x) => {
        if (!selectedCats.some((s) => s.toLowerCase() === x.toLowerCase())) {
          selectedCats.push(x);
        }
      });
    }
    await apiRequest("PUT", `/api/admin/students/${uid}`, {
      username: document.getElementById("eu-name").value,
      class_name: document.getElementById("eu-cls").value,
      section_name: document.getElementById("eu-sec").value,
      campus_type: document.getElementById("eu-campus").value,
      category_tag: selectedCats.join(", "),
      reset_activation: Boolean(document.getElementById("eu-reset")?.checked),
    });
    closeGenericModal();
    showToast("User category updated!", "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openBlockUserModal(uid) {
  const u = AdminState.studentsCache.find((x) => x.id === uid);
  if (!u) return;
  openGenericModal(`
    <h3 style="margin-top:0">Block Candidate: ${escapeHtml(u.username)}</h3>
    <p class="muted" style="font-size:0.86rem">Blocking immediately terminates active sessions and prevents login or exam access until unblocked.</p>
    <form onsubmit="submitBlockUser(event, ${uid})">
      <div class="form-group">
        <label>Reason for Blocking (shown if user attempts to sign in)</label>
        <input class="input-ctrl w-full" id="blk-reason" required value="Exam rule violation" placeholder="e.g. Violated proctoring / exam rules" />
      </div>
      <div style="display:flex; gap:10px; justify-content:flex-end;">
        <button class="btn btn-ghost" type="button" onclick="closeGenericModal()">Cancel</button>
        <button class="btn btn-danger" type="submit">Block User</button>
      </div>
    </form>
  `);
}

async function submitBlockUser(e, uid) {
  e.preventDefault();
  try {
    await apiRequest("PUT", `/api/admin/students/${uid}`, {
      is_blocked: true,
      block_reason: document.getElementById("blk-reason").value,
    });
    closeGenericModal();
    showToast("User blocked.", "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function unblockUser(uid) {
  const ok = await showConfirmDialog({
    title: "Unblock Candidate?",
    message: "Restore login and examination access for this user?",
    confirmText: "Unblock",
  });
  if (!ok) return;
  try {
    await apiRequest("PUT", `/api/admin/students/${uid}`, {
      is_blocked: false,
      block_reason: "",
    });
    showToast("User unblocked.", "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteStudentUser(uid) {
  const ok = await showConfirmDialog({
    title: "Remove User Permanently?",
    message: "Remove this user and all their attempt history from the database?",
    confirmText: "Remove User",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("DELETE", `/api/admin/students/${uid}`);
    showToast("User removed.", "success");
    await renderAdminStudents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* LIVE TEST CANDIDATE MONITOR */
async function renderAdminLiveCandidates(silent = false) {
  try {
    const data = await apiRequest("GET", "/api/admin/live-candidates", null, { silent });
    const list = data.candidates || [];

    const lBtn = document.getElementById("admin-live-tab-btn");
    if (lBtn) {
      lBtn.innerHTML = list.length > 0
        ? `Live Test Monitor <span class="badge badge-emerald">${list.length} Active</span>`
        : "Live Test Monitor";
    }

    const frozenCnt = list.filter((c) => c.is_frozen).length;

    document.getElementById("admin-content").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Active Live Candidates</div>
          <div class="kpi-value" style="color:var(--emerald)">${list.length}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Running Smoothly</div>
          <div class="kpi-value" style="color:var(--cyan)">${list.length - frozenCnt}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Frozen / Review Needed</div>
          <div class="kpi-value" style="color:var(--rose)">${frozenCnt}</div>
        </div>
      </div>

      <div class="glass-card">
        <div class="section-head" style="margin-bottom:14px">
          <div>
            <h3 style="margin:0">Students Currently Taking Live Tests (${list.length})</h3>
            <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Auto-updates every 4 seconds with time remaining, sectional time, attempted, marked for review, and unattempted counts.</p>
          </div>
          <button class="btn btn-outline btn-sm" onclick="renderAdminLiveCandidates()">Refresh Now</button>
        </div>
        ${
          list.length
            ? `<div class="table-wrap"><table class="data-table">
                <thead>
                  <tr>
                    <th>Student</th>
                    <th>Live Test &amp; Section</th>
                    <th>Overall Time Rem.</th>
                    <th>Sectional Time</th>
                    <th>Attempted</th>
                    <th>Marked Review</th>
                    <th>Unattempted</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  ${list
                    .map(
                      (c) => `
                    <tr class="${c.is_frozen ? "highlight-row" : ""}">
                      <td>
                        <strong>${escapeHtml(c.username)}</strong>
                        <div class="mono muted" style="font-size:0.76rem">${escapeHtml(c.student_id || c.email || "--")}${c.category_tag ? ` • ${escapeHtml(c.category_tag)}` : ""}</div>
                      </td>
                      <td>
                        <strong>${escapeHtml(c.exam_title)}</strong>
                        <div class="muted" style="font-size:0.78rem">Sec ${c.current_section_index + 1}/${c.section_count}: ${escapeHtml(c.current_section_title)}</div>
                      </td>
                      <td class="mono">
                        ${c.overall_remaining_seconds === null ? "Untimed" : `<strong>${formatDuration(c.overall_remaining_seconds)}</strong>`}
                        <div class="muted" style="font-size:0.74rem">Elapsed: ${formatDuration(c.total_time_spent_seconds)}</div>
                      </td>
                      <td class="mono">
                        ${
                          c.current_section_remaining_seconds !== null
                            ? `<strong>Rem: ${formatDuration(c.current_section_remaining_seconds)}</strong>`
                            : `Spent: ${formatDuration(c.current_section_spent_seconds)}`
                        }
                      </td>
                      <td><span class="badge badge-emerald">${c.attempted_count} / ${c.total_questions}</span></td>
                      <td><span class="badge badge-amber">${c.marked_for_review_count}</span></td>
                      <td><span class="badge badge-slate">${c.unattempted_count}</span></td>
                      <td>
                        ${
                          c.is_frozen
                            ? `<span class="badge badge-rose">Frozen</span> <button class="btn btn-outline btn-sm" style="margin-top:4px" onclick="loadAdminDashboard('proctoring')">Review</button>`
                            : `<span class="badge badge-emerald">Active</span>${c.proctor_warnings ? `<div class="muted" style="font-size:0.74rem">${c.proctor_warnings} warn</div>` : ""} <button class="btn btn-danger btn-sm" style="margin-top:4px" onclick="adminFreezeLiveAttempt(${c.attempt_id})">Freeze</button>`
                        }
                      </td>
                    </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
            : `<div class="muted">No students are currently taking a live test.</div>`
        }
      </div>
    `;
  } catch (err) {
    if (!silent) showToast(err.message, "error");
  }
}

/* RESULT ANALYTICS */
async function renderAdminAnalytics() {
  const examsRes = await apiRequest("GET", "/api/admin/exams");
  const exams = examsRes.exams || [];
  const stuRes = await apiRequest("GET", "/api/admin/students");

  if (!exams.length) {
    document.getElementById("admin-content").innerHTML = `<div class="glass-card muted">Create an exam first to view analytics.</div>`;
    return;
  }

  document.getElementById("admin-content").innerHTML = `
    <div class="glass-card mb-20">
      <div class="section-head" style="margin-bottom:12px">
        <div>
          <h3 style="margin:0">Examination &amp; Cohort Result Analytics</h3>
          <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Row-by-row section &amp; question option distribution, plus click any student below for concise question-level breakdown.</p>
        </div>
        <button class="btn btn-outline btn-sm" onclick="exportAnalyticsCsv()">Export Filtered CSV</button>
      </div>
      <div class="filter-bar">
        <select class="input-ctrl" id="ana-exam-id" onchange="fetchAdminExamAnalytics()">
          ${exams.map((ex) => `<option value="${ex.id}">${escapeHtml(ex.title)} (${escapeHtml(ex.lifecycle || ex.status)})</option>`).join("")}
        </select>
        <select class="input-ctrl" id="ana-category" onchange="fetchAdminExamAnalytics()">
          <option value="">All Student Categories</option>
          ${(stuRes.categories || []).map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")}
        </select>
        <select class="input-ctrl" id="ana-class" onchange="fetchAdminExamAnalytics()">
          <option value="">All Classes</option>
          ${(stuRes.classes || []).map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("")}
        </select>
        <select class="input-ctrl" id="ana-section" onchange="fetchAdminExamAnalytics()">
          <option value="">All Sections</option>
          ${(stuRes.sections || []).map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("")}
        </select>
        <select class="input-ctrl" id="ana-campus" onchange="fetchAdminExamAnalytics()">
          <option value="">In-Campus &amp; Outside</option>
          <option value="In-Campus">In-Campus</option>
          <option value="Outside">Outside</option>
        </select>
        <select class="input-ctrl" id="ana-role" onchange="fetchAdminExamAnalytics()">
          <option value="">Students &amp; Gmail Users</option>
          <option value="student">Institutional Students</option>
          <option value="gmail_user">Gmail Users</option>
        </select>
      </div>
    </div>
    <div id="ana-results-body"></div>
  `;

  await fetchAdminExamAnalytics();
}

let LastAdminAnalytics = null;

async function fetchAdminExamAnalytics() {
  const examId = document.getElementById("ana-exam-id")?.value;
  if (!examId) return;
  const params = new URLSearchParams();
  ["ana-category:category_tag", "ana-class:class_name", "ana-section:section_name", "ana-campus:campus_type", "ana-role:role"].forEach((pair) => {
    const [elId, key] = pair.split(":");
    const v = document.getElementById(elId)?.value;
    if (v) params.set(key, v);
  });

  const data = await apiRequest("GET", `/api/admin/analytics/exams/${examId}?${params.toString()}`);
  LastAdminAnalytics = data;
  const sum = data.summary;
  const qRows = data.question_analysis || [];

  document.getElementById("ana-results-body").innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Total Sections / Questions</div><div class="kpi-value">${data.exam.section_count} <span style="font-size:1rem;color:var(--text-muted)">/ ${data.exam.total_questions} Qs</span></div></div>
      <div class="kpi-card"><div class="kpi-label">Filtered Attempts</div><div class="kpi-value">${sum.attempt_count}</div></div>
      <div class="kpi-card"><div class="kpi-label">Average Score</div><div class="kpi-value" style="color:var(--cyan)">${sum.avg_score} <span style="font-size:1rem;color:var(--text-muted)">/ ${data.exam.total_marks}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">High / Low</div><div class="kpi-value">${sum.highest_score} / ${sum.lowest_score}</div></div>
      <div class="kpi-card"><div class="kpi-label">Avg Time Taken</div><div class="kpi-value">${formatReadableTime(sum.avg_time_seconds)}</div></div>
    </div>

    ${
      qRows.length
        ? `<div class="glass-card mb-20">
            <h3 style="margin:0 0 6px">Section &amp; Question Option Response Matrix (${qRows.length} Questions across ${data.exam.section_count} Sections)</h3>
            <p class="muted" style="margin:0 0 12px; font-size:0.84rem">Row-by-row question analysis. Green-bordered bars mark the official correct answer; red-bordered bars mark other options, each filled proportionally from left by response percentage.</p>
            <div class="table-wrap"><table class="data-table">
              <thead>
                <tr>
                  <th>Q#</th>
                  <th>Section</th>
                  <th>Question Wording</th>
                  <th>Responses</th>
                  <th>C / W / U</th>
                  <th>Avg Time</th>
                </tr>
              </thead>
              <tbody>
                ${qRows
                  .map((qr) => {
                    const distHtml = qr.option_breakdown.length
                      ? qr.option_breakdown
                          .map((ob) => {
                            const pctClamped = Math.max(0, Math.min(100, Number(ob.pct) || 0));
                            const tint = ob.is_correct ? "rgba(16, 185, 129, 0.28)" : "rgba(244, 63, 94, 0.24)";
                            const rawText = ob.text && ob.text !== ob.option_id
                              ? `${ob.option_id}. ${truncateWords(ob.text, 25)}`
                              : truncateWords(ob.option_id, 25);
                            return `
                              <div class="resp-bar-item ${ob.is_correct ? "is-correct" : "is-wrong"}"
                                   style="background: linear-gradient(to right, ${tint} ${pctClamped}%, transparent ${pctClamped}%);">
                                <span class="resp-bar-text">${escapeHtml(rawText)}</span>
                                <span class="resp-bar-stat mono">${ob.count} (${pctClamped}%)</span>
                              </div>
                            `;
                          })
                          .join("")
                      : `<span class="muted" style="font-size:0.8rem">No responses yet</span>`;
                    return `
                      <tr>
                        <td class="mono"><strong>Q${qr.global_number}</strong></td>
                        <td>
                          <strong>${escapeHtml(qr.section_title)}</strong>
                          <div class="muted" style="font-size:0.74rem">${qTypeLabel(qr.section_type)}</div>
                        </td>
                        <td style="max-width:250px">${renderRichContent(qr.prompt)}</td>
                        <td style="min-width:310px">
                          <div class="resp-bar-stack">${distHtml}</div>
                          <div class="muted" style="font-size:0.74rem; margin-top:4px">Unattempted: ${qr.unattempted_count}</div>
                        </td>
                        <td class="mono" style="white-space:nowrap">${qr.correct_count}C / ${qr.incorrect_count}W / ${qr.unattempted_count}U</td>
                        <td class="mono" style="white-space:nowrap">${qr.avg_time_seconds}s</td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table></div>
          </div>`
        : ""
    }

    <div class="glass-card">
      <div class="section-head" style="margin-bottom:12px">
        <div>
          <h3 style="margin:0">Candidate Attempts &amp; Rankings</h3>
          <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Click any student row to inspect concise row-by-row selected answer, correct answer, and time taken.</p>
        </div>
      </div>
      ${
        data.attempts.length
          ? `<div class="table-wrap"><table class="data-table">
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Student Name</th>
                  <th>ID / Category</th>
                  <th>Marks</th>
                  <th>%</th>
                  <th>Attempted</th>
                  <th>Correct</th>
                  <th>Incorrect</th>
                  <th>Total Time</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${data.attempts
                  .map(
                    (a) => `
                  <tr class="clickable-row" style="cursor:pointer" onclick="openConciseStudentAttempt(${a.attempt_id})" title="Click for concise row-by-row responses">
                    <td class="mono"><strong>#${a.rank}</strong></td>
                    <td><strong>${escapeHtml(a.username)}</strong></td>
                    <td>
                      <div class="mono" style="font-size:0.8rem">${escapeHtml(a.student_id || a.email || "--")}</div>
                      <span class="badge badge-slate">${escapeHtml(a.category_tag || a.campus_type)}</span>
                    </td>
                    <td class="mono"><strong>${a.total_score}</strong> / ${a.max_score}</td>
                    <td class="mono">${a.percentage}%</td>
                    <td class="mono">${a.attempted_count ?? (a.correct_count + a.incorrect_count)}</td>
                    <td class="mono" style="color:var(--emerald)">${a.correct_count}</td>
                    <td class="mono" style="color:var(--rose)">${a.incorrect_count}</td>
                    <td class="mono">${formatReadableTime(a.total_time_spent_seconds)}</td>
                    <td>
                      <button class="btn btn-outline btn-sm" type="button" onclick="event.stopPropagation(); openConciseStudentAttempt(${a.attempt_id})">Responses</button>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
          : `<div class="muted">No submitted attempts match the selected filters.</div>`
      }
    </div>
  `;
}

async function openConciseStudentAttempt(attemptId) {
  try {
    const data = await apiRequest("GET", `/api/admin/attempts/${attemptId}/concise`);
    const rows = data.rows || [];
    openGenericModal(`
      <div style="margin-bottom:14px">
        <span class="eyebrow">CONCISE CANDIDATE RESPONSE LOG</span>
        <h3 style="margin:4px 0">${escapeHtml(data.username)} <span class="mono muted" style="font-size:0.9rem">(${escapeHtml(data.student_id || data.email || "--")})</span></h3>
        <div class="muted" style="font-size:0.85rem">
          Exam: <strong>${escapeHtml(data.exam_title)}</strong> • Score: <strong class="mono">${data.total_score} / ${data.max_score} (${data.percentage}%)</strong> • Total Time: <strong class="mono">${formatReadableTime(data.total_time_spent_seconds)}</strong>
        </div>
      </div>
      <div class="table-wrap" style="max-height:62vh; overflow-y:auto;">
        <table class="data-table concise-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Question Wording</th>
              <th>Selected Answer</th>
              <th>Correct Answer</th>
              <th>Time</th>
              <th>Marks</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map((r) => {
                const statusClr = r.is_correct === 1 || r.is_correct === 2
                  ? "var(--emerald)"
                  : r.is_correct === 0
                  ? "var(--rose)"
                  : "var(--text-muted)";
                return `
                  <tr>
                    <td class="mono" style="white-space:nowrap">Q${r.question_number}<div class="muted" style="font-size:0.7rem">${escapeHtml(r.section_title)}</div></td>
                    <td>${renderRichContent(r.prompt)}</td>
                    <td class="mono" style="color:${statusClr}; font-weight:600">${escapeHtml(r.selected_answer)}</td>
                    <td class="mono" style="color:var(--emerald)">${escapeHtml(r.correct_answer)}</td>
                    <td class="mono" style="white-space:nowrap">${r.time_spent_seconds}s</td>
                    <td class="mono" style="white-space:nowrap">${r.marks_awarded}/${r.max_marks}</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    `);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function exportAnalyticsCsv() {
  if (!LastAdminAnalytics || !LastAdminAnalytics.attempts.length) {
    showToast("No attempt rows to export.", "error");
    return;
  }
  const headers = ["Rank", "Name", "Role", "Identifier", "Class", "Section", "Campus", "Score", "MaxScore", "Percentage", "Accuracy", "TimeSeconds"];
  const lines = [headers.join(",")];
  LastAdminAnalytics.attempts.forEach((a) => {
    lines.push(
      [
        a.rank,
        `"${(a.username || "").replace(/"/g, '""')}"`,
        a.role,
        `"${a.student_id || a.email || ""}"`,
        `"${a.class_name}"`,
        `"${a.section_name}"`,
        a.campus_type,
        a.total_score,
        a.max_score,
        a.percentage,
        a.accuracy,
        a.total_time_spent_seconds,
      ].join(",")
    );
  });
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `exam_${LastAdminAnalytics.exam.id}_results.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

/* PROCTORING MONITOR (FROZEN EXAMS -> RESUME OR FINISH) */
async function renderAdminProctoring(silent = false) {
  try {
    const data = await apiRequest("GET", "/api/admin/proctoring", null, { silent });
    const frozen = data.frozen || [];
    const history = data.proctor_history || [];

    const btn = document.getElementById("admin-proctor-tab-btn");
    if (btn) {
      btn.innerHTML = frozen.length > 0
        ? `Proctoring Monitor <span class="badge badge-rose">${frozen.length} Frozen</span>`
        : "Proctoring Monitor";
    }

    document.getElementById("admin-content").innerHTML = `
      <div class="glass-card mb-20">
        <div class="section-head" style="margin-bottom:14px">
          <div>
            <h3 style="margin:0">Live Frozen Examinations (${frozen.length})</h3>
            <p class="muted" style="margin:4px 0 0; font-size:0.84rem">
              Tests frozen due to tab switching, minimizing, or exiting fullscreen. Review and either <strong>Resume</strong> (restores exact remaining time &amp; answers in fullscreen) or <strong>Finish</strong> (submits immediately).
            </p>
          </div>
          <button class="btn btn-outline btn-sm" onclick="renderAdminProctoring()">Refresh Now</button>
        </div>
        ${
          frozen.length
            ? `<div class="table-wrap"><table class="data-table">
                <thead>
                  <tr><th>Candidate</th><th>Exam</th><th>Freeze Reason</th><th>Frozen Timer</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  ${frozen
                    .map(
                      (f) => `
                    <tr class="highlight-row">
                      <td>
                        <strong>${escapeHtml(f.username)}</strong>
                        <div class="mono muted" style="font-size:0.78rem">${escapeHtml(f.student_id || f.email || "--")} • ${escapeHtml(f.campus_type)}</div>
                      </td>
                      <td><strong>${escapeHtml(f.exam_title)}</strong></td>
                      <td><span class="badge badge-rose">${escapeHtml(f.freeze_reason)}</span></td>
                      <td class="mono">
                        ${f.remaining_seconds === null ? "Untimed" : `<div>Expiry: ${formatDuration(f.remaining_seconds)}</div>`}
                        <div class="muted" style="font-size:0.74rem">Left off at: ${formatDuration(f.total_time_spent_seconds || 0)} spent</div>
                      </td>
                      <td>
                        <div style="display:flex; gap:8px; flex-wrap:wrap;">
                          <button class="btn btn-success btn-sm" onclick="adminResumeFrozenAttempt(${f.attempt_id})">Resume Test</button>
                          <button class="btn btn-danger btn-sm" onclick="adminFinishFrozenAttempt(${f.attempt_id})">Finish &amp; Submit</button>
                        </div>
                      </td>
                    </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
            : `<div class="muted">No examinations are currently frozen.</div>`
        }
      </div>

      <div class="glass-card">
        <h3 style="margin:0 0 12px">Recent Proctoring Events</h3>
        ${
          history.length
            ? `<div class="table-wrap"><table class="data-table">
                <thead><tr><th>Candidate</th><th>Exam</th><th>Score</th><th>Warnings / Resumes</th><th>Notes</th><th>Action</th></tr></thead>
                <tbody>
                  ${history
                    .map(
                      (h) => `
                    <tr>
                      <td><strong>${escapeHtml(h.username)}</strong> <span class="mono muted">(${escapeHtml(h.student_id || h.email || "--")})</span></td>
                      <td>${escapeHtml(h.exam_title)}</td>
                      <td class="mono">${h.total_score} / ${h.max_score}</td>
                      <td class="mono">${h.proctor_warnings} warn / ${h.resume_count} res</td>
                      <td style="font-size:0.82rem">${escapeHtml(h.auto_submitted_reason || "Flagged during exam")}</td>
                      <td><button class="btn btn-outline btn-sm" onclick="viewAttemptResult(${h.attempt_id})">Report</button></td>
                    </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
            : `<div class="muted">No proctoring incidents recorded yet.</div>`
        }
      </div>
    `;
  } catch (err) {
    if (!silent) showToast(err.message, "error");
  }
}

async function adminFreezeLiveAttempt(attemptId) {
  const ok = await showConfirmDialog({
    title: "Freeze Candidate Test?",
    message: "This will immediately pause the candidate's active exam and lock their screen for proctoring review. Their timer and answers remain saved at this exact point.",
    confirmText: "Freeze Test",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("POST", `/api/admin/attempts/${attemptId}/freeze`, {
      reason: "Frozen by Administrator from Live Test Monitor",
    });
    showToast("Candidate test frozen for review.", "info");
    await renderAdminLiveCandidates();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminResumeFrozenAttempt(attemptId) {
  const ok = await showConfirmDialog({
    title: "Resume Candidate Test?",
    message: "The student will resume in fullscreen from the exact remaining time and with all retained responses.",
    confirmText: "Resume Test",
  });
  if (!ok) return;
  try {
    await apiRequest("POST", `/api/admin/attempts/${attemptId}/resume`, {});
    showToast("Attempt resumed! Student can now continue in fullscreen.", "success");
    await renderAdminProctoring();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminFinishFrozenAttempt(attemptId) {
  const ok = await showConfirmDialog({
    title: "Finish & Submit Frozen Test?",
    message: "This will immediately submit and grade the candidate's retained responses.",
    confirmText: "Finish & Submit",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiRequest("POST", `/api/admin/attempts/${attemptId}/finish`, {});
    showToast("Attempt finished and graded.", "success");
    await renderAdminProctoring();
  } catch (err) {
    showToast(err.message, "error");
  }
}
