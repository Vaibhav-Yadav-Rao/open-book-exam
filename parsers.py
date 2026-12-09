"""Standardized parsers and validators for JSON, CSV, and Structured TXT exam/question imports."""

import csv
import io
import json
import re

VALID_TYPES = ("single_choice", "multi_choice", "numerical", "one_word", "true_false")
VALID_SCOPES = ("Chapter", "Unit", "Complete Test")
VALID_LEVELS = ("Basic", "Advance")
VALID_TIMING_MODES = ("overall", "per_section", "unrestricted")
VALID_STATUSES = ("draft", "unpublished", "live", "over", "attempted")

STATUS_ALIAS_MAP = {
    "draft": "draft",
    "unpublished": "draft",
    "live": "live",
    "over": "over",
    "attempted": "over",
}


def normalize_exam_status(raw_status: str | None, default: str = "draft") -> str:
    s = str(raw_status or default).strip().lower()
    if s in STATUS_ALIAS_MAP:
        return STATUS_ALIAS_MAP[s]
    raise FormatValidationError(f"Invalid status '{raw_status}'. Must be unpublished/draft, live, or attempted/over.")


class FormatValidationError(ValueError):
    """Raised when imported exam or question payload violates schema rules."""


def normalize_options(raw_options, q_type: str) -> list[dict]:
    if q_type == "true_false":
        return [{"id": "True", "text": "True"}, {"id": "False", "text": "False"}]
    if q_type in ("numerical", "one_word"):
        return []
    if not raw_options or not isinstance(raw_options, list):
        raise FormatValidationError(f"Question of type '{q_type}' requires a non-empty options list.")

    normalized = []
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for idx, opt in enumerate(raw_options):
        if isinstance(opt, dict):
            oid = str(opt.get("id") or letters[idx]).strip().upper()
            text = str(opt.get("text") or "").strip()
        else:
            oid = letters[idx] if idx < len(letters) else f"OPT{idx+1}"
            text = str(opt).strip()
        if not text:
            raise FormatValidationError(f"Option {oid} cannot have empty text.")
        normalized.append({"id": oid, "text": text})

    if len(normalized) < 2:
        raise FormatValidationError(f"Choice question must have at least 2 options.")
    return normalized


def normalize_alt_options(raw_alt, primary_options: list[dict], q_type: str) -> list[dict]:
    if not raw_alt:
        return []
    if q_type in ("numerical", "one_word"):
        return []
    if isinstance(raw_alt, str):
        items = [x.strip() for x in raw_alt.split("|")]
    elif isinstance(raw_alt, list):
        items = raw_alt
    else:
        return []

    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    normalized = []
    for idx, item in enumerate(items):
        default_id = (
            primary_options[idx]["id"]
            if idx < len(primary_options)
            else ("True" if q_type == "true_false" and idx == 0 else "False" if q_type == "true_false" else letters[idx])
        )
        if isinstance(item, dict):
            oid = str(item.get("id") or default_id).strip()
            if q_type != "true_false":
                oid = oid.upper()
            text = str(item.get("text") or "").strip()
        else:
            oid = default_id
            text = str(item).strip()
        if text:
            normalized.append({"id": oid, "text": text})
    return normalized


def normalize_correct_answer(raw_ans, q_type: str, options: list[dict], tolerance: float = 0.0):
    opt_ids = {o["id"].upper() for o in options}

    if q_type == "single_choice":
        ans = str(raw_ans).strip().upper()
        if ans not in opt_ids:
            raise FormatValidationError(f"Single-choice answer '{ans}' does not match any option ID ({sorted(opt_ids)}).")
        return ans

    if q_type == "multi_choice":
        if isinstance(raw_ans, list):
            items = [str(x).strip().upper() for x in raw_ans if str(x).strip()]
        else:
            items = [x.strip().upper() for x in re.split(r"[|,;]", str(raw_ans)) if x.strip()]
        if not items:
            raise FormatValidationError("Multi-choice question requires at least one correct option ID.")
        for it in items:
            if it not in opt_ids:
                raise FormatValidationError(f"Multi-choice answer '{it}' does not match any option ID ({sorted(opt_ids)}).")
        return sorted(set(items))

    if q_type == "numerical":
        if isinstance(raw_ans, dict):
            val = float(raw_ans["value"])
            tol = float(raw_ans.get("tolerance", tolerance or 0.0))
        else:
            val = float(str(raw_ans).strip())
            tol = float(tolerance or 0.0)
        return {"value": val, "tolerance": max(0.0, tol)}

    if q_type == "one_word":
        if isinstance(raw_ans, list):
            words = [str(w).strip() for w in raw_ans if str(w).strip()]
        else:
            words = [w.strip() for w in re.split(r"[|,]", str(raw_ans)) if w.strip()]
        if not words:
            raise FormatValidationError("One-word question requires at least one accepted answer.")
        return words

    if q_type == "true_false":
        val = str(raw_ans).strip().lower()
        if val in ("true", "t", "1", "yes"):
            return "True"
        if val in ("false", "f", "0", "no"):
            return "False"
        raise FormatValidationError(f"True/False answer must be True or False, got '{raw_ans}'.")

    raise FormatValidationError(f"Unsupported question type: {q_type}")


_SAFE_IMAGE_DATA_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$",
    re.IGNORECASE,
)


def sanitize_image_url(raw_url: str | None) -> str:
    """Validate optional diagram/image URLs (http(s), local /path, or raster base64 data URI)."""
    val = str(raw_url or "").strip()
    if not val:
        return ""
    if any(ch in val for ch in ("<", ">", '"', "'", "\n", "\r")):
        raise FormatValidationError("Image URL contains disallowed characters.")
    lower = val.lower()
    if lower.startswith(("javascript:", "vbscript:")):
        raise FormatValidationError("Disallowed image URL scheme.")
    if lower.startswith("data:"):
        if len(val) > 600_000:
            raise FormatValidationError("Embedded image data URL exceeds 600KB limit.")
        if not _SAFE_IMAGE_DATA_RE.match(val):
            raise FormatValidationError("Only base64 PNG, JPEG, GIF, or WebP data URIs are allowed.")
        return re.sub(r"\s+", "", val)
    if lower.startswith(("https://", "http://")):
        return val
    if val.startswith("/") and not val.startswith("//"):
        return val
    raise FormatValidationError("Image URL must start with https://, http://, /, or a safe base64 image URI.")


def _validate_question_dict(q: dict, expected_type: str | None = None) -> dict:
    q_type = str(q.get("question_type") or expected_type or "").strip().lower()
    if q_type not in VALID_TYPES:
        raise FormatValidationError(f"Invalid question_type '{q_type}'. Must be one of {VALID_TYPES}.")
    if expected_type and q_type != expected_type:
        raise FormatValidationError(
            f"Section enforces single question type '{expected_type}', but question has type '{q_type}'."
        )

    prompt = str(q.get("prompt") or "").strip()
    if not prompt:
        raise FormatValidationError("Question prompt cannot be empty.")

    options = normalize_options(q.get("options"), q_type)
    tolerance = float(q.get("tolerance") or 0.0)
    correct_answer = normalize_correct_answer(q.get("correct_answer"), q_type, options, tolerance=tolerance)

    marks = float(q["marks"]) if q.get("marks") not in (None, "") else None
    neg = float(q["negative_marks"]) if q.get("negative_marks") not in (None, "") else None
    if marks is not None and marks <= 0:
        raise FormatValidationError("Question marks must be positive.")
    if neg is not None and neg < 0:
        raise FormatValidationError("Negative marks cannot be less than 0.")

    prompt_alt = str(q.get("prompt_alt") or q.get("prompt_hi") or "").strip()
    options_alt = normalize_alt_options(q.get("options_alt") or q.get("options_hi"), options, q_type)
    secondary_language = str(
        q.get("secondary_language")
        or q.get("alt_language")
        or q.get("language_alt")
        or ("Hindi" if (prompt_alt or options_alt) else "")
    ).strip()
    solution_alt = str(q.get("solution_alt") or q.get("solution_hi") or "").strip()
    image_url = sanitize_image_url(q.get("image_url") or q.get("diagram_url") or "")

    return {
        "question_type": q_type,
        "prompt": prompt,
        "options": options,
        "correct_answer": correct_answer,
        "marks": marks,
        "negative_marks": neg,
        "difficulty": str(q.get("difficulty") or "Medium").strip() or "Medium",
        "topic": str(q.get("topic") or "").strip(),
        "solution": str(q.get("solution") or "").strip(),
        "image_url": image_url,
        "secondary_language": secondary_language,
        "prompt_alt": prompt_alt,
        "options_alt": options_alt,
        "solution_alt": solution_alt,
    }


def _validate_exam_meta(meta: dict) -> dict:
    title = str(meta.get("title") or "").strip()
    if not title:
        raise FormatValidationError("Exam title is required.")
    subject = str(meta.get("subject") or "General").strip() or "General"
    scope = str(meta.get("scope") or "Unit").strip()
    if scope not in VALID_SCOPES:
        raise FormatValidationError(f"Invalid scope '{scope}'. Must be one of {VALID_SCOPES}.")
    level = str(meta.get("level") or "Basic").strip()
    if level not in VALID_LEVELS:
        raise FormatValidationError(f"Invalid level '{level}'. Must be one of {VALID_LEVELS}.")
    timing_mode = str(meta.get("timing_mode") or "overall").strip()
    if timing_mode not in VALID_TIMING_MODES:
        raise FormatValidationError(f"Invalid timing_mode '{timing_mode}'. Must be one of {VALID_TIMING_MODES}.")
    raw_status = str(meta.get("status") or "draft").strip().lower()
    if raw_status not in VALID_STATUSES:
        raise FormatValidationError(f"Invalid status '{raw_status}'. Must be one of {VALID_STATUSES}.")
    status = normalize_exam_status(raw_status)
    target_category = str(meta.get("target_category") or meta.get("category") or "General").strip() or "General"

    return {
        "title": title,
        "description": str(meta.get("description") or "").strip(),
        "subject": subject,
        "scope": scope,
        "level": level,
        "timing_mode": timing_mode,
        "total_time_seconds": int(meta.get("total_time_seconds") or 0),
        "status": status,
        "target_category": target_category,
        "randomize_questions": bool(meta.get("randomize_questions", True)),
        "randomize_options": bool(meta.get("randomize_options", True)),
    }


def parse_json_payload(raw_text: str, default_section_type: str | None = None) -> dict:
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise FormatValidationError(f"Invalid JSON syntax: {exc}") from exc

    # Case 1: Array of questions or {"questions": [...]} for importing into an existing section
    if isinstance(data, list) or (isinstance(data, dict) and "questions" in data and "sections" not in data):
        q_list = data if isinstance(data, list) else data["questions"]
        if not isinstance(q_list, list) or not q_list:
            raise FormatValidationError("JSON questions list is empty.")
        inferred_type = default_section_type or str(q_list[0].get("question_type") or "").strip().lower()
        validated_qs = [_validate_question_dict(q, expected_type=inferred_type) for q in q_list]
        return {"mode": "questions_only", "question_type": inferred_type, "questions": validated_qs}

    # Case 2: Full Exam with sections
    if not isinstance(data, dict) or "sections" not in data:
        raise FormatValidationError("JSON must contain either 'sections' (full exam) or 'questions' (section import).")

    exam_meta = _validate_exam_meta(data.get("exam") or data)
    raw_sections = data.get("sections") or []
    if not isinstance(raw_sections, list) or not raw_sections:
        raise FormatValidationError("Exam JSON must contain at least one section.")

    sections = []
    for idx, s in enumerate(raw_sections):
        sec_title = str(s.get("title") or f"Section {idx+1}").strip()
        sec_type = str(s.get("question_type") or "").strip().lower()
        if sec_type not in VALID_TYPES:
            raise FormatValidationError(f"Section '{sec_title}' has invalid question_type '{sec_type}'.")
        marks_pq = float(s.get("marks_per_question") or 1.0)
        neg_pq = float(s.get("negative_marks") or 0.0)
        if marks_pq <= 0:
            raise FormatValidationError(f"Section '{sec_title}' marks_per_question must be > 0.")
        if neg_pq < 0:
            raise FormatValidationError(f"Section '{sec_title}' negative_marks cannot be < 0.")

        qs = [_validate_question_dict(q, expected_type=sec_type) for q in (s.get("questions") or [])]
        sections.append(
            {
                "title": sec_title,
                "description": str(s.get("description") or "").strip(),
                "question_type": sec_type,
                "time_limit_seconds": int(s.get("time_limit_seconds") or 0),
                "marks_per_question": marks_pq,
                "negative_marks": neg_pq,
                "questions_to_serve": max(0, int(s.get("questions_to_serve") or 0)),
                "questions": qs,
            }
        )

    return {"mode": "full_exam", "exam": exam_meta, "sections": sections}


def parse_csv_payload(raw_text: str, default_section_type: str | None = None, exam_meta_override: dict | None = None) -> dict:
    reader = csv.DictReader(io.StringIO(raw_text.strip()))
    if not reader.fieldnames:
        raise FormatValidationError("CSV file is empty or missing headers.")

    headers = {h.strip().lower() for h in reader.fieldnames if h}
    if "prompt" not in headers or "correct_answer" not in headers:
        raise FormatValidationError("CSV must include at least 'prompt' and 'correct_answer' columns.")

    rows = list(reader)
    if not rows:
        raise FormatValidationError("CSV contains headers but no question rows.")

    sections_map: dict[str, dict] = {}
    questions_only_mode = default_section_type is not None and "section_title" not in headers

    for row_num, raw_row in enumerate(rows, start=2):
        row = {(k.strip().lower() if k else ""): (v.strip() if v is not None else "") for k, v in raw_row.items()}
        sec_title = row.get("section_title") or "Section 1"
        q_type = (row.get("question_type") or default_section_type or "").lower()
        if q_type not in VALID_TYPES:
            raise FormatValidationError(f"CSV row {row_num}: invalid or missing question_type '{q_type}'.")

        opts = []
        opts_alt = []
        for letter, col in [("A", "option_a"), ("B", "option_b"), ("C", "option_c"), ("D", "option_d"), ("E", "option_e")]:
            if row.get(col):
                opts.append({"id": letter, "text": row[col]})
            alt_text = row.get(f"{col}_alt") or row.get(f"{col}_hi") or ""
            if alt_text:
                opts_alt.append({"id": letter, "text": alt_text})

        raw_options_alt = opts_alt or row.get("options_alt") or row.get("options_hi") or []
        q_dict = {
            "question_type": q_type,
            "prompt": row.get("prompt", ""),
            "options": opts if q_type in ("single_choice", "multi_choice") else [],
            "correct_answer": row.get("correct_answer", ""),
            "tolerance": float(row["tolerance"]) if row.get("tolerance") else 0.0,
            "marks": float(row["marks"]) if row.get("marks") else None,
            "negative_marks": float(row["negative_marks"]) if row.get("negative_marks") else None,
            "difficulty": row.get("difficulty") or "Medium",
            "topic": row.get("topic") or "",
            "solution": row.get("solution") or "",
            "image_url": row.get("image_url") or row.get("diagram_url") or "",
            "secondary_language": row.get("secondary_language") or row.get("alt_language") or "",
            "prompt_alt": row.get("prompt_alt") or row.get("prompt_hi") or "",
            "options_alt": raw_options_alt,
            "solution_alt": row.get("solution_alt") or row.get("solution_hi") or "",
        }

        if sec_title not in sections_map:
            sections_map[sec_title] = {
                "title": sec_title,
                "description": "",
                "question_type": q_type,
                "time_limit_seconds": int(row["section_time_sec"]) if row.get("section_time_sec") else 0,
                "marks_per_question": float(row["marks"]) if row.get("marks") else 1.0,
                "negative_marks": float(row["negative_marks"]) if row.get("negative_marks") else 0.0,
                "questions_to_serve": max(0, int(row["questions_to_serve"])) if row.get("questions_to_serve") else 0,
                "questions": [],
            }
        else:
            if sections_map[sec_title]["question_type"] != q_type:
                raise FormatValidationError(
                    f"CSV row {row_num}: section '{sec_title}' already has type '{sections_map[sec_title]['question_type']}', cannot mix '{q_type}'."
                )

        try:
            validated = _validate_question_dict(q_dict, expected_type=sections_map[sec_title]["question_type"])
        except FormatValidationError as exc:
            raise FormatValidationError(f"CSV row {row_num}: {exc}") from exc
        sections_map[sec_title]["questions"].append(validated)

    sections = list(sections_map.values())
    if questions_only_mode:
        return {
            "mode": "questions_only",
            "question_type": sections[0]["question_type"],
            "questions": [q for s in sections for q in s["questions"]],
        }

    exam_meta = _validate_exam_meta(
        exam_meta_override
        or {
            "title": "Imported CSV Assessment",
            "subject": "General",
            "scope": "Unit",
            "level": "Basic",
            "timing_mode": "overall",
            "total_time_seconds": 900,
            "status": "draft",
        }
    )
    return {"mode": "full_exam", "exam": exam_meta, "sections": sections}


def parse_txt_payload(raw_text: str, default_section_type: str | None = None) -> dict:
    """
    Parses Structured Text (.txt) exam markup:
    Blocks: [EXAM], [SECTION], [QUESTION]
    """
    lines = raw_text.replace("\r\n", "\n").split("\n")
    exam_data: dict = {}
    sections: list[dict] = []
    standalone_questions: list[dict] = []

    mode = None  # 'EXAM' | 'SECTION' | 'QUESTION'
    cur_sec: dict | None = None
    cur_q: dict | None = None
    last_multiline_key = None

    option_line_re = re.compile(r"^([A-E])[).:\]]\s+(.+)$", re.IGNORECASE)
    option_alt_line_re = re.compile(r"^([A-E])_(?:ALT|HI)[).:\]]\s+(.+)$", re.IGNORECASE)
    kv_re = re.compile(r"^([A-Z_]+)\s*:\s*(.*)$")

    def finalize_question():
        nonlocal cur_q
        if not cur_q:
            return
        if cur_sec is not None:
            validated = _validate_question_dict(cur_q, expected_type=cur_sec["question_type"])
            cur_sec["questions"].append(validated)
        else:
            exp_t = default_section_type or cur_q.get("question_type")
            validated = _validate_question_dict(cur_q, expected_type=exp_t)
            standalone_questions.append(validated)
        cur_q = None

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        upper = stripped.upper()
        if upper == "[EXAM]":
            finalize_question()
            mode = "EXAM"
            last_multiline_key = None
            continue
        if upper == "[SECTION]":
            finalize_question()
            mode = "SECTION"
            cur_sec = {
                "title": f"Section {len(sections) + 1}",
                "description": "",
                "question_type": "",
                "time_limit_seconds": 0,
                "marks_per_question": 1.0,
                "negative_marks": 0.0,
                "questions_to_serve": 0,
                "questions": [],
            }
            sections.append(cur_sec)
            last_multiline_key = None
            continue
        if upper == "[QUESTION]":
            finalize_question()
            mode = "QUESTION"
            cur_q = {"options": []}
            last_multiline_key = None
            continue

        if mode == "QUESTION" and cur_q is not None:
            opt_alt_m = option_alt_line_re.match(stripped)
            if opt_alt_m:
                cur_q.setdefault("options_alt", []).append({"id": opt_alt_m.group(1).upper(), "text": opt_alt_m.group(2).strip()})
                last_multiline_key = None
                continue
            opt_m = option_line_re.match(stripped)
            if opt_m:
                cur_q["options"].append({"id": opt_m.group(1).upper(), "text": opt_m.group(2).strip()})
                last_multiline_key = None
                continue

        kv_m = kv_re.match(stripped)
        if kv_m:
            key = kv_m.group(1).upper()
            val = kv_m.group(2).strip()
            last_multiline_key = None

            if mode == "EXAM":
                key_map = {
                    "TITLE": "title",
                    "DESCRIPTION": "description",
                    "SUBJECT": "subject",
                    "TARGET_CATEGORY": "target_category",
                    "CATEGORY": "target_category",
                    "SCOPE": "scope",
                    "LEVEL": "level",
                    "TIMING_MODE": "timing_mode",
                    "TOTAL_TIME": "total_time_seconds",
                    "STATUS": "status",
                }
                if key in key_map:
                    exam_data[key_map[key]] = val
                    if key == "DESCRIPTION":
                        last_multiline_key = "description"
                continue

            if mode == "SECTION" and cur_sec is not None:
                if key == "TITLE":
                    cur_sec["title"] = val
                elif key == "DESCRIPTION":
                    cur_sec["description"] = val
                    last_multiline_key = "description"
                elif key == "TYPE":
                    t = val.lower()
                    if t not in VALID_TYPES:
                        raise FormatValidationError(f"TXT line {line_no}: invalid section TYPE '{val}'.")
                    cur_sec["question_type"] = t
                elif key == "TIME_LIMIT":
                    cur_sec["time_limit_seconds"] = int(val or 0)
                elif key == "MARKS":
                    cur_sec["marks_per_question"] = float(val or 1.0)
                elif key == "NEGATIVE":
                    cur_sec["negative_marks"] = float(val or 0.0)
                elif key in ("POOL_COUNT", "QUESTIONS_TO_SERVE"):
                    cur_sec["questions_to_serve"] = max(0, int(val or 0))
                continue

            if mode == "QUESTION" and cur_q is not None:
                if key == "PROMPT":
                    cur_q["prompt"] = val
                    last_multiline_key = "prompt"
                elif key in ("PROMPT_ALT", "PROMPT_HI"):
                    cur_q["prompt_alt"] = val
                    last_multiline_key = "prompt_alt"
                elif key in ("ALT_LANG", "SECONDARY_LANGUAGE"):
                    cur_q["secondary_language"] = val
                elif key in ("OPTIONS_ALT", "OPTIONS_HI"):
                    cur_q["options_alt"] = val
                elif key == "TYPE":
                    cur_q["question_type"] = val.lower()
                elif key == "ANSWER":
                    cur_q["correct_answer"] = val
                elif key == "TOLERANCE":
                    cur_q["tolerance"] = float(val or 0.0)
                elif key == "MARKS":
                    cur_q["marks"] = float(val) if val else None
                elif key == "NEGATIVE":
                    cur_q["negative_marks"] = float(val) if val else None
                elif key == "DIFFICULTY":
                    cur_q["difficulty"] = val
                elif key == "TOPIC":
                    cur_q["topic"] = val
                elif key == "SOLUTION":
                    cur_q["solution"] = val
                    last_multiline_key = "solution"
                elif key in ("SOLUTION_ALT", "SOLUTION_HI"):
                    cur_q["solution_alt"] = val
                    last_multiline_key = "solution_alt"
                elif key in ("IMAGE", "IMAGE_URL", "DIAGRAM"):
                    cur_q["image_url"] = val
                continue

        # Continuation line for multiline PROMPT / SOLUTION / DESCRIPTION
        if last_multiline_key:
            if mode == "QUESTION" and cur_q is not None:
                cur_q[last_multiline_key] = (cur_q.get(last_multiline_key, "") + "\n" + stripped).strip()
            elif mode == "SECTION" and cur_sec is not None:
                cur_sec[last_multiline_key] = (cur_sec.get(last_multiline_key, "") + "\n" + stripped).strip()
            elif mode == "EXAM":
                exam_data[last_multiline_key] = (exam_data.get(last_multiline_key, "") + "\n" + stripped).strip()

    finalize_question()

    if sections:
        for sec in sections:
            if not sec["question_type"]:
                raise FormatValidationError(f"Section '{sec['title']}' is missing TYPE: directive.")
        exam_meta = _validate_exam_meta(exam_data)
        return {"mode": "full_exam", "exam": exam_meta, "sections": sections}

    if standalone_questions:
        q_t = default_section_type or standalone_questions[0]["question_type"]
        return {"mode": "questions_only", "question_type": q_t, "questions": standalone_questions}

    raise FormatValidationError("No [SECTION] or [QUESTION] blocks found in TXT input.")
