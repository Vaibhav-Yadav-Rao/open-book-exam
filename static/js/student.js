/* Student & Gmail User Portal, Exam Runner, and Result Analytics */

let ExamSession = null;
let RunnerTimerHandle = null;
let FreezePollHandle = null;
let FreezeClockHandle = null;
let PendingSubmitRetryHandle = null;
let PendingReleaseCountdownHandle = null;
let LastSolutionFilter = "all";
let LastSolutionSectionFilter = "all";
let LastResultTab = "overview";
let _OfflineFlushBound = false;

const PENDING_SUBMIT_QUEUE_KEY = "openbook_pending_submissions";

function _draftStorageKey(attemptId) {
  return attemptId ? `openbook_draft_${attemptId}` : null;
}

function saveLocalDraftBackup(synced = false) {
  if (!ExamSession || ExamSession.practiceMode || !ExamSession.attemptId) return;
  const key = _draftStorageKey(ExamSession.attemptId);
  if (!key) return;
  try {
    localStorage.setItem(
      key,
      JSON.stringify({
        attemptId: ExamSession.attemptId,
        examId: ExamSession.exam?.id,
        answers: ExamSession.answers || {},
        reviewFlags: ExamSession.reviewFlags || {},
        questionTimes: ExamSession.questionTimes || {},
        sectionTimes: ExamSession.sectionTimes || {},
        totalElapsed: ExamSession.totalElapsed || 0,
        activeSecIdx: ExamSession.activeSecIdx || 0,
        activeQIdx: ExamSession.activeQIdx || 0,
        proctorWarnings: ExamSession.proctorWarnings || 0,
        frozen: Boolean(ExamSession.frozen),
        freezeReason: ExamSession.freezeReason || "",
        offlineFrozenPending: Boolean(ExamSession.offlineFrozenPending),
        pendingSubmit: Boolean(ExamSession.pendingSubmit),
        pendingSubmitReason: ExamSession.pendingSubmitReason || "",
        synced: Boolean(synced),
        updatedAt: Date.now(),
      })
    );
  } catch {
    // Ignore storage quota errors
  }
}

function readLocalDraftBackup(attemptId) {
  const key = _draftStorageKey(attemptId);
  if (!key) return null;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function clearLocalDraftBackup(attemptId) {
  const key = _draftStorageKey(attemptId);
  if (key) {
    try {
      localStorage.removeItem(key);
    } catch {
      // Ignore
    }
  }
  removePendingSubmissionEntry(attemptId);
}

function readPendingSubmissionsMap() {
  try {
    const raw = localStorage.getItem(PENDING_SUBMIT_QUEUE_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function savePendingSubmissionEntry(entry) {
  if (!entry || !entry.attemptId) return;
  try {
    const map = readPendingSubmissionsMap();
    map[String(entry.attemptId)] = entry;
    localStorage.setItem(PENDING_SUBMIT_QUEUE_KEY, JSON.stringify(map));
  } catch {
    // Ignore
  }
}

function removePendingSubmissionEntry(attemptId) {
  if (!attemptId) return;
  try {
    const map = readPendingSubmissionsMap();
    if (String(attemptId) in map) {
      delete map[String(attemptId)];
      localStorage.setItem(PENDING_SUBMIT_QUEUE_KEY, JSON.stringify(map));
    }
  } catch {
    // Ignore
  }
}

async function flushPendingSubmissionsQueue() {
  if (!window.AppState.token || !window.AppState.user || window.AppState.user.role === "admin") return;
  const map = readPendingSubmissionsMap();
  const entries = Object.values(map).filter((e) => !e.userId || e.userId === window.AppState.user.id);
  for (const entry of entries) {
    try {
      await apiRequest(
        "POST",
        `/api/attempts/${entry.attemptId}/submit`,
        entry.payload,
        { silent: true }
      );
      clearLocalDraftBackup(entry.attemptId);
      showToast("Queued offline exam submission completed!", "success");
    } catch (err) {
      if (err && err.status && err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429) {
        // Attempt was already submitted or rejected permanently
        clearLocalDraftBackup(entry.attemptId);
      }
    }
  }
}

function updateRunnerSyncBadge(status = "synced") {
  if (!ExamSession) return;
  ExamSession.syncStatus = status;
  const el = document.getElementById("runner-sync-badge");
  if (!el) return;
  if (ExamSession.practiceMode) {
    el.className = "badge badge-indigo";
    el.textContent = "Practice Local";
    return;
  }
  if (status === "offline") {
    el.className = "badge badge-amber";
    el.textContent = navigator.onLine ? "Saved Locally • Sync Pending" : "Offline • Backed Up Locally";
  } else if (status === "syncing") {
    el.className = "badge badge-cyan";
    el.textContent = "Syncing...";
  } else {
    el.className = "badge badge-emerald";
    el.textContent = "Cloud Synced";
  }
}

function _flushDraftWithKeepalive() {
  if (!ExamSession || ExamSession.practiceMode || !ExamSession.attemptId || ExamSession.submitting) return;
  saveLocalDraftBackup(false);
  if (!window.AppState.token) return;
  try {
    fetch(`/api/attempts/${ExamSession.attemptId}/save`, {
      method: "POST",
      keepalive: true,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${window.AppState.token}`,
      },
      body: JSON.stringify({
        answers: ExamSession.answers,
        review_flags: ExamSession.reviewFlags,
        question_times: ExamSession.questionTimes,
        section_times: ExamSession.sectionTimes,
        total_time_spent_seconds: ExamSession.totalElapsed,
        proctor_warnings: ExamSession.proctorWarnings || 0,
        current_section_index: ExamSession.activeSecIdx || 0,
        current_question_index: ExamSession.activeQIdx || 0,
      }),
    }).catch(() => {});
  } catch {
    // Ignore
  }
}

function ensureOfflineSyncListeners() {
  if (_OfflineFlushBound || typeof window === "undefined") return;
  _OfflineFlushBound = true;
  window.addEventListener("online", () => {
    if (ExamSession && !ExamSession.practiceMode && ExamSession.attemptId) {
      if (ExamSession.pendingSubmit) {
        retryPendingSubmissionNow();
        return;
      }
      if (ExamSession.frozen && ExamSession.offlineFrozenPending) {
        syncOfflineFreezeToServer().then((ok) => {
          if (ok) showToast("Connection restored — freeze lock synced.", "info");
        });
        return;
      }
      updateRunnerSyncBadge("syncing");
      saveRunnerProgressSilent().then((ok) => {
        if (ok) showToast("Connection restored — answers synced to cloud.", "success");
      });
    } else {
      flushPendingSubmissionsQueue();
    }
  });
  window.addEventListener("offline", () => {
    if (ExamSession && !ExamSession.practiceMode) {
      saveLocalDraftBackup(false);
      updateRunnerSyncBadge("offline");
      showToast("Network offline — answers are safely backed up on this device.", "info");
    }
  });
  window.addEventListener("pagehide", _flushDraftWithKeepalive);
}

let ProctorState = {
  awayStartMs: null,
  awayReason: "",
  awayCheckTimer: null,
  leaveDebounceTimer: null,
  active: false,
  enteringFullscreen: false,
  fullscreenEnforced: false,
};

function isFullscreenActive() {
  return Boolean(document.fullscreenElement || document.webkitFullscreenElement);
}

async function tryRequestFullscreen() {
  const el = document.documentElement;
  const fn = el.requestFullscreen || el.webkitRequestFullscreen;
  const fsSupported = Boolean(fn) && (document.fullscreenEnabled ?? document.webkitFullscreenEnabled ?? true);
  if (!fsSupported) return false;
  if (isFullscreenActive()) return true;
  try {
    ProctorState.enteringFullscreen = true;
    await Promise.race([
      Promise.resolve(fn.call(el)),
      new Promise((res) => setTimeout(res, 600)),
    ]);
    return isFullscreenActive();
  } catch {
    return false;
  } finally {
    setTimeout(() => {
      ProctorState.enteringFullscreen = false;
    }, 150);
  }
}

async function exitFullscreenSafely() {
  try {
    if (document.fullscreenElement && document.exitFullscreen) {
      await document.exitFullscreen();
    }
  } catch {
    // Ignore
  }
}

function ensureFullscreenBeforeExam() {
  return new Promise(async (resolve) => {
    const ok = await tryRequestFullscreen();
    if (ok) {
      ProctorState.fullscreenEnforced = true;
      resolve(true);
      return;
    }
    const overlay = document.getElementById("fullscreen-gate-overlay");
    const titleEl = document.getElementById("fs-gate-title");
    const msgEl = document.getElementById("fs-gate-msg");
    const cntEl = document.getElementById("fs-gate-countdown");
    const btn = document.getElementById("fs-gate-btn");

    const fsAllowed = Boolean(document.documentElement.requestFullscreen || document.documentElement.webkitRequestFullscreen)
      && (document.fullscreenEnabled ?? document.webkitFullscreenEnabled ?? true);

    let fallbackReady = !fsAllowed;
    titleEl.textContent = "Fullscreen Mode Required";
    msgEl.textContent = fsAllowed
      ? "This examination must run in full-screen window mode. Minimizing or exiting full screen is monitored by proctoring."
      : "Fullscreen API is restricted by this embedded browser view. Click below to launch in full-window proctored mode.";
    cntEl.textContent = "";
    btn.textContent = fsAllowed ? "Enter Fullscreen & Start Exam" : "Continue in Full-Window Mode";
    overlay.classList.remove("hidden");

    const onClick = async () => {
      if (fallbackReady) {
        const entered = await tryRequestFullscreen();
        ProctorState.fullscreenEnforced = Boolean(entered);
        overlay.classList.add("hidden");
        btn.removeEventListener("click", onClick);
        resolve(true);
        return;
      }
      const entered = await tryRequestFullscreen();
      if (entered) {
        ProctorState.fullscreenEnforced = true;
        overlay.classList.add("hidden");
        btn.removeEventListener("click", onClick);
        resolve(true);
        return;
      }
      fallbackReady = true;
      msgEl.textContent = "Browser or embedded view blocked native fullscreen API. Tab-switching and window-blur proctoring remain active. Click below to launch in full-window mode.";
      btn.textContent = "Continue in Full-Window Mode";
    };
    btn.addEventListener("click", onClick);
  });
}

function stopRunnerTimer() {
  if (RunnerTimerHandle) {
    clearInterval(RunnerTimerHandle);
    RunnerTimerHandle = null;
  }
  stopProctoringListeners();
  stopFreezeMonitor();
  stopPendingSubmitOverlay();
}

function stopPendingSubmitOverlay() {
  if (PendingSubmitRetryHandle) {
    clearInterval(PendingSubmitRetryHandle);
    PendingSubmitRetryHandle = null;
  }
  document.getElementById("pending-submit-overlay")?.classList.add("hidden");
}

function stopFreezeMonitor() {
  if (FreezePollHandle) {
    clearInterval(FreezePollHandle);
    FreezePollHandle = null;
  }
  if (FreezeClockHandle) {
    clearInterval(FreezeClockHandle);
    FreezeClockHandle = null;
  }
  document.getElementById("proctor-freeze-overlay")?.classList.add("hidden");
}

function stopProctoringListeners() {
  ProctorState.active = false;
  ProctorState.awayStartMs = null;
  ProctorState.awayReason = "";
  if (ProctorState.awayCheckTimer) {
    clearInterval(ProctorState.awayCheckTimer);
    ProctorState.awayCheckTimer = null;
  }
  if (ProctorState.leaveDebounceTimer) {
    clearTimeout(ProctorState.leaveDebounceTimer);
    ProctorState.leaveDebounceTimer = null;
  }
  document.getElementById("fullscreen-gate-overlay")?.classList.add("hidden");
  document.removeEventListener("visibilitychange", onProctorVisibilityChange);
  document.removeEventListener("fullscreenchange", onProctorFullscreenChange);
  window.removeEventListener("blur", onProctorWindowBlur);
  window.removeEventListener("focus", onProctorWindowFocus);
  window.removeEventListener("beforeunload", onExamBeforeUnload);
}

function startProctoringListeners() {
  stopProctoringListeners();
  ProctorState.active = true;
  document.addEventListener("visibilitychange", onProctorVisibilityChange);
  document.addEventListener("fullscreenchange", onProctorFullscreenChange);
  window.addEventListener("blur", onProctorWindowBlur);
  window.addEventListener("focus", onProctorWindowFocus);
  window.addEventListener("beforeunload", onExamBeforeUnload);
}

function onExamBeforeUnload(e) {
  if (ExamSession && !ExamSession.submitting) {
    e.preventDefault();
    e.returnValue = "";
  }
}

function onProctorFullscreenChange() {
  if (!ProctorState.active || !ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  if (ProctorState.enteringFullscreen || !ProctorState.fullscreenEnforced) return;
  if (!isFullscreenActive()) {
    handleProctorLeave("Exited fullscreen mode / Window minimized — Unfair means");
  } else if (ProctorState.awayStartMs !== null && !document.hidden && document.hasFocus()) {
    handleProctorReturn();
  }
}

function onProctorVisibilityChange() {
  if (!ProctorState.active || !ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  if (document.hidden) {
    scheduleProctorLeaveCheck("Tab switching / Window minimized — Unfair means");
  } else if (!ProctorState.fullscreenEnforced || isFullscreenActive()) {
    handleProctorReturn();
  }
}

function onProctorWindowBlur() {
  if (!ProctorState.active || !ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  scheduleProctorLeaveCheck("Application / Tab switch detected — Unfair means");
}

function onProctorWindowFocus() {
  if (!ProctorState.active || !ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  if (!document.hidden && (!ProctorState.fullscreenEnforced || isFullscreenActive())) {
    handleProctorReturn();
  }
}

function scheduleProctorLeaveCheck(reasonText) {
  if (ProctorState.awayStartMs !== null || ProctorState.leaveDebounceTimer) return;
  ProctorState.leaveDebounceTimer = setTimeout(() => {
    ProctorState.leaveDebounceTimer = null;
    if (!ProctorState.active || !ExamSession || ExamSession.submitting || ExamSession.frozen) return;
    if (document.hidden || !document.hasFocus() || (ProctorState.fullscreenEnforced && !isFullscreenActive())) {
      handleProctorLeave(reasonText);
    }
  }, 60);
}

async function handleProctorLeave(reasonText = "Tab switching / Unfair means detected") {
  if (!ExamSession || ExamSession.submitting || ExamSession.frozen || ProctorState.awayStartMs !== null) return;
  ProctorState.awayStartMs = Date.now();
  ProctorState.awayReason = reasonText;
  ExamSession.proctorWarnings = (ExamSession.proctorWarnings || 0) + 1;
  saveRunnerProgressSilent();

  if (ExamSession.proctorWarnings >= 2) {
    await triggerProctorFreeze(`Repeated violation: ${reasonText}`);
    return;
  }

  // If user exited fullscreen while still viewing page, show urgent 15s re-enter fullscreen overlay
  const fsOverlay = document.getElementById("fullscreen-gate-overlay");
  const fsBtn = document.getElementById("fs-gate-btn");
  if (!isFullscreenActive() && document.documentElement.requestFullscreen) {
    document.getElementById("fs-gate-title").textContent = "Warning (1/1): Return to Fullscreen!";
    document.getElementById("fs-gate-msg").textContent = "Exiting fullscreen or minimizing is prohibited. Re-enter fullscreen within 15 seconds or your test will freeze for Administrator review.";
    document.getElementById("fs-gate-countdown").textContent = "15.0s remaining";
    fsBtn.textContent = "Re-enter Fullscreen Now";
    fsOverlay.classList.remove("hidden");
    fsBtn.onclick = async () => {
      const ok = await tryRequestFullscreen();
      if (ok) {
        fsOverlay.classList.add("hidden");
        handleProctorReturn();
      }
    };
  }

  // Monitor 15-second grace window on first violation
  ProctorState.awayCheckTimer = setInterval(async () => {
    if (!ExamSession || ExamSession.submitting || ExamSession.frozen || ProctorState.awayStartMs === null) {
      clearInterval(ProctorState.awayCheckTimer);
      ProctorState.awayCheckTimer = null;
      return;
    }
    const elapsedSec = (Date.now() - ProctorState.awayStartMs) / 1000;
    const rem = Math.max(0, 15 - elapsedSec);
    const cntEl = document.getElementById("fs-gate-countdown");
    if (cntEl && !fsOverlay.classList.contains("hidden")) {
      cntEl.textContent = `${rem.toFixed(1)}s remaining`;
    }
    if (elapsedSec > 15) {
      clearInterval(ProctorState.awayCheckTimer);
      ProctorState.awayCheckTimer = null;
      ProctorState.awayStartMs = null;
      fsOverlay.classList.add("hidden");
      await triggerProctorFreeze(`${ProctorState.awayReason} (exceeded 15s limit)`);
    }
  }, 200);
}

async function handleProctorReturn() {
  if (ProctorState.leaveDebounceTimer) {
    clearTimeout(ProctorState.leaveDebounceTimer);
    ProctorState.leaveDebounceTimer = null;
  }
  if (ProctorState.awayStartMs === null) return;
  if (ProctorState.awayCheckTimer) {
    clearInterval(ProctorState.awayCheckTimer);
    ProctorState.awayCheckTimer = null;
  }
  document.getElementById("fullscreen-gate-overlay")?.classList.add("hidden");
  const awaySec = (Date.now() - ProctorState.awayStartMs) / 1000;
  const lastReason = ProctorState.awayReason;
  ProctorState.awayStartMs = null;

  if (!ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  if (awaySec > 15) {
    await triggerProctorFreeze(`${lastReason} (away for ${awaySec.toFixed(1)}s > 15s)`);
    return;
  }

  const badge = document.getElementById("runner-proctor-badge");
  if (badge) {
    badge.textContent = "Proctor Warning: 1/1 (Final)";
    badge.className = "badge badge-rose";
  }
  await showAlertDialog({
    title: "Proctoring Warning (1 of 1)",
    message: `Detected: ${lastReason} (${awaySec.toFixed(1)}s). Any subsequent tab switch, app switch, or fullscreen exit will freeze your exam for Administrator review.`,
    buttonText: "Re-enter Fullscreen & Continue",
    danger: true,
  });
  await tryRequestFullscreen();
}

async function syncOfflineFreezeToServer() {
  if (!ExamSession || !ExamSession.attemptId || !ExamSession.frozen) return false;
  try {
    const st = await apiRequest("POST", `/api/attempts/${ExamSession.attemptId}/freeze`, {
      reason: ExamSession.freezeReason || "Tab switching / Unfair means detected",
      answers: ExamSession.answers,
      review_flags: ExamSession.reviewFlags,
      question_times: ExamSession.questionTimes,
      section_times: ExamSession.sectionTimes,
      total_time_spent_seconds: ExamSession.totalElapsed,
      proctor_warnings: ExamSession.proctorWarnings || 1,
      current_section_index: ExamSession.activeSecIdx || 0,
      current_question_index: ExamSession.activeQIdx || 0,
    });
    ExamSession.offlineFrozenPending = false;
    saveLocalDraftBackup(true);
    const noteEl = document.getElementById("freeze-status-note");
    if (noteEl && st.is_frozen) {
      noteEl.innerHTML = `Your answers and remaining time have been locked. Please wait for the Administrator to review and either <strong>Resume</strong> or <strong>Finish</strong> your test. If no action is taken before the timer expires, your test will auto-submit.`;
    }
    return true;
  } catch {
    return false;
  }
}

async function triggerProctorFreeze(reason) {
  if (!ExamSession || ExamSession.submitting || ExamSession.frozen) return;
  ExamSession.frozen = true;
  ExamSession.freezeReason = reason || "Tab switching / Unfair means detected";
  ExamSession.offlineFrozenPending = true;
  if (RunnerTimerHandle) {
    clearInterval(RunnerTimerHandle);
    RunnerTimerHandle = null;
  }
  stopProctoringListeners();
  saveLocalDraftBackup(false);

  const exam = ExamSession.exam;
  const estRem =
    exam && exam.timing_mode !== "unrestricted" && exam.total_time_seconds > 0
      ? Math.max(0, exam.total_time_seconds - (ExamSession.totalElapsed || 0))
      : null;

  showFrozenLockScreen({
    attempt_id: ExamSession.attemptId,
    is_frozen: true,
    freeze_reason: ExamSession.freezeReason,
    remaining_seconds: estRem,
    status: "in_progress",
    offline_pending: true,
  });

  try {
    const st = await apiRequest("POST", `/api/attempts/${ExamSession.attemptId}/freeze`, {
      reason: ExamSession.freezeReason,
      answers: ExamSession.answers,
      review_flags: ExamSession.reviewFlags,
      question_times: ExamSession.questionTimes,
      section_times: ExamSession.sectionTimes,
      total_time_spent_seconds: ExamSession.totalElapsed,
      proctor_warnings: ExamSession.proctorWarnings || 1,
      current_section_index: ExamSession.activeSecIdx || 0,
      current_question_index: ExamSession.activeQIdx || 0,
    });
    ExamSession.offlineFrozenPending = false;
    saveLocalDraftBackup(true);
    showFrozenLockScreen(st);
  } catch {
    // Screen stays locked locally; FreezePollHandle + online event will sync automatically when network returns
    const noteEl = document.getElementById("freeze-status-note");
    if (noteEl) {
      noteEl.innerHTML = `<strong>Network Offline:</strong> Your screen is locked locally and your answers are safely saved. Freeze state will sync automatically to the server as soon as connection returns.`;
    }
  }
}

function showFrozenLockScreen(st) {
  stopFreezeMonitor();
  const overlay = document.getElementById("proctor-freeze-overlay");
  const reasonTitle = document.getElementById("freeze-reason-title");
  const reasonDetail = document.getElementById("freeze-reason-detail");
  const clockEl = document.getElementById("freeze-remaining-clock");
  const noteEl = document.getElementById("freeze-status-note");
  const resumedActions = document.getElementById("freeze-resumed-actions");
  const resumeBtn = document.getElementById("freeze-resume-btn");

  reasonTitle.textContent = "Unfair Means Detected — Exam Frozen";
  reasonDetail.textContent = st.freeze_reason || "Tab switching or fullscreen exit detected.";
  noteEl.classList.remove("hidden");
  if (st.offline_pending) {
    noteEl.innerHTML = `<strong>Syncing Freeze State:</strong> Screen is locked locally and answers are backed up. Will sync with Administrator as soon as network is reachable.`;
  } else {
    noteEl.innerHTML = `Your answers and remaining time have been locked. Please wait for the Administrator to review and either <strong>Resume</strong> or <strong>Finish</strong> your test. If no action is taken before the timer expires, your test will auto-submit.`;
  }
  resumedActions.classList.add("hidden");
  overlay.classList.remove("hidden");

  let remLocal = st.remaining_seconds;
  const updateFreezeClock = () => {
    if (remLocal === null || remLocal === undefined) {
      clockEl.textContent = "Untimed (Awaiting Admin)";
    } else {
      clockEl.textContent = formatDuration(remLocal);
    }
  };
  updateFreezeClock();

  FreezeClockHandle = setInterval(() => {
    if (remLocal !== null && remLocal !== undefined && remLocal > 0) {
      remLocal -= 1;
      updateFreezeClock();
    }
  }, 1000);

  FreezePollHandle = setInterval(async () => {
    if (!ExamSession) {
      stopFreezeMonitor();
      return;
    }
    try {
      if (ExamSession.offlineFrozenPending) {
        const synced = await syncOfflineFreezeToServer();
        if (!synced) return;
      }
      const live = await apiRequest("GET", `/api/attempts/${ExamSession.attemptId}/status`, null, { silent: true });
      if (live.remaining_seconds !== null && live.remaining_seconds !== undefined) {
        remLocal = live.remaining_seconds;
        updateFreezeClock();
      }
      if (live.status === "submitted") {
        const finishedAttemptId = ExamSession.attemptId;
        clearLocalDraftBackup(finishedAttemptId);
        ExamSession = null;
        stopRunnerTimer();
        await exitFullscreenSafely();
        showToast(live.auto_submitted_reason || "Exam submitted.", "info");
        await viewAttemptResult(finishedAttemptId);
        return;
      }
      if (!live.is_frozen) {
        clearInterval(FreezePollHandle);
        FreezePollHandle = null;
        clearInterval(FreezeClockHandle);
        FreezeClockHandle = null;

        noteEl.classList.add("hidden");
        resumedActions.classList.remove("hidden");
        reasonTitle.textContent = "Administrator Approved Resume";
        reasonDetail.textContent = "Your remaining time and saved answers have been restored. Click below to continue in Fullscreen.";

        resumeBtn.onclick = async () => {
          await ensureFullscreenBeforeExam();
          if (!ExamSession) return;
          ExamSession.frozen = false;
          ExamSession.offlineFrozenPending = false;
          ExamSession.freezeReason = "";
          ExamSession.proctorWarnings = 0;
          ExamSession.totalElapsed = Number(live.total_time_spent_seconds ?? ExamSession.totalElapsed);
          ExamSession.sectionTimes = live.section_time_spent || ExamSession.sectionTimes;
          if (live.current_section_index !== undefined && live.current_section_index !== null) {
            ExamSession.activeSecIdx = Number(live.current_section_index);
          }
          if (live.current_question_index !== undefined && live.current_question_index !== null) {
            ExamSession.activeQIdx = Number(live.current_question_index);
          }
          saveLocalDraftBackup(true);
          overlay.classList.add("hidden");
          renderExamRunner();
          startRunnerTicker();
          startProctoringListeners();
          showToast("Exam resumed from exact point where left!", "success");
        };
      }
    } catch {
      // Transient network poll error; retry next tick
    }
  }, 2500);
}

window.StudentActiveTab = "live";

function switchStudentTab(tabName) {
  window.StudentActiveTab = tabName;
  document.querySelectorAll("[data-stu-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.stuTab === tabName);
  });
  document.getElementById("stu-tab-catalog")?.classList.toggle("hidden", tabName === "results");
  document.getElementById("stu-tab-history")?.classList.toggle("hidden", tabName !== "results");
  if (tabName === "results") {
    fetchAndRenderStudentHistory();
  } else {
    fetchAndRenderStudentCatalog(tabName);
  }
}

async function loadStudentDashboard() {
  const user = window.AppState.user;
  if (!user) return;
  document.getElementById("student-welcome-title").textContent = `Welcome, ${user.username}`;
  const catParts = [
    user.role === "student" ? `Student ID: ${user.student_id}` : `Gmail: ${user.email}`,
    `Category: ${user.category_tag || "General"}`,
    user.class_name ? `Class: ${user.class_name}` : null,
    user.section_name ? `Section: ${user.section_name}` : null,
    user.campus_type ? `Mode: ${user.campus_type}` : null,
  ].filter(Boolean);
  document.getElementById("student-profile-meta").textContent = catParts.join("  •  ");

  switchStudentTab(window.StudentActiveTab || "live");
}

async function fetchAndRenderStudentCatalog(tabOverride = null) {
  const activeTab = tabOverride || window.StudentActiveTab || "live";
  if (activeTab === "results") return;

  const search = (document.getElementById("stu-search")?.value || "").trim();
  const subject = document.getElementById("stu-filter-subject")?.value || "";
  const scope = document.getElementById("stu-filter-scope")?.value || "";
  const level = document.getElementById("stu-filter-level")?.value || "";

  const params = new URLSearchParams();
  params.set("mode", activeTab);
  if (search) params.set("search", search);
  if (subject) params.set("subject", subject);
  if (scope) params.set("scope", scope);
  if (level) params.set("level", level);

  const data = await apiRequest("GET", `/api/public/exams?${params.toString()}`);

  const subSel = document.getElementById("stu-filter-subject");
  if (subSel && subSel.options.length <= 1) {
    data.subjects.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s;
      opt.textContent = s;
      subSel.appendChild(opt);
    });
  }

  window.StudentPrevAttemptedExpanded = false;
  const isActiveOrPendingLive = (ex) => {
    const attStat = ex.attempt_status;
    if (!attStat) return true;
    const hasRemaining = Boolean(attStat.has_in_progress || attStat.can_start_new);
    const hasPendingResults = Boolean(ex.user_best_attempt && ex.user_best_attempt.results_released === false);
    return hasRemaining || hasPendingResults;
  };

  let visibleExams = data.exams;
  let prevAttemptedExams = [];
  if (activeTab === "live") {
    visibleExams = data.exams.filter(isActiveOrPendingLive);
    prevAttemptedExams = data.exams.filter((ex) => !isActiveOrPendingLive(ex));
  }

  const banner = document.getElementById("stu-catalog-banner");
  if (banner) {
    banner.classList.remove("hidden");
    if (activeTab === "live") {
      banner.innerHTML = `<strong>My Live Tests:</strong> Showing live tests with remaining attempts or pending results for your category (<strong>${escapeHtml(window.AppState.user?.category_tag || "General")}</strong>). Completed tests appear under <em>Previously Attempted Tests</em> below.`;
    } else {
      banner.innerHTML = `<strong>Practice &amp; Attempted Tests:</strong> Attempt unlimited times with <strong>no proctoring</strong>. Practice scores are <strong>not stored</strong> in the database and <strong>no rank</strong> is generated.`;
    }
  }

  const container = document.getElementById("stu-exam-list");
  const prevWrap = document.getElementById("stu-prev-attempted-wrap");

  if (!visibleExams.length) {
    container.innerHTML = `<div class="glass-card muted">${
      activeTab === "live"
        ? prevAttemptedExams.length
          ? "No active live tests with remaining attempts or pending results right now. Expand Previously Attempted Tests below to review completed exams."
          : "No live tests currently available for your category. Check the Practice & Attempted tab for old/other-category tests."
        : "No practice or turned-over tests available yet."
    }</div>`;
  } else {
    container.innerHTML = visibleExams.map((ex) => renderExamCardHtml(ex, true)).join("");
  }

  if (prevWrap) {
    if (activeTab === "live" && prevAttemptedExams.length > 0) {
      prevWrap.classList.remove("hidden");
      prevWrap.innerHTML = `
        <div style="display:flex; justify-content:center;">
          <button class="btn btn-outline" id="toggle-prev-live-btn" type="button" data-count="${prevAttemptedExams.length}" onclick="togglePrevAttemptedLiveTests()">
            Show Previously Attempted Tests (${prevAttemptedExams.length}) &#9662;
          </button>
        </div>
        <div id="stu-prev-attempted-grid" class="exam-grid hidden" style="margin-top:16px;">
          ${prevAttemptedExams.map((ex) => renderExamCardHtml(ex, true)).join("")}
        </div>
      `;
    } else {
      prevWrap.classList.add("hidden");
      prevWrap.innerHTML = "";
    }
  }
}

function togglePrevAttemptedLiveTests() {
  const grid = document.getElementById("stu-prev-attempted-grid");
  const btn = document.getElementById("toggle-prev-live-btn");
  if (!grid || !btn) return;
  const count = Number(btn.dataset.count || 0);
  const nowHidden = grid.classList.toggle("hidden");
  window.StudentPrevAttemptedExpanded = !nowHidden;
  btn.innerHTML = nowHidden
    ? `Show Previously Attempted Tests (${count}) &#9662;`
    : `Hide Previously Attempted Tests (${count}) &#9652;`;
}

async function fetchAndRenderStudentHistory() {
  const container = document.getElementById("stu-history-list");
  const data = await apiRequest("GET", "/api/student/attempts");
  const allAttempts = data.attempts || [];
  const inProgress = allAttempts.filter((a) => a.status === "in_progress");
  const submitted = allAttempts.filter((a) => a.status === "submitted");

  if (!allAttempts.length) {
    container.innerHTML = `<div class="muted">You haven't taken any live assessments yet. Open <strong>My Live Tests</strong> to begin!</div>`;
    return;
  }

  const activeBannerHtml = inProgress.length
    ? `<div class="demo-hint mb-12" style="margin-top:0; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <div><strong>Active Live Exam in Progress:</strong> ${escapeHtml(inProgress[0].exam_title)}</div>
        <button class="btn btn-primary btn-sm" onclick="startExamAttempt(${inProgress[0].exam_id}, false)">Resume Active Test</button>
      </div>`
    : "";

  container.innerHTML = `
    ${activeBannerHtml}
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
      <div>
        <h3 style="margin:0">My Live Exam Results &amp; Rankings</h3>
        <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Click any test row to open full question-by-question analysis, marked responses, and solutions.</p>
      </div>
    </div>
    ${
      submitted.length
        ? `<div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Live Test Name</th>
                  <th>Subject / Category</th>
                  <th>Marks</th>
                  <th>Percentage</th>
                  <th>Rank</th>
                  <th>Time Spent</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                ${submitted
                  .map((a) => {
                    const pendingRel = a.results_released === false;
                    return `
                  <tr class="clickable-row" style="cursor:pointer" onclick="viewAttemptResult(${a.id})" title="Click to open detailed analysis">
                    <td>
                      <strong>${escapeHtml(a.exam_title)}</strong>
                      <div class="muted mono" style="font-size:0.74rem; margin-top:2px;">ID: ${escapeHtml(a.exam_code || `OBE-${1000 + a.exam_id}`)}</div>
                    </td>
                    <td>
                      <span class="badge badge-indigo">${escapeHtml(a.subject)}</span>
                      <span class="badge badge-cyan">${escapeHtml(a.exam_target_category || "General")}</span>
                    </td>
                    <td class="mono">${pendingRel ? `<span class="badge badge-amber">Pending Release</span>` : `<strong>${a.total_score}</strong> / ${a.max_score}`}</td>
                    <td class="mono">${pendingRel ? "--" : `${a.percentage}%`}</td>
                    <td class="mono"><strong>${pendingRel ? "--" : a.rank ? `#${a.rank} / ${a.total_candidates}` : "--"}</strong></td>
                    <td class="mono">${formatReadableTime(a.total_time_spent_seconds)}</td>
                    <td>
                      <button class="btn btn-outline btn-sm" type="button" onclick="event.stopPropagation(); viewAttemptResult(${a.id})">${pendingRel ? "View Status" : "Detailed Analysis"}</button>
                    </td>
                  </tr>`;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>`
        : `<div class="muted">No submitted live exam results yet.</div>`
    }
  `;
}

function renderExamCardHtml(ex, isAuthenticatedPortal = false) {
  const isLoggedInNonAdmin = Boolean(window.AppState.user && window.AppState.user.role !== "admin");
  const isPractice = ex.status === "over" || (isLoggedInNonAdmin && ex.effective_student_bucket === "practice");
  const statusBadge =
    ex.status === "over"
      ? `<span class="badge badge-slate">ATTEMPTED • PRACTICE</span>`
      : isLoggedInNonAdmin && ex.effective_student_bucket === "practice"
      ? `<span class="badge badge-indigo">PRACTICE (OTHER CAT.)</span>`
      : `<span class="badge badge-emerald">LIVE • PROCTORED</span>`;

  const secChips = (ex.sections || [])
    .map(
      (s) =>
        `<span class="sec-chip">${escapeHtml(s.title)} (${qTypeLabel(s.question_type)}${
          s.negative_marks > 0 ? `, -${s.negative_marks}` : ", No Neg"
        })</span>`
    )
    .join("");

  const attStat = ex.attempt_status;
  const attLimitTxt = isPractice
    ? "Practice: Unlimited"
    : attStat
    ? `Attempts: ${attStat.used_attempts}/${attStat.max_attempts === 0 ? "∞" : attStat.max_attempts}`
    : `${ex.attempt_count} attempts`;
  const userScoreNote = ex.user_best_attempt
    ? ex.user_best_attempt.results_released === false
      ? `<span class="badge badge-amber">Submitted • Results Pending</span> <span class="muted" style="font-size:0.78rem">${attLimitTxt}</span>`
      : `<span class="badge badge-cyan">Live Best: ${ex.user_best_attempt.total_score}/${ex.user_best_attempt.max_score}</span> <span class="muted" style="font-size:0.78rem">${attLimitTxt}</span>`
    : `<span class="muted" style="font-size:0.8rem">${attLimitTxt}</span>`;

  let actionBtn = "";
  if (!window.AppState.user) {
    actionBtn = `<button class="btn btn-outline btn-sm" onclick="openAuthModal('login', 'gmail')">Sign In to Take</button>`;
  } else if (window.AppState.user.role === "admin") {
    actionBtn = `<button class="btn btn-outline btn-sm" onclick="openAdminExamFromHome(${ex.id})">Edit Exam &amp; Questions</button>`;
  } else if (isPractice) {
    actionBtn = `
      <div style="display:flex; gap:6px; flex-wrap:wrap;">
        ${ex.user_best_attempt ? `<button class="btn btn-ghost btn-sm" onclick="viewAttemptResult(${ex.user_best_attempt.id})">Live Result</button>` : ""}
        <button class="btn btn-outline btn-sm" onclick="startPracticeAttempt(${ex.id})">Practice Now &rarr;</button>
      </div>
    `;
  } else if (ex.status === "live") {
    if (attStat && !attStat.can_start_new && !attStat.has_in_progress) {
      actionBtn = `<button class="btn btn-ghost btn-sm" onclick="openExamBriefing(${ex.id})">Attempted • View Result</button>`;
    } else {
      actionBtn = `<button class="btn btn-primary btn-sm" onclick="openExamBriefing(${ex.id})">Select &amp; Proceed</button>`;
    }
  } else {
    actionBtn = `<button class="btn btn-outline btn-sm" onclick="startPracticeAttempt(${ex.id})">Practice Now &rarr;</button>`;
  }

  return `
    <div class="glass-card exam-card">
      <div>
        <div class="exam-card-top">
          <div class="exam-badges">
            ${statusBadge}
            <span class="badge badge-slate mono">ID: ${escapeHtml(ex.exam_code || `OBE-${1000 + ex.id}`)}</span>
            <span class="badge badge-cyan">${escapeHtml(ex.subject)}</span>
            <span class="badge badge-indigo">${escapeHtml(ex.target_category || "General")}</span>
            <span class="badge badge-amber">${escapeHtml(ex.scope)} • ${escapeHtml(ex.level)}</span>
            ${ex.has_bilingual ? `<span class="badge badge-emerald">Bilingual (EN/HI)</span>` : ""}
          </div>
        </div>
        <h3>${escapeHtml(ex.title)}</h3>
        <p class="exam-desc">${escapeHtml(ex.description || "Objective evaluation test.")}</p>
      </div>

      <div>
        <div class="exam-meta-grid mb-12">
          <div class="exam-meta-item">
            <strong>${ex.section_count}</strong>
            <span>Sections</span>
          </div>
          <div class="exam-meta-item">
            <strong>${ex.total_questions} Qs / ${ex.total_marks} M</strong>
            <span>Marks</span>
          </div>
          <div class="exam-meta-item">
            <strong>${timingModeLabel(ex.timing_mode, ex.total_time_seconds)}</strong>
            <span>Timing</span>
          </div>
        </div>
        <div class="exam-sec-chips">${secChips}</div>
      </div>

      <div class="exam-card-footer">
        ${userScoreNote}
        ${actionBtn}
      </div>
    </div>
  `;
}

async function openExamBriefing(examId) {
  if (!window.AppState.user) {
    openAuthModal("login", "gmail");
    return;
  }
  try {
    const data = await apiRequest("GET", `/api/exams/${examId}`);
    const ex = data.exam;
    const inProg = (ex.my_attempts || []).find((a) => a.status === "in_progress");
    const lastSub = (ex.my_attempts || []).find((a) => a.status === "submitted");
    const attStat = ex.attempt_status || { max_attempts: ex.max_attempts ?? 1, used_attempts: 0, can_start_new: true };
    const limitDisplay = attStat.max_attempts === 0 ? "Unlimited" : `${attStat.used_attempts} / ${attStat.max_attempts}`;

    const sectionsRows = ex.sections
      .map(
        (s, idx) => `
      <tr>
        <td><strong>${idx + 1}. ${escapeHtml(s.title)}</strong></td>
        <td><span class="badge badge-cyan">${qTypeLabel(s.question_type)}</span></td>
        <td class="mono">${s.question_count}</td>
        <td class="mono">+${s.marks_per_question}</td>
        <td class="mono">${s.negative_marks > 0 ? `-${s.negative_marks}` : "0 (None)"}</td>
        <td class="mono">${
          ex.timing_mode === "per_section"
            ? formatReadableTime(s.time_limit_seconds)
            : ex.timing_mode === "unrestricted"
            ? "Unrestricted"
            : "Shared Overall"
        }</td>
        <td class="mono">${s.section_max_marks}</td>
      </tr>
    `
      )
      .join("");

    const html = `
      <div class="mb-20">
        <button class="btn btn-ghost btn-sm" onclick="navigateTo(window.AppState.user.role === 'admin' ? 'admin' : 'student-dashboard')">
          &larr; Back to Quizzes
        </button>
      </div>
      <div class="glass-card mb-20">
        <div class="exam-badges mb-12">
          <span class="badge ${ex.status === "live" ? "badge-emerald" : "badge-slate"}">${ex.status.toUpperCase()}</span>
          <span class="badge badge-cyan">${escapeHtml(ex.subject)}</span>
          <span class="badge badge-indigo">${escapeHtml(ex.scope)}</span>
          <span class="badge badge-amber">${escapeHtml(ex.level)}</span>
        </div>
        <h2 style="margin:0 0 8px">${escapeHtml(ex.title)}</h2>
        <p class="muted">${escapeHtml(ex.description)}</p>

        <div class="kpi-grid mt-16">
          <div class="kpi-card">
            <div class="kpi-label">Total Marks</div>
            <div class="kpi-value">${ex.total_marks}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Total Questions</div>
            <div class="kpi-value">${ex.total_questions}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Timing Mode</div>
            <div class="kpi-value" style="font-size:1.15rem">${timingModeLabel(ex.timing_mode, ex.total_time_seconds)}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Attempts Used / Limit</div>
            <div class="kpi-value" style="font-size:1.2rem">${limitDisplay}</div>
          </div>
        </div>

        <h3 class="mt-24 mb-12">Section Architecture &amp; Marking Scheme</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Section</th>
                <th>Question Type</th>
                <th>Questions</th>
                <th>Correct</th>
                <th>Negative</th>
                <th>Section Timer</th>
                <th>Max Marks</th>
              </tr>
            </thead>
            <tbody>${sectionsRows}</tbody>
          </table>
        </div>

        <div class="demo-hint mt-16">
          <strong>Exam Protocol:</strong>
          ${
            ex.timing_mode === "per_section"
              ? "Each section has its own strict countdown timer. When a section timer expires, your responses are saved and you automatically move to the next section."
              : ex.timing_mode === "overall"
              ? "Sections share a combined countdown timer. Section boundaries are forward-only: once you confirm and move to the next section, you cannot return."
              : "This test has no time limit, but section boundaries are forward-only: once you move to the next section, you cannot return. Your elapsed time is recorded for analytics."
          }
          Questions and options are shuffled uniquely for your attempt.
          <br/><strong>Proctoring Rule:</strong> Switching browser tabs or opening another app is prohibited. First brief switch (&le;15s) issues a final warning; leaving for &gt;15s or switching again auto-submits your test.
        </div>

        <div class="mt-24" style="display:flex; gap:12px; flex-wrap:wrap; align-items:center;">
          ${
            ex.status === "live" && ex.is_live_eligible !== false
              ? inProg
                ? `<button class="btn btn-primary btn-lg" onclick="startExamAttempt(${ex.id}, false)">Resume Active Attempt</button>
                   ${attStat.can_start_new ? `<button class="btn btn-outline btn-lg" onclick="startExamAttempt(${ex.id}, true)">Start Fresh Attempt</button>` : ""}`
                : attStat.can_start_new
                ? `<button class="btn btn-primary btn-lg" onclick="startExamAttempt(${ex.id}, true)">Proceed to Exam &rarr;</button>`
                : `<span class="badge badge-rose">Attempt Limit Reached (${attStat.used_attempts}/${attStat.max_attempts})</span>
                   ${lastSub ? `<button class="btn btn-outline btn-lg" onclick="viewAttemptResult(${lastSub.id})">View Result &amp; Solutions</button>` : ""}`
              : `<button class="btn btn-primary btn-lg" onclick="startPracticeAttempt(${ex.id})">Start Unproctored Practice &rarr;</button>
                 <span class="badge badge-indigo">Unlimited • No Rank Saved</span>`
          }
        </div>
      </div>

      ${
        ex.top_leaderboard?.length
          ? `
        <div class="glass-card">
          <h3 class="mb-12">Current Top Rankings</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Rank</th><th>Candidate</th><th>Category</th><th>Score</th><th>Accuracy</th><th>Time</th></tr></thead>
              <tbody>
                ${ex.top_leaderboard
                  .map(
                    (r) => `
                  <tr>
                    <td class="mono"><strong>#${r.rank}</strong></td>
                    <td>${escapeHtml(r.username)}</td>
                    <td><span class="badge badge-slate">${escapeHtml(r.campus_type)}${r.class_name ? ` • ${escapeHtml(r.class_name)}` : ""}</span></td>
                    <td class="mono">${r.total_score} / ${r.max_score}</td>
                    <td class="mono">${r.accuracy}%</td>
                    <td class="mono">${formatReadableTime(r.total_time_spent_seconds)}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>`
          : ""
      }
    `;
    document.getElementById("exam-briefing-content").innerHTML = html;
    navigateTo("exam-briefing");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function startPracticeAttempt(examId) {
  try {
    stopRunnerTimer();
    const data = await apiRequest("POST", `/api/practice/${examId}/start`, {});
    const exam = data.exam;
    const questionTimes = {};
    const sectionTimes = {};
    exam.sections.forEach((s) => {
      sectionTimes[String(s.id)] = 0;
      s.questions.forEach((q) => {
        questionTimes[String(q.id)] = 0;
      });
    });

    ExamSession = {
      attemptId: null,
      practiceMode: true,
      proctoringEnabled: false,
      questionOrder: data.question_order,
      optionOrder: data.option_order,
      exam,
      answers: {},
      reviewFlags: {},
      questionTimes,
      sectionTimes,
      totalElapsed: 0,
      activeSecIdx: 0,
      activeQIdx: 0,
      activeLanguage: "primary",
      lockedSections: new Set(),
      proctorWarnings: 0,
      frozen: false,
      submitting: false,
      mobilePaletteOpen: false,
    };

    navigateTo("exam-runner");
    renderExamRunner();
    startRunnerTicker();
    showToast("Practice mode started (proctoring disabled, results not stored).", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function startExamAttempt(examId, forceNew = false) {
  try {
    stopRunnerTimer();
    await ensureFullscreenBeforeExam();
    const data = await apiRequest("POST", `/api/exams/${examId}/start`, { force_new: forceNew });
    if (data.auto_submitted && data.result) {
      await exitFullscreenSafely();
      clearLocalDraftBackup(data.attempt_id);
      showToast(data.auto_submitted_reason || "Exam timer expired on server.", "info");
      renderResultReport(data.result);
      navigateTo("result");
      return;
    }
    const exam = data.exam;

    const answers = {};
    const reviewFlags = {};
    const questionTimes = {};
    const sectionTimes = Object.assign({}, data.section_time_spent || {});

    exam.sections.forEach((s) => {
      if (sectionTimes[String(s.id)] === undefined) sectionTimes[String(s.id)] = 0;
      s.questions.forEach((q) => {
        if (q.user_answer !== null && q.user_answer !== undefined) answers[String(q.id)] = q.user_answer;
        if (q.is_marked_for_review) reviewFlags[String(q.id)] = true;
        questionTimes[String(q.id)] = q.time_spent_seconds || 0;
      });
    });

    ExamSession = {
      attemptId: data.attempt_id,
      practiceMode: false,
      proctoringEnabled: true,
      exam,
      answers,
      reviewFlags,
      questionTimes,
      sectionTimes,
      totalElapsed: data.total_time_spent_seconds || 0,
      activeSecIdx: data.current_section_index || 0,
      activeQIdx: data.current_question_index || 0,
      activeLanguage: "primary",
      lockedSections: new Set(),
      proctorWarnings: data.proctor_warnings || 0,
      frozen: Boolean(data.is_frozen),
      freezeReason: data.freeze_reason || "",
      offlineFrozenPending: false,
      pendingSubmit: false,
      pendingSubmitReason: "",
      dirty: false,
      submitting: false,
      mobilePaletteOpen: false,
      syncStatus: navigator.onLine ? "synced" : "offline",
    };

    const localDraft = readLocalDraftBackup(data.attempt_id);
    if (localDraft && (!localDraft.synced || localDraft.pendingSubmit || localDraft.offlineFrozenPending) && !data.is_frozen) {
      let mergedAny = false;
      Object.entries(localDraft.answers || {}).forEach(([qk, val]) => {
        if (val !== null && val !== undefined && val !== "" && !(Array.isArray(val) && val.length === 0)) {
          ExamSession.answers[qk] = val;
          mergedAny = true;
        }
      });
      Object.entries(localDraft.reviewFlags || {}).forEach(([qk, val]) => {
        if (val) ExamSession.reviewFlags[qk] = true;
      });
      Object.entries(localDraft.questionTimes || {}).forEach(([qk, val]) => {
        const localT = Number(val || 0);
        const srvT = Number(ExamSession.questionTimes[qk] || 0);
        if (localT > srvT) ExamSession.questionTimes[qk] = localT;
      });
      Object.entries(localDraft.sectionTimes || {}).forEach(([sk, val]) => {
        const localT = Number(val || 0);
        const srvT = Number(ExamSession.sectionTimes[sk] || 0);
        if (localT > srvT) ExamSession.sectionTimes[sk] = localT;
      });
      if (Number(localDraft.totalElapsed || 0) > ExamSession.totalElapsed) {
        ExamSession.totalElapsed = Number(localDraft.totalElapsed);
      }
      if (Number(localDraft.activeSecIdx || 0) > ExamSession.activeSecIdx) {
        ExamSession.activeSecIdx = Number(localDraft.activeSecIdx);
        ExamSession.activeQIdx = Number(localDraft.activeQIdx || 0);
      } else if (Number(localDraft.activeSecIdx || 0) === ExamSession.activeSecIdx && Number(localDraft.activeQIdx || 0) > ExamSession.activeQIdx) {
        ExamSession.activeQIdx = Number(localDraft.activeQIdx);
      }
      if (Number(localDraft.proctorWarnings || 0) > (ExamSession.proctorWarnings || 0)) {
        ExamSession.proctorWarnings = Number(localDraft.proctorWarnings);
      }
      if (localDraft.frozen && localDraft.offlineFrozenPending) {
        ExamSession.frozen = true;
        ExamSession.offlineFrozenPending = true;
        ExamSession.freezeReason = localDraft.freezeReason || "Tab switching / Unfair means detected";
      }
      if (localDraft.pendingSubmit) {
        ExamSession.pendingSubmit = true;
        ExamSession.pendingSubmitReason = localDraft.pendingSubmitReason || "";
      }
      if (mergedAny) {
        ExamSession.dirty = true;
        ExamSession.syncStatus = "offline";
        showToast("Recovered unsynced local backup from previous session.", "info");
      }
    }
    ensureOfflineSyncListeners();
    saveLocalDraftBackup(ExamSession.syncStatus === "synced" && !ExamSession.dirty);

    // Enforce forward-only section locks on resume
    for (let i = 0; i < ExamSession.activeSecIdx; i++) {
      ExamSession.lockedSections.add(i);
    }
    // If resuming a per_section timed exam, skip already-expired sections
    if (exam.timing_mode === "per_section") {
      for (let i = ExamSession.activeSecIdx; i < exam.sections.length; i++) {
        const s = exam.sections[i];
        const spent = sectionTimes[String(s.id)] || 0;
        if (s.time_limit_seconds > 0 && spent >= s.time_limit_seconds && i < exam.sections.length - 1) {
          ExamSession.lockedSections.add(i);
          ExamSession.activeSecIdx = i + 1;
        } else {
          break;
        }
      }
    }

    navigateTo("exam-runner");
    renderExamRunner();
    if (ExamSession.pendingSubmit) {
      showPendingSubmitOverlay(ExamSession.pendingSubmitReason);
      retryPendingSubmissionNow();
      return;
    }
    if (data.is_frozen || ExamSession.frozen) {
      if (ExamSession.offlineFrozenPending) {
        await syncOfflineFreezeToServer();
      }
      try {
        const live = await apiRequest("GET", `/api/attempts/${data.attempt_id}/status`);
        if (live.status === "submitted") {
          clearLocalDraftBackup(data.attempt_id);
          ExamSession = null;
          await exitFullscreenSafely();
          await viewAttemptResult(data.attempt_id);
          return;
        }
        showFrozenLockScreen(live);
      } catch {
        showFrozenLockScreen({
          attempt_id: data.attempt_id,
          is_frozen: true,
          freeze_reason: ExamSession.freezeReason || "Unfair means detected",
          remaining_seconds: null,
          offline_pending: true,
        });
      }
    } else {
      startRunnerTicker();
      startProctoringListeners();
      if (ExamSession.dirty) {
        saveRunnerProgressSilent();
      }
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

function startRunnerTicker() {
  if (RunnerTimerHandle) {
    clearInterval(RunnerTimerHandle);
    RunnerTimerHandle = null;
  }
  let autoSaveCounter = 0;
  let dirtySaveCounter = 0;

  RunnerTimerHandle = setInterval(async () => {
    if (!ExamSession || ExamSession.submitting || ExamSession.frozen || ExamSession.pendingSubmit) return;
    const exam = ExamSession.exam;
    const sec = exam.sections[ExamSession.activeSecIdx];
    const q = sec?.questions[ExamSession.activeQIdx];

    ExamSession.totalElapsed += 1;
    if (sec) {
      const sk = String(sec.id);
      ExamSession.sectionTimes[sk] = (ExamSession.sectionTimes[sk] || 0) + 1;
    }
    if (q) {
      const qk = String(q.id);
      ExamSession.questionTimes[qk] = (ExamSession.questionTimes[qk] || 0) + 1;
    }

    updateTimerDisplay();
    saveLocalDraftBackup(ExamSession.syncStatus === "synced" && !ExamSession.dirty);

    autoSaveCounter += 1;
    dirtySaveCounter += 1;
    if ((ExamSession.dirty && dirtySaveCounter >= 3) || autoSaveCounter >= 12) {
      autoSaveCounter = 0;
      dirtySaveCounter = 0;
      saveRunnerProgressSilent();
    }

    // Check expiration
    if (exam.timing_mode === "overall" && exam.total_time_seconds > 0) {
      if (ExamSession.totalElapsed >= exam.total_time_seconds) {
        showToast("Time expired! Auto-submitting your exam...", "info");
        await finalizeExamSubmission(true, "Auto-submitted: Exam timer expired");
      }
    } else if (exam.timing_mode === "per_section" && sec && sec.time_limit_seconds > 0) {
      const spentInSec = ExamSession.sectionTimes[String(sec.id)] || 0;
      if (spentInSec >= sec.time_limit_seconds) {
        ExamSession.lockedSections.add(ExamSession.activeSecIdx);
        if (ExamSession.activeSecIdx < exam.sections.length - 1) {
          showToast(`Time up for ${sec.title}. Moving to next section!`, "info");
          ExamSession.activeSecIdx += 1;
          ExamSession.activeQIdx = 0;
          ExamSession.dirty = true;
          await saveRunnerProgressSilent();
          renderExamRunner();
        } else {
          showToast("Final section time expired! Auto-submitting your exam...", "info");
          await finalizeExamSubmission(true, "Auto-submitted: Final section timer expired");
        }
      }
    }
  }, 1000);
}

function updateTimerDisplay() {
  if (!ExamSession) return;
  const exam = ExamSession.exam;
  const sec = exam.sections[ExamSession.activeSecIdx];
  const timerEl = document.getElementById("runner-main-timer");
  const secTimerEl = document.getElementById("runner-sec-timer");
  const qTimeEl = document.getElementById("runner-q-timer");

  if (timerEl) {
    if (exam.timing_mode === "overall" && exam.total_time_seconds > 0) {
      const rem = Math.max(0, exam.total_time_seconds - ExamSession.totalElapsed);
      timerEl.textContent = `Remaining: ${formatDuration(rem)}`;
      timerEl.classList.toggle("warning", rem <= 60);
    } else if (exam.timing_mode === "per_section") {
      const totalAllowed = exam.total_time_seconds || exam.sections.reduce((acc, s) => acc + (s.time_limit_seconds || 0), 0);
      const remAll = Math.max(0, totalAllowed - ExamSession.totalElapsed);
      timerEl.textContent = `Total Rem: ${formatDuration(remAll)}`;
    } else {
      timerEl.textContent = `Elapsed: ${formatDuration(ExamSession.totalElapsed)}`;
    }
  }

  if (secTimerEl && sec) {
    if (exam.timing_mode === "per_section" && sec.time_limit_seconds > 0) {
      const spent = ExamSession.sectionTimes[String(sec.id)] || 0;
      const remSec = Math.max(0, sec.time_limit_seconds - spent);
      secTimerEl.textContent = `Section Rem: ${formatDuration(remSec)}`;
      secTimerEl.classList.toggle("warning", remSec <= 30);
    } else {
      secTimerEl.textContent = `Sec Time: ${formatDuration(ExamSession.sectionTimes[String(sec.id)] || 0)}`;
    }
  }

  if (qTimeEl && sec?.questions[ExamSession.activeQIdx]) {
    const q = sec.questions[ExamSession.activeQIdx];
    qTimeEl.textContent = `Q Time: ${formatDuration(ExamSession.questionTimes[String(q.id)] || 0)}`;
  }
}

async function saveRunnerProgressSilent() {
  if (!ExamSession || ExamSession.practiceMode || !ExamSession.attemptId || ExamSession.submitting || ExamSession.frozen || ExamSession.pendingSubmit) return false;
  saveLocalDraftBackup(false);
  updateRunnerSyncBadge("syncing");
  try {
    const res = await apiRequest("POST", `/api/attempts/${ExamSession.attemptId}/save`, {
      answers: ExamSession.answers,
      review_flags: ExamSession.reviewFlags,
      question_times: ExamSession.questionTimes,
      section_times: ExamSession.sectionTimes,
      total_time_spent_seconds: ExamSession.totalElapsed,
      proctor_warnings: ExamSession.proctorWarnings || 0,
      current_section_index: ExamSession.activeSecIdx || 0,
      current_question_index: ExamSession.activeQIdx || 0,
    });
    ExamSession.dirty = false;
    if (res && typeof res.total_time_spent_seconds === "number" && res.total_time_spent_seconds > ExamSession.totalElapsed) {
      ExamSession.totalElapsed = res.total_time_spent_seconds;
      updateTimerDisplay();
    }
    if (res && res.server_time_expired) {
      showToast("Server exam timer expired — submitting your answers...", "info");
      await finalizeExamSubmission(true, "Auto-submitted: Server exam timer expired");
      return true;
    }
    saveLocalDraftBackup(true);
    updateRunnerSyncBadge("synced");
    return true;
  } catch (err) {
    if (err && err.status === 403 && /frozen/i.test(err.message || "")) {
      try {
        const live = await apiRequest("GET", `/api/attempts/${ExamSession.attemptId}/status`, null, { silent: true });
        if (live.status === "submitted") {
          const finId = ExamSession.attemptId;
          clearLocalDraftBackup(finId);
          ExamSession = null;
          stopRunnerTimer();
          await exitFullscreenSafely();
          await viewAttemptResult(finId);
          return false;
        }
        if (live.is_frozen) {
          ExamSession.frozen = true;
          ExamSession.freezeReason = live.freeze_reason || "Frozen by Administrator";
          if (RunnerTimerHandle) {
            clearInterval(RunnerTimerHandle);
            RunnerTimerHandle = null;
          }
          stopProctoringListeners();
          saveLocalDraftBackup(true);
          showFrozenLockScreen(live);
          return false;
        }
      } catch {
        // Fallback to offline status below
      }
    }
    saveLocalDraftBackup(false);
    updateRunnerSyncBadge("offline");
    return false;
  }
}

function switchRunnerLanguage(lang) {
  if (!ExamSession) return;
  ExamSession.activeLanguage = lang === "alt" ? "alt" : "primary";
  renderExamRunner();
}

function toggleMobilePalette() {
  if (!ExamSession) return;
  ExamSession.mobilePaletteOpen = !ExamSession.mobilePaletteOpen;
  const panel = document.getElementById("runner-palette-panel");
  if (panel) {
    panel.classList.toggle("mobile-collapsed", !ExamSession.mobilePaletteOpen);
  }
}

function renderExamRunner() {
  if (!ExamSession) return;
  const exam = ExamSession.exam;
  const sec = exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  const qk = String(q.id);
  const currentAns = ExamSession.answers[qk];
  const isReviewed = Boolean(ExamSession.reviewFlags[qk]);
  const hasAlt = Boolean(q.has_alt_language);
  const useAlt = hasAlt && ExamSession.activeLanguage === "alt";
  const displayPrompt = (useAlt && q.prompt_alt) ? q.prompt_alt : q.prompt;
  const altLangLabel = q.secondary_language || "Hindi";

  const secTabsHtml = exam.sections
    .map((s, idx) => {
      const isLocked =
        ExamSession.lockedSections.has(idx) ||
        idx < ExamSession.activeSecIdx ||
        (exam.timing_mode === "per_section" && idx !== ExamSession.activeSecIdx);
      const isActive = idx === ExamSession.activeSecIdx;
      const lockMark = isLocked && idx < ExamSession.activeSecIdx ? " (Locked)" : "";
      return `
        <button class="sec-pill ${isActive ? "active" : ""} ${isLocked && !isActive ? "locked" : ""}"
                onclick="switchRunnerSection(${idx})" ${isLocked && !isActive ? "disabled aria-disabled=\"true\"" : ""}>
          ${idx + 1}. ${escapeHtml(s.title)}${lockMark}
        </button>
      `;
    })
    .join("");

  let inputHtml = "";
  if (q.question_type === "single_choice" || q.question_type === "true_false") {
    inputHtml = `<div class="option-list">
      ${q.options
        .map((opt, idx) => {
          const isSelected = String(currentAns || "") === String(opt.id);
          const displayKey = q.question_type === "true_false" ? (opt.id === "True" ? "T" : "F") : String.fromCharCode(65 + idx);
          const optText = (useAlt && opt.text_alt) ? opt.text_alt : opt.text;
          return `
            <div class="option-item ${isSelected ? "selected" : ""}" onclick="selectSingleOptionByIdx(${idx})">
              <div class="option-key">${displayKey}</div>
              <div>${renderRichInline(optText)}</div>
            </div>
          `;
        })
        .join("")}
    </div>`;
  } else if (q.question_type === "multi_choice") {
    const selectedSet = new Set(Array.isArray(currentAns) ? currentAns.map(String) : []);
    inputHtml = `<p class="muted mb-12" style="font-size:0.84rem">Select ALL correct options (Partial credit: +1/4th mark per correct option if no wrong option selected; negative mark if any wrong option selected):</p>
    <div class="option-list">
      ${q.options
        .map((opt, idx) => {
          const isSelected = selectedSet.has(String(opt.id));
          const displayKey = String.fromCharCode(65 + idx);
          const optText = (useAlt && opt.text_alt) ? opt.text_alt : opt.text;
          return `
            <div class="option-item ${isSelected ? "selected" : ""}" onclick="toggleMultiOptionByIdx(${idx})">
              <div class="option-key">${isSelected ? "&#10003;" : displayKey}</div>
              <div>${renderRichInline(optText)}</div>
            </div>
          `;
        })
        .join("")}
    </div>`;
  } else if (q.question_type === "numerical") {
    inputHtml = `
      <div class="form-group" style="max-width:340px">
        <label>Enter Numerical Answer</label>
        <input type="number" step="any" class="input-ctrl w-full mono" id="runner-text-input"
               value="${currentAns !== undefined && currentAns !== null ? escapeHtml(currentAns) : ""}"
               placeholder="e.g. 42.5" oninput="setTextAnswer(this.value)" />
      </div>
    `;
  } else if (q.question_type === "one_word") {
    inputHtml = `
      <div class="form-group" style="max-width:420px">
        <label>Enter One-Word Answer (case-insensitive)</label>
        <input type="text" class="input-ctrl w-full" id="runner-text-input"
               value="${currentAns !== undefined && currentAns !== null ? escapeHtml(currentAns) : ""}"
               placeholder="Type single word..." oninput="setTextAnswer(this.value)" />
      </div>
    `;
  }

  const paletteHtml = sec.questions
    .map((sq, idx) => {
      const sqk = String(sq.id);
      const ans = ExamSession.answers[sqk];
      const hasAns = ans !== undefined && ans !== null && ans !== "" && !(Array.isArray(ans) && ans.length === 0);
      const rev = Boolean(ExamSession.reviewFlags[sqk]);
      const cls = [
        "pal-btn",
        hasAns ? "answered" : "",
        rev ? "review" : "",
        idx === ExamSession.activeQIdx ? "current" : "",
      ].join(" ");
      return `<button class="${cls}" onclick="jumpToQuestion(${idx})">${idx + 1}</button>`;
    })
    .join("");

  const isLastInSection = ExamSession.activeQIdx === sec.questions.length - 1;
  const isLastSection = ExamSession.activeSecIdx === exam.sections.length - 1;

  const pw = ExamSession.proctorWarnings || 0;
  const proctorBadgeHtml = ExamSession.practiceMode
    ? `<span class="badge badge-indigo" id="runner-proctor-badge">Practice Mode (No Proctoring)</span>`
    : pw > 0
    ? `<span class="badge badge-rose" id="runner-proctor-badge">Proctor Warning: ${pw}/1 (Final)</span>`
    : `<span class="badge badge-emerald" id="runner-proctor-badge">Proctoring Active</span>`;
  const syncStatus = ExamSession.syncStatus || (navigator.onLine ? "synced" : "offline");
  const syncBadgeHtml = ExamSession.practiceMode
    ? `<span class="badge badge-indigo" id="runner-sync-badge">Practice Local</span>`
    : syncStatus === "offline"
    ? `<span class="badge badge-amber" id="runner-sync-badge">${navigator.onLine ? "Saved Locally • Sync Pending" : "Offline • Backed Up Locally"}</span>`
    : syncStatus === "syncing"
    ? `<span class="badge badge-cyan" id="runner-sync-badge">Syncing...</span>`
    : `<span class="badge badge-emerald" id="runner-sync-badge">Cloud Synced</span>`;

  const answeredInSec = sec.questions.filter((sq) => {
    const a = ExamSession.answers[String(sq.id)];
    return a !== undefined && a !== null && a !== "" && !(Array.isArray(a) && a.length === 0);
  }).length;
  const paletteCollapsedCls = ExamSession.mobilePaletteOpen ? "" : "mobile-collapsed";

  document.getElementById("exam-runner-content").innerHTML = `
    <div class="runner-topbar">
      <div>
        <div class="eyebrow">${escapeHtml(exam.subject)} • ${escapeHtml(exam.level)} ${proctorBadgeHtml} ${syncBadgeHtml}</div>
        <strong style="font-size:1.05rem">${escapeHtml(exam.title)}</strong>
      </div>
      <div class="timer-box">
        <div class="timer-pill" id="runner-sec-timer">--:--</div>
        <div class="timer-pill" id="runner-main-timer">--:--</div>
        <button class="btn btn-outline btn-sm mobile-palette-toggle" type="button" onclick="toggleMobilePalette()">
          Palette (${answeredInSec}/${sec.questions.length})
        </button>
        <button class="btn btn-primary btn-sm" onclick="confirmAndSubmitExam()">Submit Exam</button>
      </div>
    </div>

    <div class="section-bar">${secTabsHtml}</div>

    <div class="runner-layout">
      <div class="glass-card question-stage">
        <div>
          <div class="q-header">
            <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
              <span class="badge badge-cyan">Question ${ExamSession.activeQIdx + 1} of ${sec.questions.length}</span>
              <span class="badge badge-indigo">${qTypeLabel(q.question_type)}</span>
              <span class="badge badge-emerald">+${q.effective_marks} Marks</span>
              <span class="badge badge-rose">${q.effective_negative_marks > 0 ? `-${q.effective_negative_marks} Neg` : "No Negative"}</span>
            </div>
            <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
              ${
                hasAlt
                  ? `<div class="lang-switch" id="runner-lang-switch" title="Switch Question Language">
                      <button type="button" class="lang-btn ${!useAlt ? "active" : ""}" onclick="switchRunnerLanguage('primary')">English</button>
                      <button type="button" class="lang-btn ${useAlt ? "active" : ""}" onclick="switchRunnerLanguage('alt')">${escapeHtml(altLangLabel)}</button>
                    </div>`
                  : ""
              }
              <span class="mono muted" id="runner-q-timer" style="font-size:0.84rem">Q Time: 00:00</span>
            </div>
          </div>

          <div class="q-prompt">${renderRichContent(displayPrompt, q.image_url || "")}</div>
          ${inputHtml}
        </div>

        <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; padding-top:16px; border-top:1px solid var(--border-subtle)">
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button class="btn btn-ghost btn-sm" onclick="toggleReviewFlag()">
              ${isReviewed ? "Unmark Review" : "Mark for Review"}
            </button>
            <button class="btn btn-ghost btn-sm" onclick="clearCurrentAnswer()">Clear Response</button>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button class="btn btn-ghost" onclick="prevQuestion()" ${ExamSession.activeQIdx === 0 ? "disabled" : ""}>&larr; Previous</button>
            ${
              !isLastInSection
                ? `<button class="btn btn-primary" onclick="nextQuestion()">Save &amp; Next &rarr;</button>`
                : !isLastSection
                ? `<button class="btn btn-outline" onclick="advanceNextSection()">Next Section &rarr;</button>`
                : `<button class="btn btn-primary" onclick="confirmAndSubmitExam()">Finish &amp; Submit</button>`
            }
          </div>
        </div>
      </div>

      <div class="glass-card runner-palette-panel ${paletteCollapsedCls}" id="runner-palette-panel">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:4px;">
          <h3 style="margin:0; font-size:1rem">${escapeHtml(sec.title)}</h3>
          <button class="btn btn-ghost btn-sm mobile-palette-toggle" type="button" onclick="toggleMobilePalette()">Hide</button>
        </div>
        <p class="muted" style="font-size:0.78rem; margin:0 0 10px">${escapeHtml(sec.description || "Question Navigator")}</p>
        <div class="palette-grid">${paletteHtml}</div>
        <div style="display:flex; flex-direction:column; gap:6px; font-size:0.78rem; color:var(--text-secondary); margin-top:12px;">
          <div><span class="badge badge-emerald">Green</span> Answered</div>
          <div><span class="badge badge-amber">Amber</span> Marked for Review</div>
          <div><span class="badge badge-cyan">Cyan Border</span> Current Question</div>
        </div>
      </div>
    </div>
  `;

  updateTimerDisplay();
}

function selectSingleOptionByIdx(optIdx) {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  const opt = q?.options?.[optIdx];
  if (!opt) return;
  ExamSession.answers[String(q.id)] = opt.id;
  ExamSession.dirty = true;
  saveLocalDraftBackup(false);
  updateRunnerSyncBadge("offline");
  renderExamRunner();
}

function toggleMultiOptionByIdx(optIdx) {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  const opt = q?.options?.[optIdx];
  if (!opt) return;
  const optId = opt.id;
  const qk = String(q.id);
  const cur = Array.isArray(ExamSession.answers[qk]) ? [...ExamSession.answers[qk]] : [];
  const idx = cur.indexOf(optId);
  if (idx >= 0) cur.splice(idx, 1);
  else cur.push(optId);
  ExamSession.answers[qk] = cur;
  ExamSession.dirty = true;
  saveLocalDraftBackup(false);
  updateRunnerSyncBadge("offline");
  renderExamRunner();
}

function setTextAnswer(val) {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  ExamSession.answers[String(q.id)] = val;
  ExamSession.dirty = true;
  saveLocalDraftBackup(false);
  updateRunnerSyncBadge("offline");
}

function clearCurrentAnswer() {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  delete ExamSession.answers[String(q.id)];
  ExamSession.dirty = true;
  saveLocalDraftBackup(false);
  updateRunnerSyncBadge("offline");
  renderExamRunner();
}

function toggleReviewFlag() {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const q = sec.questions[ExamSession.activeQIdx];
  const qk = String(q.id);
  ExamSession.reviewFlags[qk] = !ExamSession.reviewFlags[qk];
  ExamSession.dirty = true;
  saveLocalDraftBackup(false);
  renderExamRunner();
}

function jumpToQuestion(idx) {
  ExamSession.activeQIdx = idx;
  ExamSession.dirty = true;
  saveRunnerProgressSilent();
  renderExamRunner();
}

function prevQuestion() {
  if (ExamSession.activeQIdx > 0) {
    ExamSession.activeQIdx -= 1;
    ExamSession.dirty = true;
    saveRunnerProgressSilent();
    renderExamRunner();
  }
}

function nextQuestion() {
  const sec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  if (ExamSession.activeQIdx < sec.questions.length - 1) {
    ExamSession.activeQIdx += 1;
    ExamSession.dirty = true;
    saveRunnerProgressSilent();
    renderExamRunner();
  }
}

async function switchRunnerSection(idx) {
  if (!ExamSession || ExamSession.submitting) return;
  if (ExamSession.exam.timing_mode === "per_section") {
    showToast("Per-section timed exams advance strictly in order.", "info");
    return;
  }
  if (idx === ExamSession.activeSecIdx) return;
  if (idx < ExamSession.activeSecIdx || ExamSession.lockedSections.has(idx)) {
    showToast("Previous sections are locked. You cannot return after leaving a section.", "error");
    return;
  }

  const curSec = ExamSession.exam.sections[ExamSession.activeSecIdx];
  const nextSec = ExamSession.exam.sections[idx];
  if (!nextSec) return;
  const secAnsCount = (curSec?.questions || []).filter((sq) => {
    const a = ExamSession.answers[String(sq.id)];
    return a !== undefined && a !== null && a !== "" && !(Array.isArray(a) && a.length === 0);
  }).length;

  const confirmed = await showConfirmDialog({
    title: `Proceed to Section ${idx + 1}?`,
    message: `You have answered ${secAnsCount} of ${(curSec?.questions || []).length} questions in "${curSec?.title}". Once you move to "${nextSec.title}", previous sections will be locked and you cannot return.`,
    confirmText: "Proceed Forward",
    cancelText: "Stay in Current Section",
  });
  if (!confirmed) return;

  for (let i = ExamSession.activeSecIdx; i < idx; i++) {
    ExamSession.lockedSections.add(i);
  }
  ExamSession.activeSecIdx = idx;
  ExamSession.activeQIdx = 0;
  saveRunnerProgressSilent();
  renderExamRunner();
}

async function advanceNextSection() {
  if (!ExamSession || ExamSession.submitting) return;
  if (ExamSession.activeSecIdx < ExamSession.exam.sections.length - 1) {
    const curSec = ExamSession.exam.sections[ExamSession.activeSecIdx];
    const nextSec = ExamSession.exam.sections[ExamSession.activeSecIdx + 1];
    const secAnsCount = (curSec?.questions || []).filter((sq) => {
      const a = ExamSession.answers[String(sq.id)];
      return a !== undefined && a !== null && a !== "" && !(Array.isArray(a) && a.length === 0);
    }).length;

    const confirmed = await showConfirmDialog({
      title: "Proceed to Next Section?",
      message: `You have answered ${secAnsCount} of ${(curSec?.questions || []).length} questions in "${curSec?.title}". Once you move to "${nextSec?.title}", you cannot return to this section.`,
      confirmText: "Proceed to Next Section",
      cancelText: "Stay in Section",
    });
    if (!confirmed) return;

    ExamSession.lockedSections.add(ExamSession.activeSecIdx);
    ExamSession.activeSecIdx += 1;
    ExamSession.activeQIdx = 0;
    saveRunnerProgressSilent();
    renderExamRunner();
  }
}

async function confirmAndSubmitExam() {
  if (!ExamSession) return;
  const totalQs = ExamSession.exam.total_questions;
  const answeredCnt = Object.values(ExamSession.answers).filter(
    (v) => v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && v.length === 0)
  ).length;
  const confirmed = await showConfirmDialog({
    title: "Submit Examination?",
    message: `You have answered ${answeredCnt} of ${totalQs} questions. Once submitted, your attempt will be graded and locked.`,
    confirmText: "Submit Exam Now",
    cancelText: "Review Answers",
  });
  if (!confirmed) return;
  finalizeExamSubmission(false);
}

function showPendingSubmitOverlay(autoReason = "") {
  stopPendingSubmitOverlay();
  const overlay = document.getElementById("pending-submit-overlay");
  const titleEl = document.getElementById("pending-submit-title");
  const msgEl = document.getElementById("pending-submit-msg");
  const statEl = document.getElementById("pending-submit-status");
  if (!overlay) return;
  if (titleEl) {
    titleEl.textContent = autoReason ? "Time Expired — Exam Locked Offline" : "Submission Queued — Waiting for Network";
  }
  if (msgEl) {
    msgEl.textContent =
      "Your responses and exact timings are locked against changes and securely stored on this device. We will finalize your submission automatically as soon as connectivity returns.";
  }
  if (statEl) {
    statEl.textContent = navigator.onLine ? "Retrying connection every 3s..." : "Offline — Waiting for connection...";
  }
  overlay.classList.remove("hidden");

  PendingSubmitRetryHandle = setInterval(() => {
    if (!ExamSession || !ExamSession.pendingSubmit) {
      stopPendingSubmitOverlay();
      return;
    }
    if (statEl) {
      statEl.textContent = navigator.onLine ? "Retrying submission now..." : "Offline — Waiting for connection...";
    }
    if (navigator.onLine) {
      retryPendingSubmissionNow(true);
    }
  }, 3000);
}

async function retryPendingSubmissionNow(silent = false) {
  if (!ExamSession || !ExamSession.pendingSubmit || ExamSession.submitting) return;
  ExamSession.submitting = true;
  const submittedId = ExamSession.attemptId;
  const payload = {
    answers: ExamSession.answers,
    review_flags: ExamSession.reviewFlags,
    question_times: ExamSession.questionTimes,
    section_times: ExamSession.sectionTimes,
    total_time_spent_seconds: ExamSession.totalElapsed,
    proctor_warnings: ExamSession.proctorWarnings || 0,
    auto_submitted_reason: ExamSession.pendingSubmitReason || "",
  };
  try {
    const result = await apiRequest("POST", `/api/attempts/${submittedId}/submit`, payload, { silent });
    clearLocalDraftBackup(submittedId);
    ExamSession = null;
    stopPendingSubmitOverlay();
    showToast("Queued exam submitted successfully!", "success");
    renderResultReport(result);
    navigateTo("result");
  } catch (err) {
    if (ExamSession) ExamSession.submitting = false;
    const statEl = document.getElementById("pending-submit-status");
    if (statEl) {
      statEl.textContent = navigator.onLine ? `Server unreachable (${err.message || "retrying..."})` : "Offline — Waiting for connection...";
    }
    if (!silent) {
      showToast("Still unable to reach server. Answers remain locked & safe locally.", "info");
    }
  }
}

async function finalizeExamSubmission(auto = false, autoReason = "") {
  if (!ExamSession || ExamSession.submitting) return;
  ExamSession.submitting = true;
  const pw = ExamSession.proctorWarnings || 0;
  const isPractice = Boolean(ExamSession.practiceMode);
  stopRunnerTimer();
  await exitFullscreenSafely();

  const payload = isPractice
    ? {
        answers: ExamSession.answers,
        question_times: ExamSession.questionTimes,
        section_times: ExamSession.sectionTimes,
        total_time_spent_seconds: ExamSession.totalElapsed,
        question_order: ExamSession.questionOrder,
        option_order: ExamSession.optionOrder,
      }
    : {
        answers: ExamSession.answers,
        review_flags: ExamSession.reviewFlags,
        question_times: ExamSession.questionTimes,
        section_times: ExamSession.sectionTimes,
        total_time_spent_seconds: ExamSession.totalElapsed,
        proctor_warnings: pw,
        auto_submitted_reason: autoReason || "",
      };

  try {
    let result;
    if (isPractice) {
      result = await apiRequest("POST", `/api/practice/${ExamSession.exam.id}/evaluate`, payload);
      ExamSession = null;
      showToast("Practice session evaluated (not saved to DB).", "success");
    } else {
      const submittedId = ExamSession.attemptId;
      result = await apiRequest("POST", `/api/attempts/${submittedId}/submit`, payload);
      clearLocalDraftBackup(submittedId);
      ExamSession = null;
      if (result.results_released === false) {
        showToast("Test submitted! Waiting for results to be declared.", "success");
      } else if (!auto) {
        showToast("Exam submitted & evaluated!", "success");
      } else if (autoReason) {
        showToast(autoReason, "error");
      }
    }
    renderResultReport(result);
    navigateTo("result");
  } catch (err) {
    if (isPractice) {
      if (ExamSession) {
        ExamSession.submitting = false;
        startRunnerTicker();
      }
      showToast(err.message || "Evaluation failed. Please retry.", "error");
      return;
    }

    if (err && err.status && err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429) {
      if (ExamSession) ExamSession.submitting = false;
      showToast(err.message || "Unable to submit exam.", "error");
      return;
    }

    if (ExamSession) {
      ExamSession.submitting = false;
      ExamSession.pendingSubmit = true;
      ExamSession.pendingSubmitReason = autoReason || "";
      saveLocalDraftBackup(false);
      savePendingSubmissionEntry({
        attemptId: ExamSession.attemptId,
        userId: window.AppState.user?.id || null,
        payload,
        createdAt: Date.now(),
      });
      showPendingSubmitOverlay(autoReason);
    }
    showToast("Network unavailable — exam locked & queued for automatic submission.", "info");
  }
}

async function viewAttemptResult(attemptId) {
  try {
    const result = await apiRequest("GET", `/api/attempts/${attemptId}/result`);
    renderResultReport(result);
    navigateTo("result");
  } catch (err) {
    showToast(err.message, "error");
  }
}

let LastResultData = null;

function _stopPendingReleaseCountdown() {
  if (PendingReleaseCountdownHandle) {
    clearInterval(PendingReleaseCountdownHandle);
    PendingReleaseCountdownHandle = null;
  }
}

function switchResultTab(tabName) {
  LastResultTab = tabName || "overview";
  document.querySelectorAll("#result-tabs [data-res-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.resTab === LastResultTab);
  });
  document.querySelectorAll(".result-tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `result-panel-${LastResultTab}`);
  });
}

function renderResultReport(res) {
  _stopPendingReleaseCountdown();
  LastResultData = res;
  const backTarget = window.AppState.user?.role === "admin" ? "admin" : "student-dashboard";

  if (res.results_released === false) {
    const relMode = res.result_release_mode || "manual";
    const relAt = res.result_release_at || "";
    const relDateLabel = relAt ? new Date(relAt).toLocaleString() : "";
    document.getElementById("result-content").innerHTML = `
      <div class="mb-20" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <button class="btn btn-ghost btn-sm" onclick="navigateTo('${backTarget}')">&larr; Back to Dashboard</button>
        <span class="badge badge-amber">SUBMITTED • AWAITING RESULT DECLARATION</span>
      </div>

      <div class="glass-card" style="max-width:760px; margin:0 auto; text-align:center; padding:32px 24px;">
        <div class="badge badge-emerald" style="margin-bottom:12px;">TEST OVER • FINALLY SUBMITTED</div>
        <h2 style="margin:0 0 8px;">${escapeHtml(res.exam_title)}</h2>
        <p class="muted" style="margin:0 0 22px;">
          Your answers have been securely recorded. Scores, rankings, and the official answer key are currently held until results are declared for all participants.
        </p>

        <div class="kpi-grid" style="text-align:left; margin-bottom:20px;">
          <div class="kpi-card">
            <div class="kpi-label">Questions Attempted</div>
            <div class="kpi-value" style="color:var(--cyan)">${res.attempted_count ?? 0} <span style="font-size:1rem;color:var(--text-muted)">/ ${res.total_questions ?? 0}</span></div>
            <div class="kpi-sub">${res.unattempted_count ?? 0} Skipped</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Time Spent</div>
            <div class="kpi-value">${formatReadableTime(res.total_time_spent_seconds || 0)}</div>
            <div class="kpi-sub">Submitted ${res.submitted_at ? new Date(res.submitted_at).toLocaleTimeString() : "just now"}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Release Status</div>
            <div class="kpi-value" style="font-size:1.15rem; color:var(--amber);" id="pending-release-countdown">
              ${relMode === "scheduled" && relAt ? "Scheduled" : "Pending Admin Approval"}
            </div>
            <div class="kpi-sub">${relMode === "scheduled" && relDateLabel ? `Opens: ${escapeHtml(relDateLabel)}` : "You'll be notified via the top bell icon"}</div>
          </div>
        </div>

        ${
          res.auto_submitted_reason
            ? `<div class="demo-hint mb-12" style="text-align:left;"><strong>Submission Note:</strong> ${escapeHtml(res.auto_submitted_reason)}</div>`
            : ""
        }

        <div style="display:flex; gap:10px; justify-content:center; flex-wrap:wrap; margin-top:14px;">
          <button class="btn btn-primary" type="button" onclick="viewAttemptResult(${res.attempt_id})">Check Release Status</button>
          <button class="btn btn-outline" type="button" onclick="navigateTo('${backTarget}')">Return to Dashboard</button>
        </div>
      </div>
    `;

    if (relMode === "scheduled" && relAt) {
      const targetMs = Date.parse(relAt);
      const clockOffset = res.server_now ? Date.parse(res.server_now) - Date.now() : 0;
      const updateRelCd = () => {
        const cdEl = document.getElementById("pending-release-countdown");
        if (!cdEl) {
          _stopPendingReleaseCountdown();
          return;
        }
        const remSec = Math.max(0, Math.ceil((targetMs - (Date.now() + clockOffset)) / 1000));
        if (remSec <= 0) {
          _stopPendingReleaseCountdown();
          cdEl.textContent = "Releasing now...";
          viewAttemptResult(res.attempt_id);
          return;
        }
        cdEl.textContent = `In ${formatDuration(remSec)}`;
      };
      updateRelCd();
      PendingReleaseCountdownHandle = setInterval(updateRelCd, 1000);
    }
    return;
  }

  const isPractice = Boolean(res.is_practice);
  const s = res.summary;
  const rk = res.ranking || {};
  const pc = res.peer_comparison || {};
  const tu = res.time_utilization;

  const maxScoreRef = isPractice ? Math.max(s.max_score, 1) : Math.max(s.max_score, pc.topper_score || 0, 1);
  const yourPctBar = Math.max(0, Math.min(100, ((isPractice ? s.total_score : pc.your_score) / maxScoreRef) * 100));
  const avgPctBar = isPractice ? 0 : Math.max(0, Math.min(100, ((pc.avg_score || 0) / maxScoreRef) * 100));
  const topPctBar = isPractice ? 0 : Math.max(0, Math.min(100, ((pc.topper_score || 0) / maxScoreRef) * 100));

  const totalT = Math.max(1, tu.time_on_correct_seconds + tu.time_on_incorrect_seconds + tu.time_on_unattempted_seconds);
  const pctTCorr = Math.round((tu.time_on_correct_seconds / totalT) * 100);
  const pctTIncorr = Math.round((tu.time_on_incorrect_seconds / totalT) * 100);
  const pctTUnatt = Math.max(0, 100 - pctTCorr - pctTIncorr);

  const secComparisonRows = tu.sections
    .map(
      (sec) => `
    <tr>
      <td><strong>${escapeHtml(sec.title)}</strong><div class="muted" style="font-size:0.75rem">${qTypeLabel(sec.question_type)}</div></td>
      <td class="mono">${sec.score} / ${sec.max_marks}</td>
      ${isPractice ? "" : `<td class="mono">${sec.peer_avg_score}</td>`}
      <td class="mono">${sec.accuracy}%</td>
      <td class="mono">${sec.correct}C / ${sec.incorrect}W / ${sec.unattempted}U</td>
      <td class="mono">${formatReadableTime(sec.time_spent_seconds)}</td>
      ${isPractice ? "" : `<td class="mono">${formatReadableTime(sec.peer_avg_time_seconds)}</td>`}
    </tr>
  `
    )
    .join("");

  const leaderboardRows = !isPractice && res.leaderboard
    ? res.leaderboard
        .map(
          (row) => `
        <tr class="${row.user_id === res.user.id ? "highlight-row" : ""}">
          <td class="mono"><strong>#${row.rank}</strong></td>
          <td>
            ${escapeHtml(row.username)}
            ${row.user_id === res.user.id ? `<span class="badge badge-cyan">YOU</span>` : ""}
          </td>
          <td><span class="badge badge-slate">${escapeHtml(row.campus_type)}${row.class_name ? ` • ${escapeHtml(row.class_name)}` : ""}</span></td>
          <td class="mono"><strong>${row.total_score}</strong> / ${row.max_score}</td>
          <td class="mono">${row.percentage}%</td>
          <td class="mono">${row.accuracy}%</td>
          <td class="mono">${formatReadableTime(row.total_time_spent_seconds)}</td>
        </tr>
      `
        )
        .join("")
    : "";

  LastSolutionFilter = "all";
  LastSolutionSectionFilter = "all";
  LastResultTab = "overview";
  const flaggedCount = (res.solutions || []).filter((sol) => sol.is_marked_for_review).length;
  const secFilterHtml =
    tu.sections && tu.sections.length > 1
      ? `<select id="sol-filter-section" class="input-ctrl" onchange="setSolutionSectionFilter(this.value)" aria-label="Filter by section">
          <option value="all">All Sections</option>
          ${tu.sections.map((sec) => `<option value="${sec.section_id}">${escapeHtml(sec.title)}</option>`).join("")}
        </select>`
      : "";

  document.getElementById("result-content").innerHTML = `
    <div class="mb-20 print-hidden" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
      <button class="btn btn-ghost btn-sm" onclick="navigateTo('${backTarget}')">&larr; Back to Dashboard</button>
      <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
        ${isPractice ? `<span class="badge badge-indigo">PRACTICE SESSION • UNRANKED • NOT SAVED TO DB</span>` : ""}
        <span class="badge badge-slate mono">ID: ${escapeHtml(res.exam_code || `OBE-${1000 + res.exam_id}`)}</span>
        <span class="badge badge-indigo">${escapeHtml(res.exam_subject)} • ${escapeHtml(res.exam_target_category || "General")} • ${escapeHtml(res.exam_scope)} • ${escapeHtml(res.exam_level)}</span>
        <button class="btn btn-outline btn-sm" id="btn-generate-certificate" type="button" onclick="generateCertificate()">Generate Certificate</button>
      </div>
    </div>

    <div class="glass-card mb-20">
      <span class="eyebrow">${isPractice ? "PRACTICE SELF-EVALUATION REPORT" : "EVALUATION SCORECARD"}</span>
      <h2 style="margin:0 0 6px">${escapeHtml(res.exam_title)}</h2>
      <p class="muted" style="margin:0 0 18px">Candidate: <strong>${escapeHtml(res.user.username)}</strong> (${escapeHtml(res.user.campus_type)})</p>
      ${
        isPractice
          ? `<div class="demo-hint mb-12" style="margin-top:0;"><strong>Practice Mode:</strong> Unlimited practice attempts allowed. This score is ephemeral — it is <strong>not saved</strong> to the database and <strong>no rank</strong> is generated.</div>`
          : ""
      }
      ${
        !isPractice && s.auto_submitted_reason
          ? `<div class="demo-hint mb-12" style="border-color:rgba(244,63,94,0.55); color:#fecdd3;"><strong>Auto-Submitted:</strong> ${escapeHtml(s.auto_submitted_reason)}</div>`
          : ""
      }

      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Total Marks</div>
          <div class="kpi-value" style="color:var(--cyan)">${s.total_score} <span style="font-size:1rem;color:var(--text-muted)">/ ${s.max_score}</span></div>
          <div class="kpi-sub">${s.percentage}% • +${s.positive_marks} / -${s.negative_deducted}</div>
        </div>
        ${
          isPractice
            ? `<div class="kpi-card">
                <div class="kpi-label">Session Mode</div>
                <div class="kpi-value" style="color:var(--indigo); font-size:1.2rem;">Practice Only</div>
                <div class="kpi-sub">No Rank Generated • Not Stored</div>
              </div>`
            : `<div class="kpi-card">
                <div class="kpi-label">Cohort Rank</div>
                <div class="kpi-value" style="color:var(--indigo)">#${rk.attempt_rank} <span style="font-size:1rem;color:var(--text-muted)">of ${rk.total_attempts}</span></div>
                <div class="kpi-sub">Percentile: ${rk.percentile}%ile (Leaderboard #${rk.user_leaderboard_rank}/${rk.total_candidates})</div>
              </div>`
        }
        <div class="kpi-card">
          <div class="kpi-label">Accuracy</div>
          <div class="kpi-value" style="color:var(--emerald)">${s.accuracy}%</div>
          <div class="kpi-sub">${s.correct_count} Correct • ${s.incorrect_count} Wrong • ${s.unattempted_count} Skipped</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Time Utilized</div>
          <div class="kpi-value">${formatReadableTime(s.total_time_spent_seconds)}</div>
          <div class="kpi-sub">Avg ${tu.avg_seconds_per_question}s / question</div>
        </div>
      </div>
    </div>

    <div class="tab-pills mb-20 print-hidden" id="result-tabs">
      <button type="button" class="tab-pill active" data-res-tab="overview" onclick="switchResultTab('overview')">Overview &amp; Toppers</button>
      <button type="button" class="tab-pill" data-res-tab="solutions" onclick="switchResultTab('solutions')">Detailed Answers (${res.solutions.length})</button>
      <button type="button" class="tab-pill" data-res-tab="analysis" onclick="switchResultTab('analysis')">Detailed Analysis</button>
    </div>

    <div id="result-panel-overview" class="result-tab-panel">
      ${
        !isPractice && res.leaderboard && res.leaderboard.length
          ? `<div class="glass-card mb-20" id="result-top5-panel">
              <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:12px;">
                <h3 style="margin:0;">Toppers &amp; Cohort Rankings</h3>
                <span class="muted" style="font-size:0.82rem">${res.leaderboard.length} ranked candidate${res.leaderboard.length === 1 ? "" : "s"}</span>
              </div>
              <div class="table-wrap">
                <table class="data-table">
                  <thead>
                    <tr><th>Rank</th><th>Candidate</th><th>Category</th><th>Score</th><th>%</th><th>Accuracy</th><th>Time</th></tr>
                  </thead>
                  <tbody>${leaderboardRows}</tbody>
                </table>
              </div>
            </div>`
          : `<div class="glass-card mb-20">
              <h3 style="margin:0 0 8px;">Practice Session Complete</h3>
              <p class="muted" style="margin:0;">You scored <strong>${s.total_score} / ${s.max_score}</strong> (${s.percentage}%). Switch to <strong>Detailed Answers</strong> to inspect solutions or <strong>Detailed Analysis</strong> for section-wise time breakdown.</p>
            </div>`
      }
    </div>

    <div id="result-panel-solutions" class="result-tab-panel hidden">
      <div class="glass-card" id="result-solutions-card">
        <div class="section-head" style="margin-bottom:16px">
          <div>
            <h3 style="margin:0">Detailed Answers &amp; Solutions</h3>
            <p class="muted" style="margin:4px 0 0; font-size:0.84rem">Review your answers, official solutions, and peer accuracy per question.</p>
          </div>
          <div class="filter-bar print-hidden" style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
            ${secFilterHtml}
            <div class="tab-pills sol-filter-pills" id="sol-filter-pills">
              <button type="button" class="tab-pill active" data-sol-filter="all" onclick="setSolutionFilter('all')">All (${res.solutions.length})</button>
              <button type="button" class="tab-pill" data-sol-filter="incorrect" onclick="setSolutionFilter('incorrect')">Incorrect (${s.incorrect_count})</button>
              <button type="button" class="tab-pill" data-sol-filter="correct" onclick="setSolutionFilter('correct')">Correct (${s.correct_count})</button>
              <button type="button" class="tab-pill" data-sol-filter="unattempted" onclick="setSolutionFilter('unattempted')">Skipped (${s.unattempted_count})</button>
              ${flaggedCount > 0 ? `<button type="button" class="tab-pill" data-sol-filter="flagged" onclick="setSolutionFilter('flagged')">Flagged (${flaggedCount})</button>` : ""}
            </div>
          </div>
        </div>
        <div id="solutions-list-container"></div>
      </div>
    </div>

    <div id="result-panel-analysis" class="result-tab-panel hidden">
      <div class="${isPractice ? "" : "form-grid-2 "}mb-20">
        ${
          isPractice
            ? ""
            : `<div class="glass-card">
                <h3 style="margin:0 0 14px">Peer Comparison Benchmark</h3>
                <div class="mb-12">
                  <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
                    <span>Your Score</span><strong class="mono">${pc.your_score} / ${s.max_score}</strong>
                  </div>
                  <div class="bar-track"><div class="bar-fill bar-cyan" style="width:${yourPctBar}%"></div></div>
                </div>
                <div class="mb-12">
                  <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
                    <span>Cohort Average Score</span><strong class="mono">${pc.avg_score} (Median: ${pc.median_score})</strong>
                  </div>
                  <div class="bar-track"><div class="bar-fill bar-indigo" style="width:${avgPctBar}%"></div></div>
                </div>
                <div class="mb-12">
                  <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
                    <span>Topper Score</span><strong class="mono">${pc.topper_score}</strong>
                  </div>
                  <div class="bar-track"><div class="bar-fill bar-emerald" style="width:${topPctBar}%"></div></div>
                </div>
                <div class="demo-hint">
                  Accuracy: <strong>You ${pc.your_accuracy}%</strong> vs <strong>Cohort Avg ${pc.avg_accuracy}%</strong><br/>
                  Completion Time: <strong>You ${formatReadableTime(pc.your_time_seconds)}</strong> vs <strong>Avg ${formatReadableTime(pc.avg_time_seconds)}</strong> vs <strong>Topper ${formatReadableTime(pc.topper_time_seconds)}</strong>
                </div>
              </div>`
        }

        <div class="glass-card">
          <h3 style="margin:0 0 14px">Time Utilization Breakdown</h3>
          <div class="mb-12">
            <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
              <span>Time on Correct Answers</span><strong class="mono">${formatReadableTime(tu.time_on_correct_seconds)} (${pctTCorr}%)</strong>
            </div>
            <div class="bar-track"><div class="bar-fill bar-emerald" style="width:${pctTCorr}%"></div></div>
          </div>
          <div class="mb-12">
            <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
              <span>Time on Incorrect Answers</span><strong class="mono">${formatReadableTime(tu.time_on_incorrect_seconds)} (${pctTIncorr}%)</strong>
            </div>
            <div class="bar-track"><div class="bar-fill bar-amber" style="width:${pctTIncorr}%"></div></div>
          </div>
          <div class="mb-12">
            <div style="display:flex; justify-content:space-between; font-size:0.85rem;">
              <span>Time on Unattempted Questions</span><strong class="mono">${formatReadableTime(tu.time_on_unattempted_seconds)} (${pctTUnatt}%)</strong>
            </div>
            <div class="bar-track"><div class="bar-fill bar-indigo" style="width:${pctTUnatt}%"></div></div>
          </div>
        </div>
      </div>

      <div class="glass-card mb-20">
        <h3 style="margin:0 0 14px">${isPractice ? "Section-Wise Practice Breakdown" : "Section-Wise Score &amp; Time Utilization vs Peers"}</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Section</th>
                <th>Your Score</th>
                ${isPractice ? "" : "<th>Peer Avg Score</th>"}
                <th>Accuracy</th>
                <th>Breakdown</th>
                <th>Your Time</th>
                ${isPractice ? "" : "<th>Peer Avg Time</th>"}
              </tr>
            </thead>
            <tbody>${secComparisonRows}</tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  const printSheet = document.getElementById("print-certificate-sheet");
  if (printSheet) {
    printSheet.innerHTML = buildCertificateMarkup(res);
  }

  renderSolutionsList();
}

function setSolutionFilter(filterVal) {
  LastSolutionFilter = filterVal || "all";
  document.querySelectorAll("#sol-filter-pills [data-sol-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.solFilter === LastSolutionFilter);
  });
  renderSolutionsList();
}

function setSolutionSectionFilter(secId) {
  LastSolutionSectionFilter = secId || "all";
  renderSolutionsList();
}

function _qrGfMul(a, b) {
  let r = 0;
  while (b > 0) {
    if (b & 1) r ^= a;
    a <<= 1;
    if (a & 0x100) a ^= 0x11d;
    b >>= 1;
  }
  return r;
}

function _qrRsGenPoly(deg) {
  let poly = [1];
  let root = 1;
  for (let i = 0; i < deg; i++) {
    const next = new Array(poly.length + 1).fill(0);
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j];
      next[j + 1] ^= _qrGfMul(poly[j], root);
    }
    poly = next;
    root = _qrGfMul(root, 2);
  }
  return poly;
}

function _qrRsComputeEc(data, ecLen) {
  const gen = _qrRsGenPoly(ecLen);
  const res = new Array(ecLen).fill(0);
  for (const b of data) {
    const factor = b ^ res[0];
    res.shift();
    res.push(0);
    for (let j = 0; j < ecLen; j++) {
      res[j] ^= _qrGfMul(gen[j + 1], factor);
    }
  }
  return res;
}

function _qrFormatBits(maskIdx) {
  const data = (1 << 3) | (maskIdx & 7); // EC level L = 01
  let d = data << 10;
  for (let i = 4; i >= 0; i--) {
    if ((d >> (i + 10)) & 1) d ^= 0x537 << i;
  }
  return ((data << 10) | d) ^ 0x5412;
}

function _qrVersionBits(ver) {
  let d = ver << 12;
  for (let i = 5; i >= 0; i--) {
    if ((d >> (i + 12)) & 1) d ^= 0x1f25 << i;
  }
  return (ver << 12) | d;
}

function _encodeQrSvg(text, pixelSize = 148) {
  const utf8 = new TextEncoder().encode(String(text || ""));
  // Versions 1..14 Level L: [ver, dataCap, ecPerBlk, g1Blks, g1Data, g2Blks, g2Data]
  const SPECS = [
    [1, 19, 7, 1, 19, 0, 0],
    [2, 34, 10, 1, 34, 0, 0],
    [3, 55, 15, 1, 55, 0, 0],
    [4, 80, 20, 1, 80, 0, 0],
    [5, 108, 26, 1, 108, 0, 0],
    [6, 136, 18, 2, 68, 0, 0],
    [7, 156, 20, 2, 78, 0, 0],
    [8, 194, 24, 2, 97, 0, 0],
    [9, 232, 30, 2, 116, 0, 0],
    [10, 274, 18, 2, 68, 2, 69],
    [11, 324, 20, 4, 81, 0, 0],
    [12, 370, 24, 2, 92, 2, 93],
    [13, 428, 26, 4, 107, 0, 0],
    [14, 461, 30, 3, 115, 1, 116],
  ];
  const ALIGN = [
    [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38],
    [6, 24, 42], [6, 26, 46], [6, 28, 50], [6, 30, 54], [6, 32, 58], [6, 34, 62], [6, 26, 46, 66],
  ];

  let chosen = SPECS[SPECS.length - 1];
  for (const sp of SPECS) {
    const hdrBytes = sp[0] <= 9 ? 2 : 3;
    if (utf8.length <= sp[1] - hdrBytes) {
      chosen = sp;
      break;
    }
  }
  const [ver, dataCap, ecLen, g1Blks, g1Data, g2Blks, g2Data] = chosen;
  const maxBytes = dataCap - (ver <= 9 ? 2 : 3);
  const msgBytes = utf8.length > maxBytes ? utf8.slice(0, maxBytes) : utf8;

  // Build bitstream (Byte mode 0100)
  const bits = [];
  const pushBits = (val, n) => {
    for (let i = n - 1; i >= 0; i--) bits.push((val >> i) & 1);
  };
  pushBits(0b0100, 4);
  pushBits(msgBytes.length, ver <= 9 ? 8 : 16);
  for (const b of msgBytes) pushBits(b, 8);
  const capBits = dataCap * 8;
  pushBits(0, Math.min(4, capBits - bits.length));
  while (bits.length % 8 !== 0) bits.push(0);
  const padBytes = [0xec, 0x11];
  let pi = 0;
  while (bits.length < capBits) {
    pushBits(padBytes[pi % 2], 8);
    pi++;
  }

  const codewords = [];
  for (let i = 0; i < bits.length; i += 8) {
    let val = 0;
    for (let k = 0; k < 8; k++) val = (val << 1) | bits[i + k];
    codewords.push(val);
  }

  // Split into RS blocks and interleave data + EC codewords
  const dataBlocks = [];
  const ecBlocks = [];
  let offset = 0;
  for (let i = 0; i < g1Blks; i++) {
    const blk = codewords.slice(offset, offset + g1Data);
    offset += g1Data;
    dataBlocks.push(blk);
    ecBlocks.push(_qrRsComputeEc(blk, ecLen));
  }
  for (let i = 0; i < g2Blks; i++) {
    const blk = codewords.slice(offset, offset + g2Data);
    offset += g2Data;
    dataBlocks.push(blk);
    ecBlocks.push(_qrRsComputeEc(blk, ecLen));
  }

  const interleaved = [];
  const maxDataLen = Math.max(g1Data, g2Data);
  for (let i = 0; i < maxDataLen; i++) {
    for (const blk of dataBlocks) if (i < blk.length) interleaved.push(blk[i]);
  }
  for (let i = 0; i < ecLen; i++) {
    for (const ec of ecBlocks) interleaved.push(ec[i]);
  }

  const N = 17 + 4 * ver;
  const grid = Array.from({ length: N }, () => new Array(N).fill(false));
  const isFunc = Array.from({ length: N }, () => new Array(N).fill(false));
  const setFunc = (r, c, dark) => {
    if (r >= 0 && r < N && c >= 0 && c < N) {
      grid[r][c] = dark;
      isFunc[r][c] = true;
    }
  };
  const drawFinder = (topR, leftC) => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const rr = topR + dr;
        const cc = leftC + dc;
        if (rr < 0 || rr >= N || cc < 0 || cc >= N) continue;
        const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark = inOuter && (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFunc(rr, cc, dark);
      }
    }
  };

  drawFinder(0, 0);
  drawFinder(0, N - 7);
  drawFinder(N - 7, 0);

  for (let i = 8; i < N - 8; i++) {
    setFunc(6, i, i % 2 === 0);
    setFunc(i, 6, i % 2 === 0);
  }
  setFunc(N - 8, 8, true);

  const posList = ALIGN[ver - 1] || [];
  for (const ar of posList) {
    for (const ac of posList) {
      if ((ar === 6 && ac === 6) || (ar === 6 && ac === N - 7) || (ar === N - 7 && ac === 6)) continue;
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          setFunc(ar + dr, ac + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1);
        }
      }
    }
  }

  // Reserve format info cells
  for (let i = 0; i <= 8; i++) {
    if (i !== 6) {
      setFunc(8, i, false);
      setFunc(i, 8, false);
    }
  }
  for (let i = 0; i < 8; i++) setFunc(8, N - 1 - i, false);
  for (let i = 0; i < 7; i++) setFunc(N - 1 - i, 8, false);

  if (ver >= 7) {
    const vBits = _qrVersionBits(ver);
    for (let i = 0; i < 18; i++) {
      const dark = ((vBits >> i) & 1) === 1;
      const a = N - 11 + (i % 3);
      const b = Math.floor(i / 3);
      setFunc(a, b, dark);
      setFunc(b, a, dark);
    }
  }

  // Place interleaved codeword bits
  let bitIdx = 0;
  const totalPayloadBits = interleaved.length * 8;
  let dirUp = true;
  for (let right = N - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let step = 0; step < N; step++) {
      const r = dirUp ? N - 1 - step : step;
      for (let lr = 0; lr < 2; lr++) {
        const c = right - lr;
        if (!isFunc[r][c]) {
          let dark = false;
          if (bitIdx < totalPayloadBits) {
            dark = ((interleaved[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1) === 1;
            bitIdx++;
          }
          grid[r][c] = dark;
        }
      }
    }
    dirUp = !dirUp;
  }

  const maskFn = (m, r, c) => {
    switch (m) {
      case 0: return (r + c) % 2 === 0;
      case 1: return r % 2 === 0;
      case 2: return c % 3 === 0;
      case 3: return (r + c) % 3 === 0;
      case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
      case 5: return ((r * c) % 2 + (r * c) % 3) === 0;
      case 6: return ((r * c) % 2 + (r * c) % 3) % 2 === 0;
      default: return ((r + c) % 2 + (r * c) % 3) % 2 === 0;
    }
  };

  const writeFormat = (mat, maskIdx) => {
    const fmt = _qrFormatBits(maskIdx);
    for (let i = 0; i <= 5; i++) mat[8][i] = ((fmt >> (14 - i)) & 1) === 1;
    mat[8][7] = ((fmt >> 8) & 1) === 1;
    mat[8][8] = ((fmt >> 7) & 1) === 1;
    mat[7][8] = ((fmt >> 6) & 1) === 1;
    for (let i = 9; i < 15; i++) mat[14 - i][8] = ((fmt >> (14 - i)) & 1) === 1;

    for (let i = 0; i < 8; i++) mat[8][N - 1 - i] = ((fmt >> i) & 1) === 1;
    for (let i = 0; i < 7; i++) mat[N - 1 - i][8] = ((fmt >> (14 - i)) & 1) === 1;
    mat[N - 8][8] = true;
  };

  let bestMask = 0;
  let bestScore = Infinity;
  let bestMat = grid;
  for (let m = 0; m < 8; m++) {
    const cand = grid.map((row, r) => row.map((v, c) => (!isFunc[r][c] && maskFn(m, r, c) ? !v : v)));
    writeFormat(cand, m);
    let penalty = 0;
    let darkCount = 0;
    for (let r = 0; r < N; r++) {
      let runLen = 1;
      for (let c = 0; c < N; c++) {
        if (cand[r][c]) darkCount++;
        if (c > 0 && cand[r][c] === cand[r][c - 1]) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }
    for (let c = 0; c < N; c++) {
      let runLen = 1;
      for (let r = 0; r < N; r++) {
        if (r > 0 && cand[r][c] === cand[r - 1][c]) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }
    for (let r = 0; r < N - 1; r++) {
      for (let c = 0; c < N - 1; c++) {
        const v = cand[r][c];
        if (v === cand[r][c + 1] && v === cand[r + 1][c] && v === cand[r + 1][c + 1]) penalty += 3;
      }
    }
    const pctDark = (darkCount * 100) / (N * N);
    penalty += Math.floor(Math.abs(pctDark - 50) / 5) * 10;
    if (penalty < bestScore) {
      bestScore = penalty;
      bestMask = m;
      bestMat = cand;
    }
  }
  void bestMask;

  const quiet = 3;
  const dim = N + quiet * 2;
  let paths = "";
  for (let r = 0; r < N; r++) {
    for (let c = 0; c < N; c++) {
      if (bestMat[r][c]) {
        paths += `M${c + quiet},${r + quiet}h1v1h-1z`;
      }
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${dim} ${dim}" width="${pixelSize}" height="${pixelSize}" shape-rendering="crispEdges" role="img" aria-label="Certificate Verification QR Code"><rect width="${dim}" height="${dim}" fill="#ffffff"/><path d="${paths}" fill="#0f172a"/></svg>`;
}

function buildCertificateMarkup(res) {
  if (!res || !res.summary) return "";
  const s = res.summary;
  const rk = res.ranking || {};
  const isPractice = Boolean(res.is_practice_mode);
  const testCode = res.exam_code || `OBE-${1000 + Number(res.exam_id || 0)}`;
  const candidateId = res.user?.student_id || res.user?.email || `OB-USR-${res.user?.id || "0"}`;
  const certId =
    res.certificate_id ||
    `OBC-PRAC-${res.exam_id || 0}-${String(res.user?.id || 0)}-${Math.abs(Math.round(Number(s.total_score || 0) * 10))}`;
  const rawDate = s.submitted_at || s.started_at || new Date().toISOString();
  const formattedDate = new Date(rawDate).toLocaleString();
  const rankDisplay = isPractice
    ? "Practice (Unranked)"
    : `#${rk.attempt_rank || 1} of ${rk.total_attempts || 1}`;
  const qrPayload = JSON.stringify({
    cert_id: certId,
    student_id: candidateId,
    student_name: res.user?.username || "Candidate",
    test_id: testCode,
    test_name: res.exam_title,
    subject: res.exam_subject,
    score: `${s.total_score}/${s.max_score}`,
    rank: rankDisplay,
    percentage: `${s.percentage}%`,
    date_time: formattedDate,
    duration: formatReadableTime(s.total_time_spent_seconds || 0),
  });
  const qrSvg = _encodeQrSvg(qrPayload, 136);
  const wmPatternId = `cert-wm-${Math.random().toString(36).slice(2, 8)}`;

  return `
    <div class="cert-frame">
      <div class="cert-watermark" aria-hidden="true">
        <svg class="cert-watermark-svg" xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">
          <defs>
            <pattern id="${wmPatternId}" width="210" height="110" patternUnits="userSpaceOnUse" patternTransform="rotate(-28)">
              <text x="105" y="42" text-anchor="middle" font-family="Georgia, serif" font-size="13" font-weight="800" letter-spacing="2.2" fill="#1e3a8a" fill-opacity="0.085">OPEN BOOK EXAM</text>
              <text x="105" y="60" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="8.5" font-weight="700" letter-spacing="1.6" fill="#92400e" fill-opacity="0.08">OFFICIAL VERIFIED TRANSCRIPT</text>
            </pattern>
          </defs>
          <rect width="100%" height="100%" fill="url(#${wmPatternId})" />
        </svg>
      </div>
      <div class="cert-inner-border">
        <div class="cert-header">
          <div class="cert-org">OPEN BOOK EXAM</div>
          <div class="cert-sub-org">QUANTUM ASSESSMENT BOARD &bull; ACADEMIC EVALUATION DIRECTORATE</div>
          <h1 class="cert-title">${isPractice ? "Certificate of Practice Assessment" : "Official Certificate of Achievement"}</h1>
          <div class="cert-id-line">Unique Certificate ID: <span class="mono">${escapeHtml(certId)}</span></div>
        </div>

        <p class="cert-statement">
          This is to formally certify that the candidate named below successfully appeared for and completed the prescribed examination under the Open Book Exam Assessment System.
        </p>

        <div class="cert-details-grid">
          <div class="cert-field">
            <span class="cert-label">Candidate Name</span>
            <strong class="cert-value">${escapeHtml(res.user?.username || "Candidate")}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Student / Candidate ID</span>
            <strong class="cert-value mono">${escapeHtml(candidateId)}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Examination Title</span>
            <strong class="cert-value">${escapeHtml(res.exam_title)}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Unique Test ID &amp; Subject</span>
            <strong class="cert-value">${escapeHtml(testCode)} &bull; ${escapeHtml(res.exam_subject)}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Marks Obtained</span>
            <strong class="cert-value mono">${s.total_score} / ${s.max_score}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Percentage</span>
            <strong class="cert-value mono">${s.percentage}%</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Cohort Rank</span>
            <strong class="cert-value mono">${escapeHtml(rankDisplay)}</strong>
          </div>
          <div class="cert-field">
            <span class="cert-label">Date &amp; Time of Test</span>
            <strong class="cert-value">${escapeHtml(formattedDate)} (${escapeHtml(formatReadableTime(s.total_time_spent_seconds || 0))})</strong>
          </div>
        </div>

        <div class="cert-footer">
          <div class="cert-qr-box">
            ${qrSvg}
            <div class="cert-qr-caption">Scan QR to inspect embedded certificate record</div>
          </div>

          <div class="cert-seal-wrap" aria-label="Official Seal of Open Book Exam">
            <svg viewBox="0 0 140 140" width="126" height="126" xmlns="http://www.w3.org/2000/svg">
              <circle cx="70" cy="70" r="64" fill="none" stroke="#1e3a8a" stroke-width="3" stroke-dasharray="4 3"/>
              <circle cx="70" cy="70" r="56" fill="rgba(30,58,138,0.06)" stroke="#1e3a8a" stroke-width="2"/>
              <circle cx="70" cy="70" r="38" fill="none" stroke="#b45309" stroke-width="1.5"/>
              <text x="70" y="31" text-anchor="middle" font-size="9" font-weight="800" fill="#1e3a8a" letter-spacing="1.2">OPEN BOOK EXAM</text>
              <text x="70" y="67" text-anchor="middle" font-size="11" font-weight="900" fill="#b45309" letter-spacing="1">VERIFIED</text>
              <text x="70" y="81" text-anchor="middle" font-size="8.5" font-weight="800" fill="#1e3a8a" letter-spacing="1">OFFICIAL SEAL</text>
              <text x="70" y="114" text-anchor="middle" font-size="8" font-weight="700" fill="#1e3a8a" letter-spacing="1">EXAM AUTHORITY</text>
            </svg>
          </div>

          <div class="cert-sign-box">
            <img src="/OSign.png?v=2" alt="Controller of Examinations Signature" class="cert-sign-img" />
            <div class="cert-sign-line"></div>
            <div class="cert-sign-title">Controller of Examinations</div>
            <div class="cert-sign-sub">Open Book Exam Directorate</div>
          </div>
        </div>
      </div>
    </div>
  `;
}

function generateCertificate() {
  if (!LastResultData || !LastResultData.summary) {
    showToast("Certificate is available once evaluation results are declared.", "error");
    return;
  }
  const certHtml = buildCertificateMarkup(LastResultData);
  const printSheet = document.getElementById("print-certificate-sheet");
  if (printSheet) printSheet.innerHTML = certHtml;

  openGenericModal(`
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:14px;">
      <div>
        <span class="eyebrow">OFFICIAL VERIFIED CERTIFICATE</span>
        <h3 style="margin:0;">Examination Certificate Preview</h3>
      </div>
      <div style="display:flex; gap:8px;">
        <button class="btn btn-primary btn-sm" id="cert-print-pdf-btn" type="button" onclick="window.print()">Print / Save Certificate PDF</button>
      </div>
    </div>
    <div class="cert-modal-preview">
      ${certHtml}
    </div>
  `);
}

function printScorecard() {
  generateCertificate();
}

function renderSolutionsList() {
  if (!LastResultData) return;
  const filter = LastSolutionFilter || document.getElementById("sol-filter-status")?.value || "all";
  const secFilter = LastSolutionSectionFilter || "all";
  const list = LastResultData.solutions.filter((sol) => {
    if (secFilter !== "all" && String(sol.section_id) !== String(secFilter)) return false;
    if (filter === "correct") return sol.is_correct === 1 || sol.is_correct === 2;
    if (filter === "incorrect") return sol.is_correct === 0;
    if (filter === "unattempted") return sol.is_correct === null;
    if (filter === "flagged") return Boolean(sol.is_marked_for_review);
    return true;
  });

  const container = document.getElementById("solutions-list-container");
  if (!list.length) {
    container.innerHTML = `<div class="muted">No questions match this filter.</div>`;
    return;
  }

  container.innerHTML = list
    .map((sol) => {
      const statusCls =
        sol.is_correct === 1
          ? "correct"
          : sol.is_correct === 2
          ? "partial"
          : sol.is_correct === 0
          ? "incorrect"
          : "unattempted";
      const statusBadge =
        sol.is_correct === 1
          ? `<span class="badge badge-emerald">Correct (+${sol.marks_awarded})</span>`
          : sol.is_correct === 2
          ? `<span class="badge badge-cyan">Partial (+${sol.marks_awarded})</span>`
          : sol.is_correct === 0
          ? `<span class="badge badge-rose">Incorrect (${sol.marks_awarded})</span>`
          : `<span class="badge badge-amber">Unattempted (0)</span>`;

      const displayedOptions = (sol.options || []).map((o, idx) => ({
        ...o,
        displayId: sol.question_type === "true_false" ? o.id : String.fromCharCode(65 + idx),
      }));
      const optById = new Map(displayedOptions.map((o) => [String(o.id), o]));

      const fmtAns = (val) => {
        if (val === null || val === undefined || val === "") return "None";
        if (Array.isArray(val)) {
          return val
            .map((id) => {
              const found = optById.get(String(id));
              return found ? `${found.displayId} (${found.text})` : String(id);
            })
            .join(", ");
        }
        if (typeof val === "object" && "value" in val) return `${val.value} (±${val.tolerance || 0})`;
        const found = optById.get(String(val));
        if (found && sol.question_type !== "true_false") {
          return `${found.displayId} (${found.text})`;
        }
        return String(val);
      };

      const optsHtml = displayedOptions.length
        ? `<div class="exam-sec-chips mb-12">
            ${displayedOptions
              .map(
                (o) =>
                  `<span class="sec-chip"><strong>${escapeHtml(o.displayId)}:</strong> ${renderRichInline(o.text)}</span>`
              )
              .join("")}
          </div>`
        : "";

      return `
        <div class="glass-card solution-card ${statusCls}">
          <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; margin-bottom:8px;">
            <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
              <span class="badge badge-slate">${escapeHtml(sol.section_title)} • Q${sol.question_number}</span>
              <span class="badge badge-indigo">${qTypeLabel(sol.question_type)}</span>
              ${statusBadge}
            </div>
            <div class="mono muted" style="font-size:0.8rem">
              Your Time: ${sol.time_spent_seconds}s${
                LastResultData.is_practice
                  ? ""
                  : ` (Peer Avg: ${sol.peer_avg_time_seconds}s) • Peer Accuracy: ${sol.peer_accuracy_pct}%`
              }
            </div>
          </div>
          <div style="font-weight:500; margin-bottom:10px;">${renderRichContent(sol.prompt, sol.image_url || "")}</div>
          ${optsHtml}
          <div style="display:flex; gap:20px; flex-wrap:wrap; font-size:0.88rem;">
            <div>Your Answer: <strong class="mono">${escapeHtml(fmtAns(sol.user_answer))}</strong></div>
            <div>Correct Answer: <strong class="mono" style="color:var(--emerald)">${escapeHtml(fmtAns(sol.correct_answer))}</strong></div>
          </div>
          ${
            sol.solution
              ? `<div class="solution-box"><strong>Solution:</strong><div style="margin-top:4px">${renderRichContent(sol.solution)}</div></div>`
              : ""
          }
        </div>
      `;
    })
    .join("");
}
