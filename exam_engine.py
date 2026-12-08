"""Exam randomization, grading, rankings, time utilization, and peer comparison engine."""

import json
import random
from datetime import datetime, timezone
from statistics import median

from auth import utc_now_iso


def get_exam_full(conn, exam_id: int, include_answers: bool = False) -> dict | None:
    exam_row = conn.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if not exam_row:
        return None

    sections_rows = conn.execute(
        "SELECT * FROM sections WHERE exam_id = ? ORDER BY order_index ASC, id ASC",
        (exam_id,),
    ).fetchall()

    questions_rows = conn.execute(
        "SELECT * FROM questions WHERE exam_id = ? ORDER BY id ASC",
        (exam_id,),
    ).fetchall()

    q_by_sec: dict[int, list[dict]] = {}
    q_cols_available = set(questions_rows[0].keys()) if questions_rows else set()
    for q in questions_rows:
        sec_lang = (q["secondary_language"] or "") if "secondary_language" in q_cols_available else ""
        prompt_alt = (q["prompt_alt"] or "") if "prompt_alt" in q_cols_available else ""
        raw_opts_alt = json.loads(q["options_alt_json"] or "[]") if "options_alt_json" in q_cols_available else []
        alt_opt_map = {str(o["id"]): o["text"] for o in raw_opts_alt if isinstance(o, dict) and o.get("id") and o.get("text")}

        base_options = json.loads(q["options_json"] or "[]")
        if alt_opt_map:
            for o in base_options:
                if str(o.get("id")) in alt_opt_map:
                    o["text_alt"] = alt_opt_map[str(o["id"])]

        has_alt = bool(prompt_alt.strip() or alt_opt_map)
        sol_alt = (q["solution_alt"] or "") if "solution_alt" in q_cols_available else ""

        q_dict = {
            "id": q["id"],
            "section_id": q["section_id"],
            "exam_id": q["exam_id"],
            "question_type": q["question_type"],
            "prompt": q["prompt"],
            "options": base_options,
            "secondary_language": sec_lang or ("Hindi" if has_alt else ""),
            "prompt_alt": prompt_alt,
            "options_alt": raw_opts_alt,
            "has_alt_language": has_alt,
            "marks": q["marks"],
            "negative_marks": q["negative_marks"],
            "difficulty": q["difficulty"] or "Medium",
            "topic": q["topic"] or "",
        }
        if include_answers:
            q_dict["correct_answer"] = json.loads(q["correct_answer_json"])
            q_dict["solution"] = q["solution"] or ""
            q_dict["solution_alt"] = sol_alt
        q_by_sec.setdefault(q["section_id"], []).append(q_dict)

    sections = []
    total_marks = 0.0
    total_questions = 0
    computed_section_time = 0

    for s in sections_rows:
        qs = q_by_sec.get(s["id"], [])
        sec_marks = 0.0
        for q in qs:
            eff_marks = q["marks"] if q["marks"] is not None else s["marks_per_question"]
            eff_neg = q["negative_marks"] if q["negative_marks"] is not None else s["negative_marks"]
            q["effective_marks"] = eff_marks
            q["effective_negative_marks"] = eff_neg
            sec_marks += eff_marks

        total_marks += sec_marks
        total_questions += len(qs)
        computed_section_time += s["time_limit_seconds"] or 0

        sections.append(
            {
                "id": s["id"],
                "exam_id": s["exam_id"],
                "title": s["title"],
                "description": s["description"] or "",
                "question_type": s["question_type"],
                "order_index": s["order_index"],
                "time_limit_seconds": s["time_limit_seconds"] or 0,
                "marks_per_question": s["marks_per_question"],
                "negative_marks": s["negative_marks"],
                "question_count": len(qs),
                "section_max_marks": round(sec_marks, 2),
                "questions": qs,
            }
        )

    effective_total_time = exam_row["total_time_seconds"] or 0
    if exam_row["timing_mode"] == "per_section":
        effective_total_time = computed_section_time
    elif exam_row["timing_mode"] == "unrestricted":
        effective_total_time = 0

    lifecycle = {"draft": "unpublished", "live": "live", "over": "attempted"}.get(exam_row["status"], "unpublished")
    target_category = (exam_row["target_category"] or "General") if "target_category" in exam_row.keys() else "General"

    return {
        "id": exam_row["id"],
        "title": exam_row["title"],
        "description": exam_row["description"] or "",
        "subject": exam_row["subject"],
        "scope": exam_row["scope"],
        "level": exam_row["level"],
        "timing_mode": exam_row["timing_mode"],
        "total_time_seconds": effective_total_time,
        "status": exam_row["status"],
        "lifecycle": lifecycle,
        "target_category": target_category,
        "randomize_questions": bool(exam_row["randomize_questions"]),
        "randomize_options": bool(exam_row["randomize_options"]),
        "max_attempts": int(exam_row["max_attempts"]) if "max_attempts" in exam_row.keys() else 1,
        "total_marks": round(total_marks, 2),
        "total_questions": total_questions,
        "section_count": len(sections),
        "sections": sections,
        "created_at": exam_row["created_at"],
        "updated_at": exam_row["updated_at"],
    }


def is_user_eligible_for_live(exam: dict, user: dict | None) -> bool:
    """General tests are live for all candidates; category tests are live only for matching category users."""
    ex_cat = str(exam.get("target_category") or "General").strip().lower()
    if ex_cat in ("", "general", "all"):
        return True
    if not user:
        return False
    if user.get("role") == "admin":
        return True
    u_cats = {c.strip().lower() for c in str(user.get("category_tag") or "").split(",") if c.strip()}
    return ex_cat in u_cats


def _build_shuffled_orders(exam: dict) -> tuple[dict[str, list[int]], dict[str, list[str]]]:
    q_order: dict[str, list[int]] = {}
    opt_order: dict[str, list[str]] = {}
    for sec in exam["sections"]:
        q_ids = [q["id"] for q in sec["questions"]]
        if exam["randomize_questions"]:
            random.shuffle(q_ids)
        q_order[str(sec["id"])] = q_ids
        for q in sec["questions"]:
            opts = q["options"]
            if opts and q["question_type"] in ("single_choice", "multi_choice"):
                opt_ids = [o["id"] for o in opts]
                if exam["randomize_options"]:
                    random.shuffle(opt_ids)
                opt_order[str(q["id"])] = opt_ids
            elif opts:
                opt_order[str(q["id"])] = [o["id"] for o in opts]
    return q_order, opt_order


def _apply_order_to_exam(exam: dict, q_order: dict, opt_order: dict) -> dict:
    ordered_sections = []
    for sec in exam["sections"]:
        sec_qs_by_id = {q["id"]: q for q in sec["questions"]}
        ordered_q_ids = q_order.get(str(sec["id"]), [q["id"] for q in sec["questions"]])
        ordered_qs = []
        for qid in ordered_q_ids:
            q = sec_qs_by_id.get(qid)
            if not q:
                continue
            q_copy = dict(q)
            if q["options"] and str(qid) in opt_order:
                opt_by_id = {o["id"]: o for o in q["options"]}
                q_copy["options"] = [opt_by_id[oid] for oid in opt_order[str(qid)] if oid in opt_by_id]
            ordered_qs.append(q_copy)
        sec_copy = dict(sec)
        sec_copy["questions"] = ordered_qs
        ordered_sections.append(sec_copy)
    exam_payload = dict(exam)
    exam_payload["sections"] = ordered_sections
    return exam_payload


def get_user_attempt_status(conn, exam_id: int, user_id: int) -> dict:
    exam_row = conn.execute("SELECT max_attempts FROM exams WHERE id = ?", (exam_id,)).fetchone()
    default_limit = int(exam_row["max_attempts"]) if (exam_row and "max_attempts" in exam_row.keys()) else 1

    ov_row = conn.execute(
        "SELECT max_attempts FROM exam_user_attempt_limits WHERE exam_id = ? AND user_id = ?",
        (exam_id, user_id),
    ).fetchone()
    has_override = ov_row is not None
    effective_limit = int(ov_row["max_attempts"]) if ov_row else default_limit

    used = conn.execute(
        "SELECT COUNT(*) FROM attempts WHERE exam_id = ? AND user_id = ? AND status = 'submitted'",
        (exam_id, user_id),
    ).fetchone()[0]
    in_progress = conn.execute(
        "SELECT id FROM attempts WHERE exam_id = ? AND user_id = ? AND status = 'in_progress' ORDER BY id DESC LIMIT 1",
        (exam_id, user_id),
    ).fetchone()

    can_start_new = (effective_limit == 0) or (used < effective_limit)
    remaining = None if effective_limit == 0 else max(0, effective_limit - used)
    return {
        "max_attempts": effective_limit,
        "exam_default_attempts": default_limit,
        "has_override": has_override,
        "used_attempts": used,
        "remaining_attempts": remaining,
        "has_in_progress": in_progress is not None,
        "can_start_new": can_start_new,
    }


def start_or_resume_attempt(conn, exam_id: int, user_id: int, force_new: bool = False) -> dict:
    exam = get_exam_full(conn, exam_id, include_answers=False)
    if not exam:
        raise ValueError("Exam not found")
    if exam["status"] != "live":
        raise PermissionError("This exam is not live. Attempted/Over exams are available in Practice mode without proctoring or rank.")
    if exam["total_questions"] == 0:
        raise ValueError("This exam has no questions yet")

    user_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not is_user_eligible_for_live(exam, dict(user_row) if user_row else None):
        raise PermissionError(
            f"This live test is restricted to '{exam['target_category']}' category candidates. You can practice it under Practice Tests."
        )

    if not force_new:
        existing = conn.execute(
            "SELECT * FROM attempts WHERE exam_id = ? AND user_id = ? AND status = 'in_progress' ORDER BY id DESC LIMIT 1",
            (exam_id, user_id),
        ).fetchone()
        if existing:
            return _build_attempt_payload(conn, exam, existing)

    att_status = get_user_attempt_status(conn, exam_id, user_id)
    if not att_status["can_start_new"]:
        raise PermissionError(
            f"Attempt limit reached ({att_status['used_attempts']}/{att_status['max_attempts']}). Contact the administrator to increase your attempt limit."
        )

    q_order, opt_order = _build_shuffled_orders(exam)

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO attempts (exam_id, user_id, status, question_order_json, option_order_json, started_at, max_score)
        VALUES (?, ?, 'in_progress', ?, ?, ?, ?)
        """,
        (exam_id, user_id, json.dumps(q_order), json.dumps(opt_order), now, exam["total_marks"]),
    )
    attempt_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()

    attempt_row = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    return _build_attempt_payload(conn, exam, attempt_row)


def _build_attempt_payload(conn, exam: dict, attempt_row) -> dict:
    q_order = json.loads(attempt_row["question_order_json"])
    opt_order = json.loads(attempt_row["option_order_json"])

    saved_rows = conn.execute(
        "SELECT * FROM attempt_answers WHERE attempt_id = ?",
        (attempt_row["id"],),
    ).fetchall()
    saved_map = {
        r["question_id"]: {
            "user_answer": json.loads(r["user_answer_json"]) if r["user_answer_json"] is not None else None,
            "is_marked_for_review": bool(r["is_marked_for_review"]),
            "time_spent_seconds": r["time_spent_seconds"] or 0,
        }
        for r in saved_rows
    }

    ordered_sections = []
    for sec in exam["sections"]:
        sec_qs_by_id = {q["id"]: q for q in sec["questions"]}
        ordered_q_ids = q_order.get(str(sec["id"]), [q["id"] for q in sec["questions"]])
        ordered_qs = []
        for qid in ordered_q_ids:
            q = sec_qs_by_id.get(qid)
            if not q:
                continue
            q_copy = dict(q)
            if q["options"] and str(qid) in opt_order:
                opt_by_id = {o["id"]: o for o in q["options"]}
                q_copy["options"] = [opt_by_id[oid] for oid in opt_order[str(qid)] if oid in opt_by_id]
            saved = saved_map.get(qid, {})
            q_copy["user_answer"] = saved.get("user_answer")
            q_copy["is_marked_for_review"] = saved.get("is_marked_for_review", False)
            q_copy["time_spent_seconds"] = saved.get("time_spent_seconds", 0)
            ordered_qs.append(q_copy)

        sec_copy = dict(sec)
        sec_copy["questions"] = ordered_qs
        ordered_sections.append(sec_copy)

    exam_payload = dict(exam)
    exam_payload["sections"] = ordered_sections

    return {
        "attempt_id": attempt_row["id"],
        "status": attempt_row["status"],
        "started_at": attempt_row["started_at"],
        "total_time_spent_seconds": attempt_row["total_time_spent_seconds"] or 0,
        "section_time_spent": json.loads(attempt_row["section_time_spent_json"] or "{}"),
        "proctor_warnings": int(attempt_row["proctor_warnings"] or 0) if "proctor_warnings" in attempt_row.keys() else 0,
        "is_frozen": bool(attempt_row["is_frozen"]) if "is_frozen" in attempt_row.keys() else False,
        "freeze_reason": (attempt_row["freeze_reason"] or "") if "freeze_reason" in attempt_row.keys() else "",
        "frozen_at": attempt_row["frozen_at"] if "frozen_at" in attempt_row.keys() else None,
        "resume_count": int(attempt_row["resume_count"] or 0) if "resume_count" in attempt_row.keys() else 0,
        "current_section_index": int(attempt_row["current_section_index"] or 0) if "current_section_index" in attempt_row.keys() else 0,
        "proctoring_enabled": True,
        "practice_mode": False,
        "exam": exam_payload,
    }


def _compute_freeze_remaining_seconds(exam: dict, attempt_row) -> int | None:
    """Returns remaining seconds for a frozen timed attempt, or None if untimed."""
    if exam["timing_mode"] == "unrestricted" or exam["total_time_seconds"] <= 0:
        return None
    spent = int(attempt_row["total_time_spent_seconds"] or 0)
    rem_at_freeze = max(0, int(exam["total_time_seconds"]) - spent)
    frozen_at_str = attempt_row["frozen_at"] if "frozen_at" in attempt_row.keys() else None
    if not frozen_at_str:
        return rem_at_freeze
    try:
        frozen_dt = datetime.fromisoformat(frozen_at_str)
        elapsed_while_frozen = max(0, int((datetime.now(timezone.utc) - frozen_dt).total_seconds()))
        return max(0, rem_at_freeze - elapsed_while_frozen)
    except Exception:
        return rem_at_freeze


def freeze_attempt(
    conn,
    attempt_id: int,
    user_id: int,
    reason: str,
    answers: dict | None = None,
    review_flags: dict | None = None,
    question_times: dict | None = None,
    section_times: dict | None = None,
    total_time_spent_seconds: int | None = None,
    proctor_warnings: int | None = None,
) -> dict:
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ? AND user_id = ?", (attempt_id, user_id)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")
    if attempt["status"] != "in_progress":
        return get_attempt_live_status(conn, attempt_id, user_id)

    if not attempt["is_frozen"]:
        save_attempt_progress(
            conn,
            attempt_id,
            user_id,
            answers=answers or {},
            review_flags=review_flags,
            question_times=question_times,
            section_times=section_times,
            total_time_spent_seconds=total_time_spent_seconds,
            proctor_warnings=proctor_warnings,
            allow_if_frozen=True,
        )
        conn.execute(
            """
            UPDATE attempts
            SET is_frozen = 1,
                freeze_reason = ?,
                frozen_at = ?
            WHERE id = ? AND status = 'in_progress'
            """,
            (str(reason or "Unfair means detected").strip(), utc_now_iso(), attempt_id),
        )
        conn.commit()
    return get_attempt_live_status(conn, attempt_id, user_id)


def get_attempt_live_status(conn, attempt_id: int, user_id: int | None = None) -> dict:
    if user_id is not None:
        attempt = conn.execute("SELECT * FROM attempts WHERE id = ? AND user_id = ?", (attempt_id, user_id)).fetchone()
    else:
        attempt = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")

    exam = get_exam_full(conn, attempt["exam_id"], include_answers=False)
    rem_sec = None
    if attempt["status"] == "in_progress" and attempt["is_frozen"]:
        rem_sec = _compute_freeze_remaining_seconds(exam, attempt)
        if rem_sec is not None and rem_sec <= 0:
            reason = attempt["freeze_reason"] or "Proctoring violation"
            submit_attempt(
                conn,
                attempt_id,
                attempt["user_id"],
                auto_submitted_reason=f"Auto-submitted: Timer expired while frozen ({reason})",
                allow_if_frozen=True,
            )
            attempt = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()

    return {
        "attempt_id": attempt["id"],
        "exam_id": attempt["exam_id"],
        "status": attempt["status"],
        "is_frozen": bool(attempt["is_frozen"]),
        "freeze_reason": attempt["freeze_reason"] or "",
        "frozen_at": attempt["frozen_at"],
        "remaining_seconds": rem_sec,
        "total_time_spent_seconds": attempt["total_time_spent_seconds"] or 0,
        "section_time_spent": json.loads(attempt["section_time_spent_json"] or "{}"),
        "proctor_warnings": int(attempt["proctor_warnings"] or 0),
        "resume_count": int(attempt["resume_count"] or 0),
        "auto_submitted_reason": attempt["auto_submitted_reason"] or "",
    }


def admin_resume_attempt(conn, attempt_id: int) -> dict:
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")
    if attempt["status"] != "in_progress":
        raise ValueError("Attempt is already submitted and cannot be resumed.")
    conn.execute(
        """
        UPDATE attempts
        SET is_frozen = 0,
            freeze_reason = '',
            frozen_at = NULL,
            proctor_warnings = 0,
            resume_count = COALESCE(resume_count, 0) + 1
        WHERE id = ?
        """,
        (attempt_id,),
    )
    conn.commit()
    return get_attempt_live_status(conn, attempt_id)


def admin_finish_attempt(conn, attempt_id: int) -> dict:
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")
    if attempt["status"] == "submitted":
        return get_attempt_analytics(conn, attempt_id)
    reason = attempt["freeze_reason"] or "Proctoring review"
    return submit_attempt(
        conn,
        attempt_id,
        attempt["user_id"],
        auto_submitted_reason=f"Finished by Administrator during proctoring review ({reason})",
        allow_if_frozen=True,
    )


def get_frozen_attempts_for_admin(conn) -> dict:
    rows = conn.execute(
        """
        SELECT a.id
        FROM attempts a
        WHERE a.status = 'in_progress' AND a.is_frozen = 1
        ORDER BY a.frozen_at DESC
        """
    ).fetchall()
    # Trigger timer expiration check on frozen attempts
    for r in rows:
        get_attempt_live_status(conn, r["id"])

    frozen_rows = conn.execute(
        """
        SELECT a.*, u.username, u.student_id, u.email, u.role, u.class_name, u.section_name, u.campus_type,
               e.title AS exam_title, e.timing_mode, e.total_time_seconds
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        JOIN exams e ON e.id = a.exam_id
        WHERE a.status = 'in_progress' AND a.is_frozen = 1
        ORDER BY a.frozen_at DESC
        """
    ).fetchall()

    frozen_list = []
    for r in frozen_rows:
        exam_stub = {"timing_mode": r["timing_mode"], "total_time_seconds": r["total_time_seconds"]}
        rem = _compute_freeze_remaining_seconds(exam_stub, r)
        frozen_list.append(
            {
                "attempt_id": r["id"],
                "exam_id": r["exam_id"],
                "exam_title": r["exam_title"],
                "timing_mode": r["timing_mode"],
                "user_id": r["user_id"],
                "username": r["username"],
                "student_id": r["student_id"],
                "email": r["email"],
                "role": r["role"],
                "class_name": r["class_name"] or "",
                "section_name": r["section_name"] or "",
                "campus_type": r["campus_type"] or "Outside",
                "freeze_reason": r["freeze_reason"] or "",
                "frozen_at": r["frozen_at"],
                "total_time_spent_seconds": r["total_time_spent_seconds"] or 0,
                "remaining_seconds": rem,
                "proctor_warnings": int(r["proctor_warnings"] or 0),
                "resume_count": int(r["resume_count"] or 0),
            }
        )

    history_rows = conn.execute(
        """
        SELECT a.id AS attempt_id, a.exam_id, a.user_id, a.total_score, a.max_score, a.submitted_at,
               a.proctor_warnings, a.auto_submitted_reason, a.resume_count,
               u.username, u.student_id, u.email, e.title AS exam_title
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        JOIN exams e ON e.id = a.exam_id
        WHERE a.status = 'submitted' AND (a.proctor_warnings > 0 OR a.auto_submitted_reason != '' OR a.resume_count > 0)
        ORDER BY a.submitted_at DESC LIMIT 25
        """
    ).fetchall()

    return {"frozen": frozen_list, "proctor_history": [dict(r) for r in history_rows]}


def save_attempt_progress(
    conn,
    attempt_id: int,
    user_id: int,
    answers: dict,
    review_flags: dict | None = None,
    question_times: dict | None = None,
    section_times: dict | None = None,
    total_time_spent_seconds: int | None = None,
    proctor_warnings: int | None = None,
    current_section_index: int | None = None,
    allow_if_frozen: bool = False,
) -> None:
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ? AND user_id = ?", (attempt_id, user_id)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")
    if attempt["status"] != "in_progress":
        raise ValueError("Attempt already submitted")
    if not allow_if_frozen and attempt["is_frozen"]:
        raise PermissionError("Your attempt is currently frozen awaiting administrator review.")

    q_rows = conn.execute(
        "SELECT id, section_id FROM questions WHERE exam_id = ?",
        (attempt["exam_id"],),
    ).fetchall()
    q_to_sec = {r["id"]: r["section_id"] for r in q_rows}

    review_flags = review_flags or {}
    question_times = question_times or {}

    all_qids = set(q_to_sec.keys())
    for qid in all_qids:
        q_key = str(qid)
        has_ans = q_key in answers
        has_rev = q_key in review_flags
        has_time = q_key in question_times
        if not (has_ans or has_rev or has_time):
            continue

        ans_val = answers.get(q_key)
        ans_json = json.dumps(ans_val) if ans_val is not None and ans_val != "" and ans_val != [] else None
        is_rev = 1 if review_flags.get(q_key) else 0
        t_sec = int(question_times.get(q_key) or 0)

        existing = conn.execute(
            "SELECT id, user_answer_json, is_marked_for_review, time_spent_seconds FROM attempt_answers WHERE attempt_id = ? AND question_id = ?",
            (attempt_id, qid),
        ).fetchone()
        if existing:
            new_ans = ans_json if has_ans else existing["user_answer_json"]
            new_rev = is_rev if has_rev else existing["is_marked_for_review"]
            new_time = t_sec if has_time else existing["time_spent_seconds"]
            conn.execute(
                """
                UPDATE attempt_answers
                SET user_answer_json = ?, is_marked_for_review = ?, time_spent_seconds = ?
                WHERE id = ?
                """,
                (new_ans, new_rev, new_time, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO attempt_answers (attempt_id, question_id, section_id, user_answer_json, is_marked_for_review, time_spent_seconds)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (attempt_id, qid, q_to_sec[qid], ans_json, is_rev, t_sec),
            )

    if section_times is not None or total_time_spent_seconds is not None or proctor_warnings is not None or current_section_index is not None:
        sec_json = json.dumps(section_times) if section_times is not None else attempt["section_time_spent_json"]
        tot_t = int(total_time_spent_seconds) if total_time_spent_seconds is not None else attempt["total_time_spent_seconds"]
        pw = max(int(proctor_warnings or 0), int(attempt["proctor_warnings"] or 0)) if "proctor_warnings" in attempt.keys() else 0
        prev_sec_idx = int(attempt["current_section_index"] or 0) if "current_section_index" in attempt.keys() else 0
        cur_sec_idx = (
            max(prev_sec_idx, int(current_section_index))
            if current_section_index is not None
            else prev_sec_idx
        )
        conn.execute(
            "UPDATE attempts SET section_time_spent_json = ?, total_time_spent_seconds = ?, proctor_warnings = ?, current_section_index = ? WHERE id = ?",
            (sec_json, tot_t, pw, cur_sec_idx, attempt_id),
        )
    conn.commit()


def _grade_question(q_type: str, user_ans, correct_ans, eff_marks: float, eff_neg: float) -> tuple[int | None, float]:
    """
    Grade a single question.
    Returns (status_code, marks_awarded) where status_code is:
      1 = full correct, 2 = partial correct (multi_choice), 0 = incorrect, None = unattempted.
    """
    if user_ans is None:
        return None, 0.0

    if q_type == "single_choice":
        val = str(user_ans).strip()
        if not val:
            return None, 0.0
        target = str(correct_ans[0] if isinstance(correct_ans, list) else correct_ans).strip()
        if val == target:
            return 1, float(eff_marks)
        return 0, (-float(eff_neg) if eff_neg else 0.0)

    if q_type == "multi_choice":
        if not isinstance(user_ans, list) or len(user_ans) == 0:
            return None, 0.0
        user_set = {str(x).strip() for x in user_ans if str(x).strip()}
        if not user_set:
            return None, 0.0
        target_set = {str(x).strip() for x in (correct_ans if isinstance(correct_ans, list) else [correct_ans])}
        if user_set == target_set:
            return 1, float(eff_marks)
        if not user_set.issubset(target_set):
            return 0, (-float(eff_neg) if eff_neg else 0.0)
        # Partial credit: 1/4th mark per correct option selected (when no wrong option is chosen)
        k = len(target_set)
        r = len(user_set)
        frac = (r / 4.0) if k <= 4 else (r / (2.0 * k))
        return 2, round(float(eff_marks) * frac, 2)

    if q_type == "numerical":
        s_val = str(user_ans).strip()
        if s_val == "":
            return None, 0.0
        try:
            u_num = float(s_val)
        except ValueError:
            return 0, (-float(eff_neg) if eff_neg else 0.0)
        if isinstance(correct_ans, dict):
            target = float(correct_ans.get("value", 0))
            tol = float(correct_ans.get("tolerance", 0.0))
        else:
            target = float(correct_ans)
            tol = 0.0
        if abs(u_num - target) <= (tol + 1e-9):
            return 1, float(eff_marks)
        return 0, (-float(eff_neg) if eff_neg else 0.0)

    if q_type == "one_word":
        s_val = str(user_ans).strip().lower()
        if not s_val:
            return None, 0.0
        accepted = correct_ans if isinstance(correct_ans, list) else [correct_ans]
        accepted_norm = {str(x).strip().lower() for x in accepted if str(x).strip()}
        if s_val in accepted_norm:
            return 1, float(eff_marks)
        return 0, (-float(eff_neg) if eff_neg else 0.0)

    if q_type == "true_false":
        s_val = str(user_ans).strip().lower()
        if not s_val:
            return None, 0.0
        target = str(correct_ans[0] if isinstance(correct_ans, list) else correct_ans).strip().lower()
        if s_val == target:
            return 1, float(eff_marks)
        return 0, (-float(eff_neg) if eff_neg else 0.0)

    return None, 0.0


def _regrade_attempt_row(conn, exam: dict, attempt_row, mark_submitted: bool = False) -> None:
    attempt_id = attempt_row["id"]
    saved_rows = conn.execute("SELECT * FROM attempt_answers WHERE attempt_id = ?", (attempt_id,)).fetchall()
    saved_map = {r["question_id"]: r for r in saved_rows}

    q_order = json.loads(attempt_row["question_order_json"] or "{}")
    new_q_order: dict[str, list[int]] = {}

    total_score = 0.0
    max_score = 0.0
    correct_cnt = 0
    incorrect_cnt = 0
    unattempted_cnt = 0
    sum_q_times = 0

    for sec in exam["sections"]:
        sec_key = str(sec["id"])
        valid_qids = [q["id"] for q in sec["questions"]]
        valid_set = set(valid_qids)
        existing_order = [qid for qid in q_order.get(sec_key, []) if qid in valid_set]
        for qid in valid_qids:
            if qid not in existing_order:
                existing_order.append(qid)
        new_q_order[sec_key] = existing_order

        for q in sec["questions"]:
            qid = q["id"]
            eff_marks = q["effective_marks"]
            eff_neg = q["effective_negative_marks"]
            max_score += eff_marks

            row = saved_map.get(qid)
            user_ans = json.loads(row["user_answer_json"]) if (row and row["user_answer_json"] is not None) else None
            q_time = (row["time_spent_seconds"] or 0) if row else 0
            sum_q_times += q_time

            db_corr, marks_awarded = _grade_question(q["question_type"], user_ans, q["correct_answer"], eff_marks, eff_neg)
            if db_corr is None:
                unattempted_cnt += 1
            elif db_corr in (1, 2):
                correct_cnt += 1
            else:
                incorrect_cnt += 1

            total_score += marks_awarded

            if row:
                conn.execute(
                    "UPDATE attempt_answers SET is_correct = ?, marks_awarded = ? WHERE id = ?",
                    (db_corr, round(marks_awarded, 2), row["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO attempt_answers (attempt_id, question_id, section_id, user_answer_json, is_marked_for_review, time_spent_seconds, is_correct, marks_awarded)
                    VALUES (?, ?, ?, NULL, 0, 0, ?, ?)
                    """,
                    (attempt_id, qid, sec["id"], db_corr, round(marks_awarded, 2)),
                )

    total_score = round(total_score, 2)
    max_score = round(max_score, 2)
    pct = round((total_score / max_score) * 100, 2) if max_score > 0 else 0.0
    final_total_time = attempt_row["total_time_spent_seconds"] or sum_q_times

    if mark_submitted:
        conn.execute(
            """
            UPDATE attempts
            SET status = 'submitted',
                submitted_at = ?,
                question_order_json = ?,
                total_time_spent_seconds = ?,
                total_score = ?,
                max_score = ?,
                percentage = ?,
                correct_count = ?,
                incorrect_count = ?,
                unattempted_count = ?
            WHERE id = ?
            """,
            (utc_now_iso(), json.dumps(new_q_order), final_total_time, total_score, max_score, pct, correct_cnt, incorrect_cnt, unattempted_cnt, attempt_id),
        )
    else:
        conn.execute(
            """
            UPDATE attempts
            SET question_order_json = ?,
                total_score = ?,
                max_score = ?,
                percentage = ?,
                correct_count = ?,
                incorrect_count = ?,
                unattempted_count = ?
            WHERE id = ?
            """,
            (json.dumps(new_q_order), total_score, max_score, pct, correct_cnt, incorrect_cnt, unattempted_cnt, attempt_id),
        )


def recalculate_exam_attempts(conn, exam_id: int) -> None:
    """Recalculate all submitted attempts for an exam after question/section edits or deletions."""
    exam = get_exam_full(conn, exam_id, include_answers=True)
    if not exam:
        return
    submitted_rows = conn.execute(
        "SELECT * FROM attempts WHERE exam_id = ? AND status = 'submitted'",
        (exam_id,),
    ).fetchall()
    for row in submitted_rows:
        _regrade_attempt_row(conn, exam, row, mark_submitted=False)
    conn.commit()


def recalculate_all_submitted_attempts(conn) -> None:
    """Ensure all submitted attempts across all exams stay synced with current questions."""
    exam_ids = [r[0] for r in conn.execute("SELECT DISTINCT exam_id FROM attempts WHERE status = 'submitted'").fetchall()]
    for eid in exam_ids:
        recalculate_exam_attempts(conn, eid)


def submit_attempt(
    conn,
    attempt_id: int,
    user_id: int,
    answers: dict | None = None,
    review_flags: dict | None = None,
    question_times: dict | None = None,
    section_times: dict | None = None,
    total_time_spent_seconds: int | None = None,
    proctor_warnings: int | None = None,
    auto_submitted_reason: str | None = None,
    allow_if_frozen: bool = False,
) -> dict:
    attempt = conn.execute("SELECT * FROM attempts WHERE id = ? AND user_id = ?", (attempt_id, user_id)).fetchone()
    if not attempt:
        raise ValueError("Attempt not found")
    if attempt["status"] == "submitted":
        return get_attempt_analytics(conn, attempt_id)

    exam = get_exam_full(conn, attempt["exam_id"], include_answers=True)
    if attempt["is_frozen"] and not allow_if_frozen:
        rem = _compute_freeze_remaining_seconds(exam, attempt)
        if rem is None or rem > 0:
            raise PermissionError("Attempt is currently frozen awaiting administrator review.")

    if not attempt["is_frozen"] and (
        answers is not None
        or review_flags is not None
        or question_times is not None
        or section_times is not None
        or total_time_spent_seconds is not None
        or proctor_warnings is not None
    ):
        save_attempt_progress(
            conn,
            attempt_id,
            user_id,
            answers or {},
            review_flags=review_flags,
            question_times=question_times,
            section_times=section_times,
            total_time_spent_seconds=total_time_spent_seconds,
            proctor_warnings=proctor_warnings,
            allow_if_frozen=True,
        )
        attempt = conn.execute("SELECT * FROM attempts WHERE id = ? AND user_id = ?", (attempt_id, user_id)).fetchone()

    _regrade_attempt_row(conn, exam, attempt, mark_submitted=True)
    conn.execute("UPDATE attempts SET is_frozen = 0 WHERE id = ?", (attempt_id,))
    if auto_submitted_reason:
        conn.execute(
            "UPDATE attempts SET auto_submitted_reason = ? WHERE id = ?",
            (str(auto_submitted_reason).strip(), attempt_id),
        )
    conn.commit()
    return get_attempt_analytics(conn, attempt_id)


def get_exam_leaderboard(conn, exam_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT a.*, u.username, u.role, u.student_id, u.class_name, u.section_name, u.campus_type
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        WHERE a.exam_id = ? AND a.status = 'submitted'
        ORDER BY a.total_score DESC, a.total_time_spent_seconds ASC, a.submitted_at ASC
        """,
        (exam_id,),
    ).fetchall()

    # Keep best attempt per user for official student rankings
    best_by_user: dict[int, dict] = {}
    for r in rows:
        uid = r["user_id"]
        if uid not in best_by_user:
            attempted = r["correct_count"] + r["incorrect_count"]
            accuracy = round((r["correct_count"] / attempted) * 100, 1) if attempted > 0 else 0.0
            best_by_user[uid] = {
                "attempt_id": r["id"],
                "user_id": uid,
                "username": r["username"],
                "role": r["role"],
                "student_id": r["student_id"],
                "class_name": r["class_name"] or "",
                "section_name": r["section_name"] or "",
                "campus_type": r["campus_type"] or "Outside",
                "total_score": r["total_score"],
                "max_score": r["max_score"],
                "percentage": r["percentage"],
                "accuracy": accuracy,
                "correct_count": r["correct_count"],
                "incorrect_count": r["incorrect_count"],
                "unattempted_count": r["unattempted_count"],
                "total_time_spent_seconds": r["total_time_spent_seconds"],
                "submitted_at": r["submitted_at"],
            }

    board = list(best_by_user.values())
    board.sort(key=lambda x: (-x["total_score"], x["total_time_spent_seconds"], x["submitted_at"] or ""))
    for idx, entry in enumerate(board, start=1):
        entry["rank"] = idx
    return board


def get_attempt_analytics(conn, attempt_id: int) -> dict | None:
    attempt = conn.execute(
        """
        SELECT a.*, u.username, u.role, u.student_id, u.class_name, u.section_name, u.campus_type
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        WHERE a.id = ?
        """,
        (attempt_id,),
    ).fetchone()
    if not attempt:
        return None

    exam = get_exam_full(conn, attempt["exam_id"], include_answers=True)
    ans_rows = conn.execute(
        "SELECT * FROM attempt_answers WHERE attempt_id = ?",
        (attempt_id,),
    ).fetchall()
    ans_map = {r["question_id"]: r for r in ans_rows}

    q_order = json.loads(attempt["question_order_json"])
    opt_order = json.loads(attempt["option_order_json"])
    section_times = json.loads(attempt["section_time_spent_json"] or "{}")

    # Peer stats across all submitted attempts for this exam
    all_attempts = conn.execute(
        "SELECT * FROM attempts WHERE exam_id = ? AND status = 'submitted'",
        (attempt["exam_id"],),
    ).fetchall()
    peer_scores = [r["total_score"] for r in all_attempts] or [attempt["total_score"]]
    peer_times = [r["total_time_spent_seconds"] for r in all_attempts] or [attempt["total_time_spent_seconds"]]
    peer_accuracies = []
    for r in all_attempts:
        att_cnt = r["correct_count"] + r["incorrect_count"]
        peer_accuracies.append((r["correct_count"] / att_cnt) * 100 if att_cnt > 0 else 0.0)

    # Peer per-question stats
    peer_q_rows = conn.execute(
        """
        SELECT aa.question_id, aa.is_correct, aa.time_spent_seconds, aa.marks_awarded, aa.section_id
        FROM attempt_answers aa
        JOIN attempts a ON a.id = aa.attempt_id
        WHERE a.exam_id = ? AND a.status = 'submitted'
        """,
        (attempt["exam_id"],),
    ).fetchall()

    peer_q_stats: dict[int, dict] = {}
    peer_sec_scores: dict[int, dict[int, float]] = {}
    for pr in peer_q_rows:
        qid = pr["question_id"]
        st = peer_q_stats.setdefault(qid, {"total": 0, "correct": 0, "times": []})
        st["total"] += 1
        if pr["is_correct"] in (1, 2):
            st["correct"] += 1
        st["times"].append(pr["time_spent_seconds"] or 0)

    # Section-wise peer averages
    peer_sec_rows = conn.execute(
        """
        SELECT aa.attempt_id, aa.section_id, SUM(aa.marks_awarded) AS sec_score, SUM(aa.time_spent_seconds) AS sec_q_time
        FROM attempt_answers aa
        JOIN attempts a ON a.id = aa.attempt_id
        WHERE a.exam_id = ? AND a.status = 'submitted'
        GROUP BY aa.attempt_id, aa.section_id
        """,
        (attempt["exam_id"],),
    ).fetchall()
    sec_peer_scores_list: dict[int, list[float]] = {}
    sec_peer_times_list: dict[int, list[int]] = {}
    for sr in peer_sec_rows:
        sec_peer_scores_list.setdefault(sr["section_id"], []).append(sr["sec_score"] or 0.0)
        sec_peer_times_list.setdefault(sr["section_id"], []).append(sr["sec_q_time"] or 0)

    # Build section breakdown & detailed solutions
    sections_breakdown = []
    solutions_list = []

    time_on_correct = 0
    time_on_incorrect = 0
    time_on_unattempted = 0
    positive_marks = 0.0
    negative_deducted = 0.0

    for sec in exam["sections"]:
        sec_id = sec["id"]
        sec_qs_by_id = {q["id"]: q for q in sec["questions"]}
        ordered_q_ids = q_order.get(str(sec_id), [q["id"] for q in sec["questions"]])

        sec_score = 0.0
        sec_correct = 0
        sec_incorrect = 0
        sec_unattempted = 0
        sec_q_time_sum = 0

        for idx, qid in enumerate(ordered_q_ids, start=1):
            q = sec_qs_by_id.get(qid)
            if not q:
                continue
            ar = ans_map.get(qid)
            user_ans = json.loads(ar["user_answer_json"]) if (ar and ar["user_answer_json"] is not None) else None
            is_corr = ar["is_correct"] if ar else None
            marks_aw = float(ar["marks_awarded"]) if ar else 0.0
            q_time = int(ar["time_spent_seconds"] or 0) if ar else 0
            sec_q_time_sum += q_time
            sec_score += marks_aw

            if marks_aw > 0:
                positive_marks += marks_aw
            elif marks_aw < 0:
                negative_deducted += abs(marks_aw)

            if is_corr in (1, 2):
                sec_correct += 1
                time_on_correct += q_time
            elif is_corr == 0:
                sec_incorrect += 1
                time_on_incorrect += q_time
            else:
                sec_unattempted += 1
                time_on_unattempted += q_time

            ordered_opts = q["options"]
            if ordered_opts and str(qid) in opt_order:
                opt_by_id = {o["id"]: o for o in ordered_opts}
                ordered_opts = [opt_by_id[oid] for oid in opt_order[str(qid)] if oid in opt_by_id]

            p_stat = peer_q_stats.get(qid, {"total": 1, "correct": 0, "times": [q_time]})
            peer_acc = round((p_stat["correct"] / p_stat["total"]) * 100, 1) if p_stat["total"] > 0 else 0.0
            peer_avg_t = round(sum(p_stat["times"]) / len(p_stat["times"]), 1) if p_stat["times"] else 0.0

            solutions_list.append(
                {
                    "question_id": qid,
                    "section_id": sec_id,
                    "section_title": sec["title"],
                    "question_number": idx,
                    "question_type": q["question_type"],
                    "prompt": q["prompt"],
                    "options": ordered_opts,
                    "user_answer": user_ans,
                    "correct_answer": q["correct_answer"],
                    "is_correct": is_corr,
                    "marks_awarded": round(marks_aw, 2),
                    "max_marks": q["effective_marks"],
                    "negative_marks": q["effective_negative_marks"],
                    "time_spent_seconds": q_time,
                    "peer_accuracy_pct": peer_acc,
                    "peer_avg_time_seconds": peer_avg_t,
                    "difficulty": q["difficulty"],
                    "topic": q["topic"],
                    "solution": q["solution"],
                }
            )

        sec_time = int(section_times.get(str(sec_id), sec_q_time_sum))
        sec_attempted = sec_correct + sec_incorrect
        sec_acc = round((sec_correct / sec_attempted) * 100, 1) if sec_attempted > 0 else 0.0
        p_sec_scores = sec_peer_scores_list.get(sec_id, [sec_score])
        p_sec_times = sec_peer_times_list.get(sec_id, [sec_time])

        sections_breakdown.append(
            {
                "section_id": sec_id,
                "title": sec["title"],
                "question_type": sec["question_type"],
                "question_count": sec["question_count"],
                "score": round(sec_score, 2),
                "max_marks": sec["section_max_marks"],
                "correct": sec_correct,
                "incorrect": sec_incorrect,
                "unattempted": sec_unattempted,
                "accuracy": sec_acc,
                "time_spent_seconds": sec_time,
                "time_limit_seconds": sec["time_limit_seconds"],
                "peer_avg_score": round(sum(p_sec_scores) / len(p_sec_scores), 2),
                "peer_avg_time_seconds": round(sum(p_sec_times) / len(p_sec_times), 1),
            }
        )

    # Leaderboard & Ranking
    leaderboard = get_exam_leaderboard(conn, attempt["exam_id"])
    # Rank of this exact attempt against all submitted attempts
    sorted_all = sorted(all_attempts, key=lambda r: (-r["total_score"], r["total_time_spent_seconds"], r["submitted_at"] or ""))
    attempt_rank = next((i for i, r in enumerate(sorted_all, 1) if r["id"] == attempt_id), 1)
    total_attempts_count = len(sorted_all)
    user_best_rank = next((entry["rank"] for entry in leaderboard if entry["user_id"] == attempt["user_id"]), attempt_rank)
    below_count = sum(1 for r in sorted_all if r["total_score"] < attempt["total_score"])
    percentile = round((below_count / total_attempts_count) * 100, 1) if total_attempts_count > 1 else 100.0

    attempted_total = attempt["correct_count"] + attempt["incorrect_count"]
    accuracy = round((attempt["correct_count"] / attempted_total) * 100, 1) if attempted_total > 0 else 0.0

    topper_score = max(peer_scores)
    avg_score = round(sum(peer_scores) / len(peer_scores), 2)
    med_score = round(median(peer_scores), 2)
    avg_time = round(sum(peer_times) / len(peer_times), 1)
    topper_time = sorted_all[0]["total_time_spent_seconds"] if sorted_all else attempt["total_time_spent_seconds"]
    avg_acc = round(sum(peer_accuracies) / len(peer_accuracies), 1) if peer_accuracies else accuracy

    return {
        "attempt_id": attempt["id"],
        "exam_id": attempt["exam_id"],
        "exam_title": exam["title"],
        "exam_subject": exam["subject"],
        "exam_scope": exam["scope"],
        "exam_level": exam["level"],
        "exam_status": exam["status"],
        "exam_lifecycle": exam["lifecycle"],
        "exam_target_category": exam["target_category"],
        "timing_mode": exam["timing_mode"],
        "allowed_time_seconds": exam["total_time_seconds"],
        "user": {
            "id": attempt["user_id"],
            "username": attempt["username"],
            "role": attempt["role"],
            "student_id": attempt["student_id"],
            "class_name": attempt["class_name"] or "",
            "section_name": attempt["section_name"] or "",
            "campus_type": attempt["campus_type"] or "Outside",
        },
        "summary": {
            "total_score": attempt["total_score"],
            "max_score": attempt["max_score"],
            "percentage": attempt["percentage"],
            "accuracy": accuracy,
            "correct_count": attempt["correct_count"],
            "incorrect_count": attempt["incorrect_count"],
            "unattempted_count": attempt["unattempted_count"],
            "positive_marks": round(positive_marks, 2),
            "negative_deducted": round(negative_deducted, 2),
            "total_time_spent_seconds": attempt["total_time_spent_seconds"],
            "started_at": attempt["started_at"],
            "submitted_at": attempt["submitted_at"],
            "proctor_warnings": int(attempt["proctor_warnings"] or 0) if "proctor_warnings" in attempt.keys() else 0,
            "auto_submitted_reason": (attempt["auto_submitted_reason"] or "") if "auto_submitted_reason" in attempt.keys() else "",
        },
        "ranking": {
            "attempt_rank": attempt_rank,
            "total_attempts": total_attempts_count,
            "user_leaderboard_rank": user_best_rank,
            "total_candidates": len(leaderboard),
            "percentile": percentile,
        },
        "peer_comparison": {
            "your_score": attempt["total_score"],
            "avg_score": avg_score,
            "median_score": med_score,
            "topper_score": topper_score,
            "your_accuracy": accuracy,
            "avg_accuracy": avg_acc,
            "your_time_seconds": attempt["total_time_spent_seconds"],
            "avg_time_seconds": avg_time,
            "topper_time_seconds": topper_time,
        },
        "time_utilization": {
            "time_on_correct_seconds": time_on_correct,
            "time_on_incorrect_seconds": time_on_incorrect,
            "time_on_unattempted_seconds": time_on_unattempted,
            "avg_seconds_per_question": round(
                attempt["total_time_spent_seconds"] / max(1, exam["total_questions"]), 1
            ),
            "sections": sections_breakdown,
        },
        "leaderboard": leaderboard,
        "solutions": solutions_list,
    }


def _assert_practice_eligible(exam: dict | None, user: dict) -> dict:
    if not exam:
        raise ValueError("Exam not found")
    if exam["status"] == "draft":
        raise PermissionError("Unpublished exam cannot be practiced.")
    if exam["total_questions"] == 0:
        raise ValueError("This exam has no questions yet")
    # If exam is live AND candidate is eligible to take it live, keep them in My Live Tests until Admin turns it over
    if exam["status"] == "live" and is_user_eligible_for_live(exam, user):
        raise PermissionError(
            "This test is currently LIVE for your category. Please take it under My Live Tests; it moves to Practice only after the Administrator turns it over."
        )
    return exam


def start_practice_session(conn, exam_id: int, user: dict) -> dict:
    """Start an ephemeral, unproctored, unlimited practice session (nothing written to DB)."""
    exam = _assert_practice_eligible(get_exam_full(conn, exam_id, include_answers=False), user)
    q_order, opt_order = _build_shuffled_orders(exam)
    exam_payload = _apply_order_to_exam(exam, q_order, opt_order)
    return {
        "attempt_id": None,
        "practice_mode": True,
        "proctoring_enabled": False,
        "started_at": utc_now_iso(),
        "question_order": q_order,
        "option_order": opt_order,
        "exam": exam_payload,
    }


def evaluate_practice_session(
    conn,
    exam_id: int,
    user: dict,
    answers: dict,
    question_times: dict | None = None,
    section_times: dict | None = None,
    total_time_spent_seconds: int | None = None,
    question_order: dict | None = None,
    option_order: dict | None = None,
) -> dict:
    """Grade a practice attempt purely in memory. Stores no rows in DB and generates no rank."""
    exam = _assert_practice_eligible(get_exam_full(conn, exam_id, include_answers=True), user)
    answers = answers or {}
    question_times = question_times or {}
    section_times = section_times or {}
    q_order = question_order or {}
    opt_order = option_order or {}

    total_score = 0.0
    max_score = 0.0
    correct_cnt = 0
    incorrect_cnt = 0
    unattempted_cnt = 0
    positive_marks = 0.0
    negative_deducted = 0.0
    time_on_correct = 0
    time_on_incorrect = 0
    time_on_unattempted = 0
    sum_q_times = 0
    sections_breakdown = []
    solutions_list = []

    for sec in exam["sections"]:
        sec_id = sec["id"]
        sec_qs_by_id = {q["id"]: q for q in sec["questions"]}
        ordered_q_ids = q_order.get(str(sec_id), [q["id"] for q in sec["questions"]])
        seen = set()
        final_qids = []
        for qid in ordered_q_ids:
            if qid in sec_qs_by_id and qid not in seen:
                seen.add(qid)
                final_qids.append(qid)
        for q in sec["questions"]:
            if q["id"] not in seen:
                final_qids.append(q["id"])

        sec_score = 0.0
        sec_corr = 0
        sec_inc = 0
        sec_unatt = 0
        sec_q_time_sum = 0

        for idx, qid in enumerate(final_qids, start=1):
            q = sec_qs_by_id[qid]
            eff_marks = q["effective_marks"]
            eff_neg = q["effective_negative_marks"]
            max_score += eff_marks
            raw_ans = answers.get(str(qid))
            q_time = int(question_times.get(str(qid)) or 0)
            sec_q_time_sum += q_time
            sum_q_times += q_time

            db_corr, marks_aw = _grade_question(q["question_type"], raw_ans, q["correct_answer"], eff_marks, eff_neg)
            total_score += marks_aw
            sec_score += marks_aw
            if marks_aw > 0:
                positive_marks += marks_aw
            elif marks_aw < 0:
                negative_deducted += abs(marks_aw)

            if db_corr in (1, 2):
                correct_cnt += 1
                sec_corr += 1
                time_on_correct += q_time
            elif db_corr == 0:
                incorrect_cnt += 1
                sec_inc += 1
                time_on_incorrect += q_time
            else:
                unattempted_cnt += 1
                sec_unatt += 1
                time_on_unattempted += q_time

            ordered_opts = q["options"]
            if ordered_opts and str(qid) in opt_order:
                opt_by_id = {o["id"]: o for o in ordered_opts}
                ordered_opts = [opt_by_id[oid] for oid in opt_order[str(qid)] if oid in opt_by_id]

            solutions_list.append(
                {
                    "question_id": qid,
                    "section_id": sec_id,
                    "section_title": sec["title"],
                    "question_number": idx,
                    "question_type": q["question_type"],
                    "prompt": q["prompt"],
                    "options": ordered_opts,
                    "user_answer": raw_ans if raw_ans not in ("", []) else None,
                    "correct_answer": q["correct_answer"],
                    "is_correct": db_corr,
                    "marks_awarded": round(marks_aw, 2),
                    "max_marks": eff_marks,
                    "negative_marks": eff_neg,
                    "time_spent_seconds": q_time,
                    "difficulty": q["difficulty"],
                    "topic": q["topic"],
                    "solution": q["solution"],
                }
            )

        sec_time = int(section_times.get(str(sec_id), sec_q_time_sum))
        sec_att = sec_corr + sec_inc
        sections_breakdown.append(
            {
                "section_id": sec_id,
                "title": sec["title"],
                "question_type": sec["question_type"],
                "question_count": sec["question_count"],
                "score": round(sec_score, 2),
                "max_marks": sec["section_max_marks"],
                "correct": sec_corr,
                "incorrect": sec_inc,
                "unattempted": sec_unatt,
                "accuracy": round((sec_corr / sec_att) * 100, 1) if sec_att > 0 else 0.0,
                "time_spent_seconds": sec_time,
            }
        )

    total_score = round(total_score, 2)
    max_score = round(max_score, 2)
    pct = round((total_score / max_score) * 100, 2) if max_score > 0 else 0.0
    attempted_tot = correct_cnt + incorrect_cnt
    acc = round((correct_cnt / attempted_tot) * 100, 1) if attempted_tot > 0 else 0.0
    final_time = int(total_time_spent_seconds) if total_time_spent_seconds is not None else sum_q_times

    return {
        "is_practice": True,
        "attempt_id": None,
        "exam_id": exam["id"],
        "exam_title": exam["title"],
        "exam_subject": exam["subject"],
        "exam_scope": exam["scope"],
        "exam_level": exam["level"],
        "exam_target_category": exam["target_category"],
        "timing_mode": exam["timing_mode"],
        "user": {
            "id": user["id"],
            "username": user["username"],
            "role": user["role"],
            "student_id": user.get("student_id"),
            "campus_type": user.get("campus_type") or "Outside",
        },
        "summary": {
            "total_score": total_score,
            "max_score": max_score,
            "percentage": pct,
            "accuracy": acc,
            "correct_count": correct_cnt,
            "incorrect_count": incorrect_cnt,
            "unattempted_count": unattempted_cnt,
            "positive_marks": round(positive_marks, 2),
            "negative_deducted": round(negative_deducted, 2),
            "total_time_spent_seconds": final_time,
        },
        "ranking": None,
        "time_utilization": {
            "time_on_correct_seconds": time_on_correct,
            "time_on_incorrect_seconds": time_on_incorrect,
            "time_on_unattempted_seconds": time_on_unattempted,
            "avg_seconds_per_question": round(final_time / max(1, exam["total_questions"]), 1),
            "sections": sections_breakdown,
        },
        "solutions": solutions_list,
    }


def get_live_candidates_for_admin(conn) -> list[dict]:
    """Return all currently in-progress attempts on live exams with live timer and response counts."""
    rows = conn.execute(
        """
        SELECT a.*, u.username, u.student_id, u.email, u.role, u.category_tag, u.campus_type, u.class_name, u.section_name
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        JOIN exams e ON e.id = a.exam_id
        WHERE a.status = 'in_progress' AND e.status = 'live'
        ORDER BY a.started_at DESC
        """
    ).fetchall()

    exam_cache: dict[int, dict] = {}
    out = []
    for r in rows:
        eid = r["exam_id"]
        if eid not in exam_cache:
            exam_cache[eid] = get_exam_full(conn, eid, include_answers=False)
        exam = exam_cache[eid]
        if not exam:
            continue

        sec_times = json.loads(r["section_time_spent_json"] or "{}")
        cur_sec_idx = int(r["current_section_index"] or 0) if "current_section_index" in r.keys() else 0
        sections = exam["sections"]
        if sections:
            cur_sec_idx = max(0, min(cur_sec_idx, len(sections) - 1))
            cur_sec = sections[cur_sec_idx]
            cur_sec_title = cur_sec["title"]
            cur_sec_spent = int(sec_times.get(str(cur_sec["id"]), 0))
            if exam["timing_mode"] == "per_section" and cur_sec["time_limit_seconds"] > 0:
                cur_sec_rem = max(0, cur_sec["time_limit_seconds"] - cur_sec_spent)
            else:
                cur_sec_rem = None
        else:
            cur_sec_title = "--"
            cur_sec_spent = 0
            cur_sec_rem = None

        total_spent = int(r["total_time_spent_seconds"] or 0)
        if r["is_frozen"]:
            overall_rem = _compute_freeze_remaining_seconds(exam, r)
        elif exam["timing_mode"] != "unrestricted" and exam["total_time_seconds"] > 0:
            overall_rem = max(0, int(exam["total_time_seconds"]) - total_spent)
        else:
            overall_rem = None

        stats_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN user_answer_json IS NOT NULL THEN 1 ELSE 0 END) AS attempted_cnt,
                SUM(CASE WHEN is_marked_for_review = 1 THEN 1 ELSE 0 END) AS review_cnt
            FROM attempt_answers
            WHERE attempt_id = ?
            """,
            (r["id"],),
        ).fetchone()
        att_cnt = int(stats_row["attempted_cnt"] or 0) if stats_row else 0
        rev_cnt = int(stats_row["review_cnt"] or 0) if stats_row else 0
        tot_qs = exam["total_questions"]
        unatt_cnt = max(0, tot_qs - att_cnt)

        out.append(
            {
                "attempt_id": r["id"],
                "exam_id": eid,
                "exam_title": exam["title"],
                "exam_target_category": exam["target_category"],
                "timing_mode": exam["timing_mode"],
                "total_questions": tot_qs,
                "user_id": r["user_id"],
                "username": r["username"],
                "student_id": r["student_id"],
                "email": r["email"],
                "role": r["role"],
                "category_tag": r["category_tag"] or "",
                "campus_type": r["campus_type"] or "Outside",
                "current_section_index": cur_sec_idx,
                "current_section_title": cur_sec_title,
                "section_count": len(sections),
                "overall_remaining_seconds": overall_rem,
                "total_time_spent_seconds": total_spent,
                "current_section_remaining_seconds": cur_sec_rem,
                "current_section_spent_seconds": cur_sec_spent,
                "attempted_count": att_cnt,
                "marked_for_review_count": rev_cnt,
                "unattempted_count": unatt_cnt,
                "is_frozen": bool(r["is_frozen"]),
                "freeze_reason": r["freeze_reason"] or "",
                "proctor_warnings": int(r["proctor_warnings"] or 0),
                "started_at": r["started_at"],
            }
        )
    return out


def _format_answer_display(q: dict, ans_val) -> str:
    if ans_val is None or ans_val == "" or ans_val == []:
        return "Unattempted"
    q_type = q["question_type"]
    opt_map = {str(o["id"]): o["text"] for o in (q.get("options") or [])}
    if q_type == "single_choice":
        k = str(ans_val).strip()
        return f"{k}: {opt_map[k]}" if k in opt_map else k
    if q_type == "multi_choice":
        vals = ans_val if isinstance(ans_val, list) else [ans_val]
        parts = [f"{str(v).strip()}: {opt_map[str(v).strip()]}" if str(v).strip() in opt_map else str(v).strip() for v in vals]
        return ", ".join(parts) if parts else "Unattempted"
    if q_type == "numerical":
        if isinstance(ans_val, dict):
            val = ans_val.get("value", "")
            tol = ans_val.get("tolerance", 0)
            return f"{val} (±{tol})" if tol else str(val)
        return str(ans_val)
    if q_type == "one_word":
        if isinstance(ans_val, list):
            return " / ".join(str(x) for x in ans_val)
        return str(ans_val)
    return str(ans_val)


def build_exam_question_analysis(conn, exam: dict, attempt_ids: list[int]) -> list[dict]:
    """Build row-by-row section and question response analysis across the filtered cohort."""
    ans_by_q: dict[int, list] = {}
    if attempt_ids:
        placeholders = ",".join("?" for _ in attempt_ids)
        rows = conn.execute(
            f"""
            SELECT question_id, user_answer_json, is_correct, time_spent_seconds
            FROM attempt_answers
            WHERE attempt_id IN ({placeholders})
            """,
            attempt_ids,
        ).fetchall()
        for r in rows:
            ans_by_q.setdefault(r["question_id"], []).append(r)

    cohort_size = len(attempt_ids)
    analysis_rows = []
    global_idx = 0
    for sec in exam["sections"]:
        for sec_q_idx, q in enumerate(sec["questions"], start=1):
            global_idx += 1
            qid = q["id"]
            q_type = q["question_type"]
            q_rows = ans_by_q.get(qid, [])

            corr_cnt = 0
            inc_cnt = 0
            unatt_cnt = 0
            times = []
            opt_counts: dict[str, int] = {str(o["id"]): 0 for o in (q.get("options") or [])}
            text_counts: dict[str, int] = {}

            for r in q_rows:
                times.append(int(r["time_spent_seconds"] or 0))
                if r["is_correct"] in (1, 2):
                    corr_cnt += 1
                elif r["is_correct"] == 0:
                    inc_cnt += 1
                else:
                    unatt_cnt += 1

                raw_ans = json.loads(r["user_answer_json"]) if r["user_answer_json"] is not None else None
                if raw_ans is None or raw_ans == "" or raw_ans == []:
                    continue
                if q_type in ("single_choice", "true_false"):
                    k = str(raw_ans).strip()
                    opt_counts[k] = opt_counts.get(k, 0) + 1
                elif q_type == "multi_choice":
                    vals = raw_ans if isinstance(raw_ans, list) else [raw_ans]
                    for v in {str(x).strip() for x in vals if str(x).strip()}:
                        opt_counts[v] = opt_counts.get(v, 0) + 1
                else:
                    s_val = str(raw_ans).strip()
                    text_counts[s_val] = text_counts.get(s_val, 0) + 1

            # Ensure unattempted matches missing rows if an attempt lacked a row
            if cohort_size > len(q_rows):
                unatt_cnt += (cohort_size - len(q_rows))

            correct_ans = q["correct_answer"]
            if q_type == "multi_choice":
                correct_id_set = {str(x).strip() for x in (correct_ans if isinstance(correct_ans, list) else [correct_ans])}
            elif q_type in ("single_choice", "true_false"):
                correct_id_set = {str(correct_ans[0] if isinstance(correct_ans, list) else correct_ans).strip()}
            else:
                correct_id_set = set()

            option_breakdown = []
            if q_type in ("single_choice", "multi_choice", "true_false"):
                for o in q.get("options") or []:
                    oid = str(o["id"])
                    cnt = opt_counts.get(oid, 0)
                    option_breakdown.append(
                        {
                            "option_id": oid,
                            "text": o["text"],
                            "count": cnt,
                            "pct": round((cnt / cohort_size) * 100, 1) if cohort_size > 0 else 0.0,
                            "is_correct": oid in correct_id_set,
                        }
                    )
            else:
                corr_disp = _format_answer_display(q, correct_ans)
                option_breakdown.append(
                    {
                        "option_id": "Correct",
                        "text": corr_disp,
                        "count": corr_cnt,
                        "pct": round((corr_cnt / cohort_size) * 100, 1) if cohort_size > 0 else 0.0,
                        "is_correct": True,
                    }
                )
                for val, cnt in sorted(text_counts.items(), key=lambda x: -x[1])[:5]:
                    st_code, _ = _grade_question(q_type, val, correct_ans, 1.0, 0.0)
                    if st_code in (1, 2):
                        continue
                    option_breakdown.append(
                        {
                            "option_id": "Typed",
                            "text": val,
                            "count": cnt,
                            "pct": round((cnt / cohort_size) * 100, 1) if cohort_size > 0 else 0.0,
                            "is_correct": False,
                        }
                    )

            analysis_rows.append(
                {
                    "global_number": global_idx,
                    "section_id": sec["id"],
                    "section_title": sec["title"],
                    "section_type": q_type,
                    "section_q_number": sec_q_idx,
                    "question_id": qid,
                    "prompt": q["prompt"],
                    "correct_answer_display": _format_answer_display(q, correct_ans),
                    "option_breakdown": option_breakdown,
                    "attempted_count": corr_cnt + inc_cnt,
                    "correct_count": corr_cnt,
                    "incorrect_count": inc_cnt,
                    "unattempted_count": unatt_cnt,
                    "cohort_size": cohort_size,
                    "avg_time_seconds": round(sum(times) / len(times), 1) if times else 0.0,
                }
            )
    return analysis_rows


def get_attempt_concise_for_admin(conn, attempt_id: int) -> dict | None:
    """Return a concise question-by-question table (wording, selected, correct, time) for Admin drilldown."""
    attempt = conn.execute(
        """
        SELECT a.*, u.username, u.student_id, u.email, u.category_tag, u.campus_type
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        WHERE a.id = ?
        """,
        (attempt_id,),
    ).fetchone()
    if not attempt:
        return None
    exam = get_exam_full(conn, attempt["exam_id"], include_answers=True)
    if not exam:
        return None

    ans_rows = conn.execute("SELECT * FROM attempt_answers WHERE attempt_id = ?", (attempt_id,)).fetchall()
    ans_map = {r["question_id"]: r for r in ans_rows}

    rows = []
    q_num = 0
    for sec in exam["sections"]:
        for q in sec["questions"]:
            q_num += 1
            ar = ans_map.get(q["id"])
            user_ans = json.loads(ar["user_answer_json"]) if (ar and ar["user_answer_json"] is not None) else None
            rows.append(
                {
                    "question_number": q_num,
                    "section_title": sec["title"],
                    "question_type": q["question_type"],
                    "prompt": q["prompt"],
                    "selected_answer": _format_answer_display(q, user_ans),
                    "correct_answer": _format_answer_display(q, q["correct_answer"]),
                    "time_spent_seconds": int(ar["time_spent_seconds"] or 0) if ar else 0,
                    "is_correct": ar["is_correct"] if ar else None,
                    "marks_awarded": round(float(ar["marks_awarded"]), 2) if ar else 0.0,
                    "max_marks": q["effective_marks"],
                }
            )

    return {
        "attempt_id": attempt["id"],
        "exam_id": exam["id"],
        "exam_title": exam["title"],
        "username": attempt["username"],
        "student_id": attempt["student_id"],
        "email": attempt["email"],
        "category_tag": attempt["category_tag"] or "",
        "total_score": attempt["total_score"],
        "max_score": attempt["max_score"],
        "percentage": attempt["percentage"],
        "total_time_spent_seconds": attempt["total_time_spent_seconds"],
        "rows": rows,
    }
