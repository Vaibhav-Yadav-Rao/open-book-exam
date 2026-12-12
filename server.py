"""Threaded HTTP REST API and static frontend server for Open Book Exam."""

import csv
import gzip
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import config
from auth import (
    create_session,
    get_user_by_token,
    hash_password,
    is_gmail,
    is_valid_email,
    revoke_session,
    serialize_user,
    utc_now_iso,
    verify_admin_setup_key,
    verify_google_id_token,
    verify_password,
)
from database import get_connection, get_db_path, init_db
from exam_engine import (
    admin_finish_attempt,
    admin_freeze_attempt,
    admin_resume_attempt,
    build_exam_question_analysis,
    build_pending_result_payload,
    evaluate_practice_session,
    freeze_attempt,
    get_all_exams_full_for_admin,
    get_attempt_analytics,
    get_attempt_concise_for_admin,
    get_attempt_live_status,
    get_exam_full,
    get_exam_leaderboard,
    get_frozen_attempts_for_admin,
    get_live_candidates_for_admin,
    get_user_attempt_status,
    get_user_notifications,
    is_exam_results_released,
    is_user_eligible_for_live,
    mark_notifications_read,
    recalculate_all_submitted_attempts,
    recalculate_exam_attempts,
    release_exam_results,
    save_attempt_progress,
    start_or_resume_attempt,
    start_practice_session,
    submit_attempt,
    sync_scheduled_result_releases,
)
from parsers import (
    FormatValidationError,
    STATUS_ALIAS_MAP,
    normalize_alt_options,
    normalize_correct_answer,
    normalize_exam_status,
    normalize_options,
    parse_csv_payload,
    parse_json_payload,
    parse_txt_payload,
    sanitize_image_url,
    VALID_TYPES,
)

STATIC_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"))
SAMPLE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_formats"))
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/x-icon", ".ico")
mimetypes.add_type("application/manifest+json", ".json")
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MB hard cap against memory DoS


def _assign_exam_code(conn, eid: int, custom_code: str | None = None, existing_code: str | None = None) -> str:
    """Assign and persist a unique uppercase Test ID (e.g. OBE-1001) on an exam row."""
    raw = str(custom_code or "").strip().upper()
    if raw:
        raw = re.sub(r"\s+", "-", raw)[:32]
        conflict = conn.execute(
            "SELECT id FROM exams WHERE UPPER(exam_code) = ? AND id != ?",
            (raw, eid),
        ).fetchone()
        if conflict:
            raise ValueError(f"Test ID '{raw}' is already assigned to another exam.")
        code = raw
    else:
        base = str(existing_code or "").strip().upper() or f"OBE-{1000 + int(eid)}"
        code = base
        suffix = 2
        while conn.execute("SELECT id FROM exams WHERE UPPER(exam_code) = ? AND id != ?", (code, eid)).fetchone():
            code = f"OBE-{1000 + int(eid)}-{suffix}"
            suffix += 1
    conn.execute("UPDATE exams SET exam_code = ? WHERE id = ?", (code, eid))
    return code


class PayloadTooLargeError(ValueError):
    """Raised when request Content-Length exceeds MAX_JSON_BODY_BYTES."""


class _AuthRateLimiter:
    """Thread-safe sliding-window rate limiter tracking failed authentication attempts per IP."""

    def __init__(self, max_failures: int = 15, window_seconds: int = 60):
        self._max_failures = max_failures
        self._window = window_seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def is_limited(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            entries = [t for t in self._failures.get(client_ip, []) if now - t < self._window]
            if entries:
                self._failures[client_ip] = entries
            else:
                self._failures.pop(client_ip, None)
            return len(entries) >= self._max_failures

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            entries = [t for t in self._failures.get(client_ip, []) if now - t < self._window]
            entries.append(now)
            self._failures[client_ip] = entries

    def reset(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)


_AUTH_LIMITER = _AuthRateLimiter(max_failures=15, window_seconds=60)
_DB_INIT_LOCK = threading.Lock()
_INITIALIZED_DB_PATHS: set[str] = set()


def _ensure_db_ready() -> None:
    """Lazily initialize and normalize the configured database once per path."""
    raw_path = get_db_path()
    db_key = raw_path if str(raw_path).startswith("turso:") else os.path.abspath(raw_path)
    if db_key in _INITIALIZED_DB_PATHS:
        return
    with _DB_INIT_LOCK:
        if db_key in _INITIALIZED_DB_PATHS:
            return
        init_db(raw_path)
        if not str(raw_path).startswith("turso:"):
            conn = get_connection(raw_path)
            try:
                has_submitted = conn.execute(
                    "SELECT 1 FROM attempts WHERE status = 'submitted' LIMIT 1"
                ).fetchone()
                if has_submitted:
                    recalculate_all_submitted_attempts(conn)
            finally:
                conn.close()
        _INITIALIZED_DB_PATHS.add(db_key)


def _is_safe_subpath(base_dir: str, candidate_path: str) -> bool:
    try:
        return os.path.commonpath([base_dir, os.path.abspath(candidate_path)]) == base_dir
    except ValueError:
        return False


def _apply_security_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
    handler.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    handler.send_header("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://accounts.google.com; "
        "style-src 'self' 'unsafe-inline' https://accounts.google.com; "
        "frame-src 'self' https://accounts.google.com; "
        "connect-src 'self' https://accounts.google.com https://oauth2.googleapis.com; "
        "img-src 'self' data: https:; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none';",
    )
    if str(handler.headers.get("X-Forwarded-Proto") or "").lower() == "https":
        handler.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")


def _maybe_gzip_payload(handler: BaseHTTPRequestHandler, data: bytes) -> tuple[bytes, bool]:
    if len(data) < 512:
        return data, False
    accept_enc = str(handler.headers.get("Accept-Encoding") or "").lower()
    if "gzip" not in accept_enc:
        return data, False
    try:
        compressed = gzip.compress(data, compresslevel=5)
        if len(compressed) < len(data):
            return compressed, True
    except Exception:
        pass
    return data, False


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict, extra_headers: dict | None = None) -> None:
    if getattr(handler, "_track_auth_rate", False):
        ip = getattr(handler, "_client_ip", "unknown")
        if status in (401, 403, 404):
            _AUTH_LIMITER.record_failure(ip)
        elif status in (200, 201):
            _AUTH_LIMITER.reset(ip)

    raw_body = json.dumps(payload).encode("utf-8")
    body, is_gz = _maybe_gzip_payload(handler, raw_body)
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if is_gz:
        handler.send_header("Content-Encoding", "gzip")
    handler.send_header("Cache-Control", "no-store")
    allowed_origin = config.get_allowed_cors_origin()
    if allowed_origin and handler.headers.get("Origin") == allowed_origin:
        handler.send_header("Access-Control-Allow-Origin", allowed_origin)
        handler.send_header("Vary", "Origin, Accept-Encoding" if is_gz else "Origin")
    elif is_gz:
        handler.send_header("Vary", "Accept-Encoding")
    if status == 429:
        handler.send_header("Retry-After", "60")
    if extra_headers:
        for hk, hv in extra_headers.items():
            handler.send_header(hk, hv)
    _apply_security_headers(handler)
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict:
    raw_len = handler.headers.get("Content-Length")
    if not raw_len:
        return {}
    try:
        length = int(raw_len)
    except ValueError as exc:
        raise ValueError("Invalid Content-Length header") from exc
    if length < 0:
        raise ValueError("Invalid negative Content-Length")
    if length == 0:
        return {}
    if length > MAX_JSON_BODY_BYTES:
        raise PayloadTooLargeError("Request payload exceeds maximum 2 MB limit.")
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Invalid JSON body: {exc}") from exc


def _extract_token(handler: BaseHTTPRequestHandler) -> str | None:
    auth_hdr = handler.headers.get("Authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return None


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        # Clean concise stdout logging
        sys.stdout.write(f"[{self.log_date_time_string()}] {format % args}\n")

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        allowed_origin = config.get_allowed_cors_origin()
        req_origin = self.headers.get("Origin")
        if allowed_origin and req_origin == allowed_origin:
            self.send_header("Access-Control-Allow-Origin", allowed_origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Vary", "Origin")
        _apply_security_headers(self)
        self.end_headers()

    def _parse_request_target(self) -> tuple[str, dict]:
        """Resolve path and query parameters, restoring paths forwarded via Vercel rewrites."""
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        query = parse_qs(parsed.query)
        if "__v_path" in query:
            v_raw = query.pop("__v_path", ["/"])[0] or "/"
            v_raw = "/" + v_raw.lstrip("/")
            v_parsed = urlparse(v_raw)
            path = v_parsed.path or "/"
            if v_parsed.query:
                for key, vals in parse_qs(v_parsed.query).items():
                    query.setdefault(key, []).extend(vals)
        return path, query

    def do_GET(self) -> None:
        path, query = self._parse_request_target()

        if path.startswith("/api/"):
            self._handle_api("GET", path, query)
        else:
            self._serve_static(path)

    def do_POST(self) -> None:
        path, query = self._parse_request_target()
        self._handle_api("POST", path, query)

    def do_PUT(self) -> None:
        path, query = self._parse_request_target()
        self._handle_api("PUT", path, query)

    def do_DELETE(self) -> None:
        path, query = self._parse_request_target()
        self._handle_api("DELETE", path, query)

    def _serve_static(self, path: str) -> None:
        clean_parts = [p for p in path.split("/") if p]
        if any(p in ("..", ".") or p.startswith(".") for p in clean_parts):
            _json_response(self, 404, {"error": "Not found"})
            return

        if path in ("/", ""):
            rel_path = "index.html"
        elif path.startswith("/samples/"):
            sample_name = os.path.basename(path[len("/samples/"):])
            full_sample = os.path.abspath(os.path.join(SAMPLE_DIR, sample_name))
            if not sample_name or not _is_safe_subpath(SAMPLE_DIR, full_sample) or not os.path.isfile(full_sample):
                _json_response(self, 404, {"error": "Sample file not found"})
                return
            with open(full_sample, "rb") as f:
                raw_data = f.read()
            data, is_gz = _maybe_gzip_payload(self, raw_data)
            ctype = mimetypes.guess_type(full_sample)[0] or "text/plain; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if is_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Disposition", f'attachment; filename="{sample_name}"')
            _apply_security_headers(self)
            self.end_headers()
            self.wfile.write(data)
            return
        else:
            rel_path = path.lstrip("/")

        target = os.path.abspath(os.path.join(STATIC_DIR, rel_path))
        if not _is_safe_subpath(STATIC_DIR, target) or not os.path.isfile(target):
            # SPA fallback to index.html for non-file paths
            target = os.path.join(STATIC_DIR, "index.html")
            if not os.path.isfile(target):
                _json_response(self, 404, {"error": "Frontend files not found"})
                return

        with open(target, "rb") as f:
            raw_data = f.read()
        data, is_gz = _maybe_gzip_payload(self, raw_data)
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        cache_ctl = "public, max-age=3600" if (rel_path.startswith("css/") or rel_path.startswith("js/")) else "no-cache"
        self.send_header("Cache-Control", cache_ctl)
        _apply_security_headers(self)
        self.end_headers()
        self.wfile.write(data)

    def _handle_api(self, method: str, path: str, query: dict) -> None:
        _ensure_db_ready()
        forwarded = self.headers.get("X-Forwarded-For", "") if os.environ.get("VERCEL") else ""
        self._client_ip = (
            forwarded.split(",")[0].strip()
            if forwarded
            else (self.client_address[0] if self.client_address else "unknown")
        )
        is_auth_attempt = method == "POST" and path in (
            "/api/auth/google",
            "/api/auth/gmail-signup",
            "/api/auth/gmail-login",
            "/api/auth/student-signup",
            "/api/auth/student-login",
            "/api/auth/admin-signup",
            "/api/auth/admin-login",
        )
        self._track_auth_rate = is_auth_attempt

        if is_auth_attempt and _AUTH_LIMITER.is_limited(self._client_ip):
            self._track_auth_rate = False
            return _json_response(
                self,
                429,
                {"error": "Too many failed authentication attempts. Please wait 60 seconds and try again."},
            )

        conn = get_connection()
        try:
            token = _extract_token(self)
            user = get_user_by_token(conn, token)
            body = _read_json_body(self) if method in ("POST", "PUT") else {}

            # --- HEALTH & CONFIG ROUTES ---
            if method == "GET" and path == "/api/health":
                return _json_response(self, 200, {"status": "ok"})
            if method == "GET" and path == "/api/auth/config":
                cid = config.get_google_client_id()
                return _json_response(self, 200, {"google_enabled": bool(cid), "google_client_id": cid})
            if method == "GET" and path == "/api/bootstrap":
                cid = config.get_google_client_id()
                notif_payload = get_user_notifications(conn, user["id"]) if user else {"notifications": [], "unread_count": 0}
                return _json_response(
                    self,
                    200,
                    {
                        "auth_config": {"google_enabled": bool(cid), "google_client_id": cid},
                        "user": user,
                        "notifications": notif_payload,
                        "public_data": self._build_public_exams_payload(conn, query, user),
                    },
                )

            # --- AUTH ROUTES ---
            if method == "POST" and path == "/api/auth/google":
                return self._auth_google(conn, body)
            if method == "POST" and path == "/api/auth/gmail-signup":
                return self._auth_gmail_signup(conn, body)
            if method == "POST" and path == "/api/auth/gmail-login":
                return self._auth_gmail_login(conn, body)
            if method == "POST" and path == "/api/auth/student-signup":
                return self._auth_student_signup(conn, body)
            if method == "POST" and path == "/api/auth/student-login":
                return self._auth_student_login(conn, body)
            if method == "POST" and path == "/api/auth/admin-signup":
                return self._auth_admin_signup(conn, body)
            if method == "POST" and path == "/api/auth/admin-login":
                return self._auth_admin_login(conn, body)
            if method == "POST" and path == "/api/auth/logout":
                revoke_session(conn, token)
                return _json_response(self, 200, {"ok": True})
            if method == "GET" and path == "/api/auth/me":
                if not user:
                    return _json_response(self, 401, {"error": "Not authenticated"})
                return _json_response(self, 200, {"user": user})

            # --- PUBLIC HOMEPAGE ROUTES ---
            if method == "GET" and path == "/api/public/exams":
                return self._public_exams(conn, query, user)

            # --- AUTHENTICATED USER ROUTES ---
            m_exam = re.fullmatch(r"/api/exams/(\d+)", path)
            if method == "GET" and m_exam:
                if not user:
                    return _json_response(self, 401, {"error": "Please sign in to inspect exam details"})
                return self._get_exam_briefing(conn, int(m_exam.group(1)), user)

            m_start = re.fullmatch(r"/api/exams/(\d+)/start", path)
            if method == "POST" and m_start:
                if not user:
                    return _json_response(self, 401, {"error": "Please sign in to take an exam"})
                if user["role"] == "admin":
                    return _json_response(self, 403, {"error": "Administrators cannot take exams. Use Exam Builder to edit questions and settings."})
                force_new = bool(body.get("force_new", False))
                payload = start_or_resume_attempt(conn, int(m_start.group(1)), user["id"], force_new=force_new)
                return _json_response(self, 200, payload)

            m_save = re.fullmatch(r"/api/attempts/(\d+)/save", path)
            if method == "POST" and m_save:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                save_res = save_attempt_progress(
                    conn,
                    int(m_save.group(1)),
                    user["id"],
                    answers=body.get("answers") or {},
                    review_flags=body.get("review_flags"),
                    question_times=body.get("question_times"),
                    section_times=body.get("section_times"),
                    total_time_spent_seconds=body.get("total_time_spent_seconds"),
                    proctor_warnings=body.get("proctor_warnings"),
                    current_section_index=body.get("current_section_index"),
                    current_question_index=body.get("current_question_index"),
                )
                return _json_response(self, 200, save_res)

            m_prac_start = re.fullmatch(r"/api/practice/(\d+)/start", path)
            if method == "POST" and m_prac_start:
                if not user:
                    return _json_response(self, 401, {"error": "Please sign in to practice exams"})
                if user["role"] == "admin":
                    return _json_response(self, 403, {"error": "Administrators cannot take exams. Use Exam Builder to edit questions and settings."})
                return _json_response(self, 200, start_practice_session(conn, int(m_prac_start.group(1)), user))

            m_prac_eval = re.fullmatch(r"/api/practice/(\d+)/evaluate", path)
            if method == "POST" and m_prac_eval:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                res = evaluate_practice_session(
                    conn,
                    int(m_prac_eval.group(1)),
                    user,
                    answers=body.get("answers") or {},
                    question_times=body.get("question_times"),
                    section_times=body.get("section_times"),
                    total_time_spent_seconds=body.get("total_time_spent_seconds"),
                    question_order=body.get("question_order"),
                    option_order=body.get("option_order"),
                )
                return _json_response(self, 200, res)

            m_submit = re.fullmatch(r"/api/attempts/(\d+)/submit", path)
            if method == "POST" and m_submit:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                res = submit_attempt(
                    conn,
                    int(m_submit.group(1)),
                    user["id"],
                    answers=body.get("answers"),
                    review_flags=body.get("review_flags"),
                    question_times=body.get("question_times"),
                    section_times=body.get("section_times"),
                    total_time_spent_seconds=body.get("total_time_spent_seconds"),
                    proctor_warnings=body.get("proctor_warnings"),
                    auto_submitted_reason=body.get("auto_submitted_reason"),
                )
                return _json_response(self, 200, res)

            m_freeze = re.fullmatch(r"/api/attempts/(\d+)/freeze", path)
            if method == "POST" and m_freeze:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                st = freeze_attempt(
                    conn,
                    int(m_freeze.group(1)),
                    user["id"],
                    reason=body.get("reason") or "Tab switching / Unfair means detected",
                    answers=body.get("answers"),
                    review_flags=body.get("review_flags"),
                    question_times=body.get("question_times"),
                    section_times=body.get("section_times"),
                    total_time_spent_seconds=body.get("total_time_spent_seconds"),
                    proctor_warnings=body.get("proctor_warnings"),
                    current_section_index=body.get("current_section_index"),
                    current_question_index=body.get("current_question_index"),
                )
                return _json_response(self, 200, st)

            m_status = re.fullmatch(r"/api/attempts/(\d+)/status", path)
            if method == "GET" and m_status:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                return _json_response(self, 200, get_attempt_live_status(conn, int(m_status.group(1)), user["id"]))

            m_result = re.fullmatch(r"/api/attempts/(\d+)/result", path)
            if method == "GET" and m_result:
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                sync_scheduled_result_releases(conn)
                att_id = int(m_result.group(1))
                att_row = conn.execute("SELECT * FROM attempts WHERE id = ?", (att_id,)).fetchone()
                if not att_row:
                    return _json_response(self, 404, {"error": "Attempt not found"})
                if att_row["user_id"] != user["id"] and user["role"] != "admin":
                    return _json_response(self, 403, {"error": "Access denied"})
                if att_row["status"] != "submitted":
                    return _json_response(self, 400, {"error": "Attempt is still in progress"})
                if user["role"] != "admin":
                    exam_cur = get_exam_full(conn, att_row["exam_id"], include_answers=False)
                    if not exam_cur or exam_cur.get("status") == "draft":
                        return _json_response(self, 403, {"error": "This exam is currently unpublished by the administrator."})
                    if not exam_cur.get("results_released", True):
                        return _json_response(self, 200, build_pending_result_payload(conn, exam_cur, att_row))
                return _json_response(self, 200, get_attempt_analytics(conn, att_id))

            if method == "GET" and path == "/api/notifications":
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                return _json_response(self, 200, get_user_notifications(conn, user["id"]))

            if method == "POST" and path == "/api/notifications/read":
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                unread = mark_notifications_read(conn, user["id"], body.get("notification_id"))
                return _json_response(self, 200, {"ok": True, "unread_count": unread})

            if method == "GET" and path == "/api/student/attempts":
                if not user:
                    return _json_response(self, 401, {"error": "Authentication required"})
                return self._student_attempts(conn, user["id"])

            # --- ADMIN ROUTES ---
            if path.startswith("/api/admin/"):
                if not user or user["role"] != "admin":
                    return _json_response(self, 403, {"error": "Admin privileges required"})
                return self._handle_admin_routes(conn, method, path, query, body, user)

            _json_response(self, 404, {"error": f"Unknown endpoint: {method} {path}"})

        except PayloadTooLargeError as exc:
            _json_response(self, 413, {"error": str(exc)})
        except FormatValidationError as exc:
            _json_response(self, 400, {"error": str(exc)})
        except PermissionError as exc:
            _json_response(self, 403, {"error": str(exc)})
        except ValueError as exc:
            _json_response(self, 400, {"error": str(exc)})
        except Exception as exc:
            sys.stderr.write(f"[ERROR] {method} {path}: {exc}\n")
            _json_response(self, 500, {"error": "Internal server error. Please try again later."})
        finally:
            self._track_auth_rate = False
            conn.close()

    # --- AUTH HANDLERS ---
    def _auth_google(self, conn, body: dict) -> None:
        credential = str(body.get("credential") or "").strip()
        custom_username = str(body.get("username") or "").strip()
        client_id = config.get_google_client_id()
        claims = verify_google_id_token(credential, client_id)
        email = claims["email"]
        display_name = custom_username if len(custom_username) >= 2 else claims["name"]

        row = conn.execute("SELECT * FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
        if row:
            if row["is_blocked"]:
                reason = row["block_reason"] or "Policy violation"
                return _json_response(self, 403, {"error": f"Your account has been blocked by the administrator ({reason})."})
            token = create_session(conn, row["id"])
            return _json_response(self, 200, {"token": token, "user": serialize_user(row)})

        conn.execute(
            """
            INSERT INTO users (role, username, email, student_id, password_hash, is_activated, class_name, section_name, campus_type, category_tag, created_at)
            VALUES ('gmail_user', ?, ?, NULL, NULL, 1, 'Open Learner', 'General', 'Outside', 'Google-Verified', ?)
            """,
            (display_name, email, utc_now_iso()),
        )
        uid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        token = create_session(conn, uid)
        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        _json_response(self, 201, {"token": token, "user": serialize_user(user_row)})

    def _auth_gmail_signup(self, conn, body: dict) -> None:
        username = str(body.get("username") or "").strip()
        gmail = str(body.get("gmail") or body.get("email") or "").strip().lower()
        password = str(body.get("password") or "").strip()

        if not username or len(username) < 2:
            return _json_response(self, 400, {"error": "Username must be at least 2 characters."})
        if not is_gmail(gmail):
            return _json_response(self, 400, {"error": "Please enter a valid @gmail.com address."})
        if len(password) < 6:
            return _json_response(self, 400, {"error": "Password must be at least 6 characters (or use Sign in with Google)."})

        existing = conn.execute("SELECT id FROM users WHERE LOWER(email) = ?", (gmail,)).fetchone()
        if existing:
            return _json_response(self, 409, {"error": "This Gmail address is already registered. Please log in."})

        pwd_hash = hash_password(password)
        conn.execute(
            """
            INSERT INTO users (role, username, email, student_id, password_hash, is_activated, class_name, section_name, campus_type, category_tag, created_at)
            VALUES ('gmail_user', ?, ?, NULL, ?, 1, 'Open Learner', 'General', 'Outside', 'Gmail-User', ?)
            """,
            (username, gmail, pwd_hash, utc_now_iso()),
        )
        uid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        token = create_session(conn, uid)
        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        _json_response(self, 201, {"token": token, "user": serialize_user(user_row)})

    def _auth_gmail_login(self, conn, body: dict) -> None:
        gmail = str(body.get("gmail") or body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")

        if not is_gmail(gmail):
            return _json_response(self, 400, {"error": "Please enter a valid @gmail.com address."})

        row = conn.execute("SELECT * FROM users WHERE LOWER(email) = ? AND role = 'gmail_user'", (gmail,)).fetchone()
        if not row:
            return _json_response(self, 404, {"error": "No Gmail account found. Please sign up first."})

        if row["is_blocked"]:
            reason = row["block_reason"] or "Policy violation"
            return _json_response(self, 403, {"error": f"Your account has been blocked by the administrator ({reason})."})
        if not row["password_hash"]:
            return _json_response(self, 401, {"error": "This account uses Google Sign-In. Please click the Google Sign-In button."})
        if not verify_password(password, row["password_hash"]):
            return _json_response(self, 401, {"error": "Incorrect password for this Gmail account."})
        token = create_session(conn, row["id"])
        _json_response(self, 200, {"token": token, "user": serialize_user(row)})

    def _auth_student_signup(self, conn, body: dict) -> None:
        student_id = str(body.get("student_id") or "").strip()
        full_name = str(body.get("full_name") or body.get("username") or "").strip()
        reg_key = str(body.get("registration_key") or "").strip()
        password = str(body.get("password") or "")

        if not student_id:
            return _json_response(self, 400, {"error": "Student ID is required."})
        if not full_name or len(full_name) < 2:
            return _json_response(self, 400, {"error": "Your Full Name is required (minimum 2 characters)."})
        if len(password) < 6:
            return _json_response(self, 400, {"error": "Password must be at least 6 characters."})

        row = conn.execute(
            "SELECT * FROM users WHERE UPPER(student_id) = UPPER(?) AND role = 'student'",
            (student_id,),
        ).fetchone()
        if not row:
            return _json_response(
                self,
                404,
                {"error": "Student ID not found in the admin registry. Only admin-registered students can sign up here."},
            )
        if row["is_blocked"]:
            reason = row["block_reason"] or "Policy violation"
            return _json_response(self, 403, {"error": f"Your Student ID has been blocked by the administrator ({reason})."})
        if row["is_activated"]:
            return _json_response(self, 409, {"error": "This Student ID is already activated. Please use Student Login."})

        expected_key = (row["registration_key"] or "").strip() if "registration_key" in row.keys() else ""
        if expected_key:
            if not reg_key or not hmac.compare_digest(reg_key.upper(), expected_key.upper()):
                return _json_response(self, 403, {"error": "Invalid Registration Key. Please enter the exact key provided by your administrator."})

        conn.execute(
            "UPDATE users SET username = ?, password_hash = ?, is_activated = 1 WHERE id = ?",
            (full_name, hash_password(password), row["id"]),
        )
        conn.commit()
        token = create_session(conn, row["id"])
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        _json_response(self, 200, {"token": token, "user": serialize_user(updated)})

    def _auth_student_login(self, conn, body: dict) -> None:
        student_id = str(body.get("student_id") or "").strip()
        password = str(body.get("password") or "")

        row = conn.execute(
            "SELECT * FROM users WHERE UPPER(student_id) = UPPER(?) AND role = 'student'",
            (student_id,),
        ).fetchone()
        if not row:
            return _json_response(self, 401, {"error": "Invalid Student ID or password."})
        if not row["is_activated"]:
            return _json_response(self, 403, {"error": "Student account not activated yet. Please complete Student Signup first."})
        if row["is_blocked"]:
            reason = row["block_reason"] or "Policy violation"
            return _json_response(self, 403, {"error": f"Your account has been blocked by the administrator ({reason})."})
        if not verify_password(password, row["password_hash"]):
            return _json_response(self, 401, {"error": "Invalid Student ID or password."})

        token = create_session(conn, row["id"])
        _json_response(self, 200, {"token": token, "user": serialize_user(row)})

    def _auth_admin_signup(self, conn, body: dict) -> None:
        username = str(body.get("username") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        admin_key = str(body.get("admin_key") or "").strip()

        if not verify_admin_setup_key(admin_key):
            return _json_response(self, 403, {"error": "Invalid Admin Authorization Key. Only authorized administrators may register."})
        if not username or len(username) < 2:
            return _json_response(self, 400, {"error": "Admin name is required."})
        if not is_valid_email(email):
            return _json_response(self, 400, {"error": "Valid email address is required."})
        if len(password) < 6:
            return _json_response(self, 400, {"error": "Admin password must be at least 6 characters."})

        existing = conn.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
        if existing:
            return _json_response(self, 409, {"error": "Email already registered."})

        conn.execute(
            """
            INSERT INTO users (role, username, email, student_id, password_hash, is_activated, class_name, section_name, campus_type, category_tag, created_at)
            VALUES ('admin', ?, ?, NULL, ?, 1, 'Faculty', 'Admin', 'In-Campus', 'Administrator', ?)
            """,
            (username, email, hash_password(password), utc_now_iso()),
        )
        uid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        token = create_session(conn, uid)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        _json_response(self, 201, {"token": token, "user": serialize_user(row)})

    def _auth_admin_login(self, conn, body: dict) -> None:
        identifier = str(body.get("email") or body.get("username") or "").strip().lower()
        password = str(body.get("password") or "")

        row = conn.execute(
            "SELECT * FROM users WHERE role = 'admin' AND (LOWER(email) = ? OR LOWER(username) = ?)",
            (identifier, identifier),
        ).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return _json_response(self, 401, {"error": "Invalid admin credentials."})

        token = create_session(conn, row["id"])
        _json_response(self, 200, {"token": token, "user": serialize_user(row)})

    def _resolve_release_settings(self, body: dict, existing=None) -> tuple[str, str, int]:
        ex_keys = set(existing.keys()) if existing else set()
        ex_mode = (existing["result_release_mode"] or "instant") if (existing and "result_release_mode" in ex_keys) else "instant"
        ex_at = (existing["result_release_at"] or "") if (existing and "result_release_at" in ex_keys) else ""
        ex_rel = bool(existing["results_released"]) if (existing and "results_released" in ex_keys) else True

        mode = str(body.get("result_release_mode", ex_mode) or "instant").strip().lower()
        if mode not in ("instant", "manual", "scheduled"):
            raise ValueError("Invalid result_release_mode. Use 'instant', 'manual', or 'scheduled'.")

        if mode == "instant":
            return "instant", "", 1

        if mode == "manual":
            if body.get("results_released") is not None:
                rel = 1 if body["results_released"] else 0
            elif existing and ex_mode == "manual":
                rel = 1 if ex_rel else 0
            else:
                rel = 0
            return "manual", "", rel

        # scheduled mode
        delay_raw = body.get("result_release_delay_minutes")
        if delay_raw not in (None, ""):
            delay_mins = max(1, int(delay_raw))
            rel_dt = datetime.now(timezone.utc) + timedelta(minutes=delay_mins)
            return "scheduled", rel_dt.isoformat(), 0

        raw_at = str(body.get("result_release_at") if body.get("result_release_at") is not None else ex_at).strip()
        if not raw_at:
            raise ValueError("Scheduled result release requires a release date/time or delay in minutes.")
        try:
            iso_norm = raw_at[:-1] + "+00:00" if raw_at.endswith("Z") else raw_at
            rel_dt = datetime.fromisoformat(iso_norm)
            if rel_dt.tzinfo is None:
                rel_dt = rel_dt.replace(tzinfo=timezone.utc)
        except Exception as exc:
            raise ValueError("Invalid result_release_at timestamp.") from exc
        rel_flag = 1 if datetime.now(timezone.utc) >= rel_dt else 0
        return "scheduled", rel_dt.astimezone(timezone.utc).isoformat(), rel_flag

    # --- PUBLIC / STUDENT HANDLERS ---
    def _build_public_exams_payload(self, conn, query: dict, user: dict | None) -> dict:
        sync_scheduled_result_releases(conn)
        clauses = ["e.status IN ('live', 'over')"]
        params = []

        subject = (query.get("subject") or [""])[0].strip()
        scope = (query.get("scope") or [""])[0].strip()
        level = (query.get("level") or [""])[0].strip()
        raw_status = (query.get("status") or [""])[0].strip().lower()
        mode = (query.get("mode") or [""])[0].strip().lower()
        target_cat = (query.get("target_category") or [""])[0].strip()
        search = (query.get("search") or [""])[0].strip().lower()

        if subject:
            clauses.append("e.subject = ?")
            params.append(subject)
        if scope:
            clauses.append("e.scope = ?")
            params.append(scope)
        if level:
            clauses.append("e.level = ?")
            params.append(level)
        if target_cat:
            clauses.append("LOWER(COALESCE(e.target_category, 'General')) = LOWER(?)")
            params.append(target_cat)
        if raw_status in STATUS_ALIAS_MAP and STATUS_ALIAS_MAP[raw_status] in ("live", "over"):
            clauses.append("e.status = ?")
            params.append(STATUS_ALIAS_MAP[raw_status])
        if search:
            clauses.append(
                "(LOWER(e.title) LIKE ? OR LOWER(e.description) LIKE ? OR LOWER(e.subject) LIKE ? OR LOWER(COALESCE(e.target_category, 'General')) LIKE ? OR LOWER(COALESCE(e.exam_code, '')) LIKE ? OR CAST(e.id AS TEXT) = ?)"
            )
            params.extend([f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%", search])

        where_sql = " AND ".join(clauses)
        rows = conn.execute(
            f"SELECT e.* FROM exams e WHERE {where_sql} ORDER BY CASE e.status WHEN 'live' THEN 0 ELSE 1 END, e.id DESC",
            params,
        ).fetchall()

        exam_ids = [r["id"] for r in rows]
        sections_by_exam: dict[int, list[dict]] = {}
        attempt_cnt_map: dict[int, int] = {}
        bilingual_map: dict[int, bool] = {}
        user_best_map: dict[int, dict] = {}

        user_override_map: dict[int, int] = {}
        user_used_map: dict[int, int] = {}
        user_inprog_set: set[int] = set()

        if exam_ids:
            placeholders = ",".join("?" for _ in exam_ids)
            sec_rows = conn.execute(
                f"""
                SELECT s.*,
                       COUNT(q.id) AS q_cnt,
                       COALESCE(SUM(COALESCE(q.marks, s.marks_per_question)), 0) AS sec_max_marks,
                       SUM(CASE WHEN COALESCE(q.prompt_alt,'') != '' OR COALESCE(q.options_alt_json,'[]') != '[]' THEN 1 ELSE 0 END) AS bi_cnt
                FROM sections s
                LEFT JOIN questions q ON q.section_id = s.id
                WHERE s.exam_id IN ({placeholders})
                GROUP BY s.id
                ORDER BY s.order_index ASC, s.id ASC
                """,
                exam_ids,
            ).fetchall()
            for sr in sec_rows:
                eid = sr["exam_id"]
                pool_count = int(sr["questions_to_serve"] or 0) if "questions_to_serve" in sr.keys() else 0
                pool_total = sr["q_cnt"] or 0
                served_cnt = min(pool_count, pool_total) if pool_count > 0 else pool_total
                raw_sec_max = float(sr["sec_max_marks"] or 0.0)
                if 0 < served_cnt < pool_total and pool_total > 0:
                    raw_sec_max = (raw_sec_max / pool_total) * served_cnt
                sections_by_exam.setdefault(eid, []).append(
                    {
                        "id": sr["id"],
                        "title": sr["title"],
                        "question_type": sr["question_type"],
                        "question_count": served_cnt,
                        "questions_to_serve": pool_count,
                        "pool_total_questions": pool_total,
                        "time_limit_seconds": sr["time_limit_seconds"] or 0,
                        "marks_per_question": sr["marks_per_question"],
                        "negative_marks": sr["negative_marks"],
                        "section_max_marks": round(raw_sec_max, 2),
                    }
                )
                if (sr["bi_cnt"] or 0) > 0:
                    bilingual_map[eid] = True

            for ar in conn.execute(
                f"SELECT exam_id, COUNT(*) AS cnt FROM attempts WHERE exam_id IN ({placeholders}) AND status = 'submitted' GROUP BY exam_id",
                exam_ids,
            ).fetchall():
                attempt_cnt_map[ar["exam_id"]] = ar["cnt"]

            if user:
                for ur in conn.execute(
                    f"""
                    SELECT a.id, a.exam_id, a.status, a.total_score, a.max_score, a.percentage, a.submitted_at
                    FROM attempts a
                    WHERE a.exam_id IN ({placeholders}) AND a.user_id = ?
                    ORDER BY a.total_score DESC, a.id DESC
                    """,
                    [*exam_ids, user["id"]],
                ).fetchall():
                    ueid = ur["exam_id"]
                    if ur["status"] == "in_progress":
                        user_inprog_set.add(ueid)
                    elif ur["status"] == "submitted":
                        user_used_map[ueid] = user_used_map.get(ueid, 0) + 1
                        if ueid not in user_best_map:
                            user_best_map[ueid] = {
                                "id": ur["id"],
                                "total_score": ur["total_score"],
                                "max_score": ur["max_score"],
                                "percentage": ur["percentage"],
                                "submitted_at": ur["submitted_at"],
                            }

                if user["role"] != "admin":
                    for ov in conn.execute(
                        f"SELECT exam_id, max_attempts FROM exam_user_attempt_limits WHERE exam_id IN ({placeholders}) AND user_id = ?",
                        [*exam_ids, user["id"]],
                    ).fetchall():
                        user_override_map[ov["exam_id"]] = int(ov["max_attempts"])
                    for dc in conn.execute(
                        f"SELECT exam_id, deleted_attempts_count FROM user_exam_attempt_counters WHERE exam_id IN ({placeholders}) AND user_id = ?",
                        [*exam_ids, user["id"]],
                    ).fetchall():
                        user_used_map[dc["exam_id"]] = user_used_map.get(dc["exam_id"], 0) + int(dc["deleted_attempts_count"] or 0)

        exams_out = []
        for r in rows:
            eid = r["id"]
            r_keys = set(r.keys())
            secs = sections_by_exam.get(eid, [])
            total_marks = round(sum(s["section_max_marks"] for s in secs), 2)
            total_questions = sum(s["question_count"] for s in secs)
            effective_total_time = r["total_time_seconds"] or 0
            if r["timing_mode"] == "per_section":
                effective_total_time = sum(s["time_limit_seconds"] or 0 for s in secs)
            elif r["timing_mode"] == "unrestricted":
                effective_total_time = 0
            target_category = (r["target_category"] or "General") if "target_category" in r_keys else "General"
            lifecycle = {"draft": "unpublished", "live": "live", "over": "attempted"}.get(r["status"], "unpublished")
            rel_mode = (r["result_release_mode"] or "instant") if "result_release_mode" in r_keys else "instant"
            rel_at = (r["result_release_at"] or "") if "result_release_at" in r_keys else ""
            rel_ok = is_exam_results_released(r)
            def_lim = int(r["max_attempts"]) if "max_attempts" in r_keys else 1

            exam_code = (r["exam_code"] or f"OBE-{1000 + eid}") if "exam_code" in r_keys else f"OBE-{1000 + eid}"

            full = {
                "id": eid,
                "exam_code": exam_code,
                "title": r["title"],
                "description": r["description"] or "",
                "subject": r["subject"],
                "scope": r["scope"],
                "level": r["level"],
                "timing_mode": r["timing_mode"],
                "total_time_seconds": effective_total_time,
                "status": r["status"],
                "lifecycle": lifecycle,
                "target_category": target_category,
                "randomize_questions": bool(r["randomize_questions"]),
                "randomize_options": bool(r["randomize_options"]),
                "max_attempts": def_lim,
                "result_release_mode": rel_mode,
                "result_release_at": rel_at,
                "results_released": rel_ok,
                "total_marks": total_marks,
                "total_questions": total_questions,
                "section_count": len(secs),
                "sections": secs,
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            live_eligible = is_user_eligible_for_live(full, user)
            bucket = "live" if (full["status"] == "live" and live_eligible) else "practice"
            if mode == "live" and bucket != "live":
                continue
            if mode == "practice" and bucket != "practice":
                continue

            full["attempt_count"] = attempt_cnt_map.get(eid, 0)
            best_entry = user_best_map.get(eid)
            if best_entry and not rel_ok and (not user or user["role"] != "admin"):
                best_entry = {
                    "id": best_entry["id"],
                    "results_released": False,
                    "total_score": None,
                    "max_score": None,
                    "percentage": None,
                    "submitted_at": best_entry["submitted_at"],
                }
            elif best_entry:
                best_entry = {**best_entry, "results_released": True}
            full["user_best_attempt"] = best_entry
            full["has_bilingual"] = bool(bilingual_map.get(eid, False))
            full["is_live_eligible"] = live_eligible
            full["effective_student_bucket"] = bucket
            if user and user["role"] != "admin":
                has_ov = eid in user_override_map
                eff_lim = user_override_map[eid] if has_ov else def_lim
                used = user_used_map.get(eid, 0)
                full["attempt_status"] = {
                    "max_attempts": eff_lim,
                    "exam_default_attempts": def_lim,
                    "has_override": has_ov,
                    "used_attempts": used,
                    "remaining_attempts": None if eff_lim == 0 else max(0, eff_lim - used),
                    "has_in_progress": eid in user_inprog_set,
                    "can_start_new": (eff_lim == 0) or (used < eff_lim),
                }
            exams_out.append(full)

        subjects = [r[0] for r in conn.execute("SELECT DISTINCT subject FROM exams WHERE status IN ('live','over') ORDER BY subject").fetchall()]
        categories = [r[0] for r in conn.execute("SELECT DISTINCT COALESCE(target_category, 'General') FROM exams WHERE status IN ('live','over') ORDER BY 1").fetchall()]
        stat_row = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM exams WHERE status = 'live') AS live_exams,
                (SELECT COUNT(*) FROM exams WHERE status = 'over') AS attempted_exams,
                (SELECT COUNT(*) FROM questions q JOIN exams e ON e.id = q.exam_id WHERE e.status IN ('live','over')) AS total_questions,
                (SELECT COUNT(*) FROM attempts WHERE status = 'submitted') AS total_attempts,
                (SELECT COUNT(*) FROM users WHERE role IN ('student','gmail_user') AND is_activated = 1) AS total_candidates
            """
        ).fetchone()
        stats = dict(stat_row) if stat_row else {
            "live_exams": 0, "attempted_exams": 0, "total_questions": 0, "total_attempts": 0, "total_candidates": 0
        }
        return {"exams": exams_out, "subjects": subjects, "categories": categories, "stats": stats}

    def _public_exams(self, conn, query: dict, user: dict | None) -> None:
        _json_response(self, 200, self._build_public_exams_payload(conn, query, user))

    def _get_exam_briefing(self, conn, exam_id: int, user: dict) -> None:
        sync_scheduled_result_releases(conn)
        full = get_exam_full(conn, exam_id, include_answers=False)
        if not full or (full["status"] == "draft" and user["role"] != "admin"):
            return _json_response(self, 404, {"error": "Exam not found"})

        for s in full["sections"]:
            s.pop("questions", None)

        rel_ok = full.get("results_released", True) or (user["role"] == "admin")
        my_attempts = []
        for r in conn.execute(
            "SELECT id, status, total_score, max_score, percentage, total_time_spent_seconds, started_at, submitted_at FROM attempts WHERE exam_id = ? AND user_id = ? ORDER BY id DESC",
            (exam_id, user["id"]),
        ).fetchall():
            d = dict(r)
            if d["status"] == "submitted" and not rel_ok:
                d["results_released"] = False
                d["total_score"] = None
                d["max_score"] = None
                d["percentage"] = None
            else:
                d["results_released"] = True
            my_attempts.append(d)
        leaderboard = get_exam_leaderboard(conn, exam_id)[:10] if rel_ok else []
        full["my_attempts"] = my_attempts
        full["top_leaderboard"] = leaderboard
        full["is_live_eligible"] = is_user_eligible_for_live(full, user)
        if user["role"] != "admin":
            full["attempt_status"] = get_user_attempt_status(conn, exam_id, user["id"])
        _json_response(self, 200, {"exam": full})

    def _student_attempts(self, conn, user_id: int) -> None:
        sync_scheduled_result_releases(conn)
        rows = conn.execute(
            """
            SELECT a.*, e.exam_code, e.title AS exam_title, e.subject, e.scope, e.level, e.status AS exam_status,
                   e.result_release_mode, e.result_release_at, e.results_released,
                   COALESCE(e.target_category, 'General') AS exam_target_category
            FROM attempts a
            JOIN exams e ON e.id = a.exam_id
            WHERE a.user_id = ? AND e.status != 'draft'
            ORDER BY a.id DESC
            """,
            (user_id,),
        ).fetchall()
        boards_cache: dict[int, list[dict]] = {}
        out = []
        for r in rows:
            d = dict(r)
            d["exam_code"] = (d.get("exam_code") or f"OBE-{1000 + d['exam_id']}")
            d["exam_lifecycle"] = {"draft": "unpublished", "live": "live", "over": "attempted"}.get(r["exam_status"], "unpublished")
            rel_ok = is_exam_results_released(r)
            d["results_released"] = rel_ok
            if r["status"] == "submitted":
                if rel_ok:
                    eid = r["exam_id"]
                    if eid not in boards_cache:
                        boards_cache[eid] = get_exam_leaderboard(conn, eid)
                    board = boards_cache[eid]
                    d["rank"] = next((x["rank"] for x in board if x["user_id"] == user_id), None)
                    d["total_candidates"] = len(board)
                else:
                    d["total_score"] = None
                    d["max_score"] = None
                    d["percentage"] = None
                    d["rank"] = None
                    d["total_candidates"] = None
            out.append(d)
        _json_response(self, 200, {"attempts": out})

    # --- ADMIN ROUTES ---
    def _handle_admin_routes(self, conn, method: str, path: str, query: dict, body: dict, user: dict) -> None:
        if method == "GET" and path == "/api/admin/overview":
            sync_scheduled_result_releases(conn)
            stat_row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM exams) AS total_exams,
                    (SELECT COUNT(*) FROM exams WHERE status = 'live') AS live_exams,
                    (SELECT COUNT(*) FROM exams WHERE status = 'draft') AS draft_exams,
                    (SELECT COUNT(*) FROM exams WHERE status = 'over') AS over_exams,
                    (SELECT COUNT(*) FROM attempts a JOIN exams e ON e.id = a.exam_id WHERE a.status = 'in_progress' AND e.status = 'live') AS live_in_progress,
                    (SELECT COUNT(*) FROM questions) AS total_questions,
                    (SELECT COUNT(*) FROM users WHERE role = 'student') AS students_total,
                    (SELECT COUNT(*) FROM users WHERE role = 'student' AND is_activated = 1) AS students_activated,
                    (SELECT COUNT(*) FROM users WHERE role = 'student' AND is_activated = 0) AS students_pending,
                    (SELECT COUNT(*) FROM users WHERE role = 'gmail_user') AS gmail_users,
                    (SELECT COUNT(*) FROM attempts WHERE status = 'submitted') AS total_attempts
                """
            ).fetchone()
            stats = dict(stat_row)
            stats["unpublished_exams"] = stats["draft_exams"]
            stats["attempted_exams"] = stats["over_exams"]
            recent = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT a.id, a.total_score, a.max_score, a.percentage, a.submitted_at, a.total_time_spent_seconds,
                           u.username, u.role, u.student_id, u.campus_type, e.title AS exam_title
                    FROM attempts a
                    JOIN users u ON u.id = a.user_id
                    JOIN exams e ON e.id = a.exam_id
                    WHERE a.status = 'submitted'
                    ORDER BY a.submitted_at DESC LIMIT 12
                    """
                ).fetchall()
            ]
            return _json_response(self, 200, {"stats": stats, "recent_attempts": recent})

        if method == "GET" and path == "/api/admin/exams":
            exams = get_all_exams_full_for_admin(conn)
            sub_rows = [dict(s) for s in conn.execute("SELECT * FROM subjects ORDER BY name ASC").fetchall()]
            return _json_response(self, 200, {"exams": exams, "subjects": sub_rows})

        if method == "GET" and path == "/api/admin/subjects":
            return self._admin_list_subjects(conn)
        if method == "POST" and path == "/api/admin/subjects":
            return self._admin_create_subject(conn, body)
        m_sub = re.fullmatch(r"/api/admin/subjects/(\d+)", path)
        if m_sub and method == "DELETE":
            sid = int(m_sub.group(1))
            conn.execute("DELETE FROM subjects WHERE id = ?", (sid,))
            conn.commit()
            return self._admin_list_subjects(conn)

        m_adm_export = re.fullmatch(r"/api/admin/exams/(\d+)/export", path)
        if m_adm_export and method == "GET":
            return self._admin_export_exam_json(conn, int(m_adm_export.group(1)))

        m_adm_clone = re.fullmatch(r"/api/admin/exams/(\d+)/clone", path)
        if m_adm_clone and method == "POST":
            return self._admin_clone_exam(conn, int(m_adm_clone.group(1)), user["id"])

        m_adm_rel = re.fullmatch(r"/api/admin/exams/(\d+)/release-results", path)
        if m_adm_rel and method == "POST":
            eid = int(m_adm_rel.group(1))
            ex = conn.execute("SELECT id FROM exams WHERE id = ?", (eid,)).fetchone()
            if not ex:
                return _json_response(self, 404, {"error": "Exam not found"})
            notified_cnt = release_exam_results(conn, eid)
            return _json_response(
                self,
                200,
                {"ok": True, "notified_count": notified_cnt, "exam": get_exam_full(conn, eid, include_answers=True)},
            )

        m_adm_exam = re.fullmatch(r"/api/admin/exams/(\d+)", path)
        if m_adm_exam:
            eid = int(m_adm_exam.group(1))
            if method == "GET":
                ex = get_exam_full(conn, eid, include_answers=True)
                if not ex:
                    return _json_response(self, 404, {"error": "Exam not found"})
                return _json_response(self, 200, {"exam": ex})
            if method == "PUT":
                return self._admin_update_exam(conn, eid, body)
            if method == "DELETE":
                conn.execute("DELETE FROM notifications WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM user_exam_attempt_counters WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM attempt_answers WHERE attempt_id IN (SELECT id FROM attempts WHERE exam_id = ?)", (eid,))
                conn.execute("DELETE FROM attempts WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM exam_user_attempt_limits WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM questions WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM sections WHERE exam_id = ?", (eid,))
                conn.execute("DELETE FROM exams WHERE id = ?", (eid,))
                conn.commit()
                return _json_response(self, 200, {"ok": True})

        if method == "POST" and path == "/api/admin/exams":
            return self._admin_create_exam(conn, body, user["id"])

        m_add_sec = re.fullmatch(r"/api/admin/exams/(\d+)/sections", path)
        if method == "POST" and m_add_sec:
            return self._admin_add_section(conn, int(m_add_sec.group(1)), body)

        m_sec = re.fullmatch(r"/api/admin/sections/(\d+)", path)
        if m_sec:
            sid = int(m_sec.group(1))
            if method == "PUT":
                return self._admin_update_section(conn, sid, body)
            if method == "DELETE":
                sec_row = conn.execute("SELECT exam_id FROM sections WHERE id = ?", (sid,)).fetchone()
                conn.execute("DELETE FROM sections WHERE id = ?", (sid,))
                conn.commit()
                if sec_row:
                    recalculate_exam_attempts(conn, sec_row["exam_id"])
                return _json_response(self, 200, {"ok": True})

        m_sec_q = re.fullmatch(r"/api/admin/sections/(\d+)/questions", path)
        if method == "POST" and m_sec_q:
            return self._admin_add_question(conn, int(m_sec_q.group(1)), body)

        m_q = re.fullmatch(r"/api/admin/questions/(\d+)", path)
        if m_q:
            qid = int(m_q.group(1))
            if method == "PUT":
                return self._admin_update_question(conn, qid, body)
            if method == "DELETE":
                q_row = conn.execute("SELECT exam_id FROM questions WHERE id = ?", (qid,)).fetchone()
                conn.execute("DELETE FROM questions WHERE id = ?", (qid,))
                conn.commit()
                if q_row:
                    recalculate_exam_attempts(conn, q_row["exam_id"])
                return _json_response(self, 200, {"ok": True})

        if method == "POST" and path == "/api/admin/import/preview":
            return self._admin_import(conn, body, commit=False, admin_id=user["id"])
        if method == "POST" and path == "/api/admin/import/commit":
            return self._admin_import(conn, body, commit=True, admin_id=user["id"])

        if method == "GET" and path == "/api/admin/students":
            return self._admin_list_students(conn, query)
        if method == "POST" and path == "/api/admin/students":
            return self._admin_create_student(conn, body)
        if method == "POST" and path == "/api/admin/students/bulk":
            return self._admin_bulk_students(conn, body)

        m_stu = re.fullmatch(r"/api/admin/students/(\d+)", path)
        if m_stu:
            uid = int(m_stu.group(1))
            if method == "PUT":
                return self._admin_update_student(conn, uid, body)
            if method == "DELETE":
                conn.execute("DELETE FROM users WHERE id = ? AND role != 'admin'", (uid,))
                conn.commit()
                return _json_response(self, 200, {"ok": True})

        m_ana = re.fullmatch(r"/api/admin/analytics/exams/(\d+)", path)
        if method == "GET" and m_ana:
            return self._admin_exam_analytics(conn, int(m_ana.group(1)), query)

        m_lim = re.fullmatch(r"/api/admin/exams/(\d+)/attempt-limits", path)
        if m_lim:
            eid = int(m_lim.group(1))
            if method == "GET":
                return self._admin_get_attempt_limits(conn, eid)
            if method == "PUT":
                return self._admin_update_attempt_limits(conn, eid, body)

        if method == "GET" and path == "/api/admin/badges":
            badge_row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM attempts WHERE status = 'in_progress' AND is_frozen = 1) AS frozen_count,
                    (SELECT COUNT(*) FROM attempts a JOIN exams e ON e.id = a.exam_id WHERE a.status = 'in_progress' AND e.status = 'live') AS live_candidates_count
                """
            ).fetchone()
            return _json_response(
                self,
                200,
                {
                    "frozen_count": int(badge_row["frozen_count"] or 0),
                    "live_candidates_count": int(badge_row["live_candidates_count"] or 0),
                },
            )

        if method == "GET" and path == "/api/admin/proctoring":
            return _json_response(self, 200, get_frozen_attempts_for_admin(conn))

        if method == "GET" and path == "/api/admin/live-candidates":
            return _json_response(self, 200, {"candidates": get_live_candidates_for_admin(conn)})

        m_concise = re.fullmatch(r"/api/admin/attempts/(\d+)/concise", path)
        if method == "GET" and m_concise:
            concise = get_attempt_concise_for_admin(conn, int(m_concise.group(1)))
            if not concise:
                return _json_response(self, 404, {"error": "Attempt not found"})
            return _json_response(self, 200, concise)

        m_res_att = re.fullmatch(r"/api/admin/attempts/(\d+)/resume", path)
        if method == "POST" and m_res_att:
            return _json_response(self, 200, admin_resume_attempt(conn, int(m_res_att.group(1))))

        m_frz_att = re.fullmatch(r"/api/admin/attempts/(\d+)/freeze", path)
        if method == "POST" and m_frz_att:
            return _json_response(self, 200, admin_freeze_attempt(conn, int(m_frz_att.group(1)), reason=body.get("reason")))

        m_fin_att = re.fullmatch(r"/api/admin/attempts/(\d+)/finish", path)
        if method == "POST" and m_fin_att:
            return _json_response(self, 200, admin_finish_attempt(conn, int(m_fin_att.group(1))))

        _json_response(self, 404, {"error": f"Unknown admin endpoint: {method} {path}"})

    def _admin_export_exam_json(self, conn, exam_id: int) -> None:
        ex = get_exam_full(conn, exam_id, include_answers=True)
        if not ex:
            return _json_response(self, 404, {"error": "Exam not found"})

        sections_out = []
        for s in ex.get("sections", []):
            qs_out = []
            for q in s.get("questions", []):
                q_obj = {
                    "question_type": q["question_type"],
                    "prompt": q["prompt"],
                    "correct_answer": q["correct_answer"],
                    "difficulty": q.get("difficulty", "Medium"),
                    "topic": q.get("topic", ""),
                    "solution": q.get("solution", ""),
                }
                if q["question_type"] in ("single_choice", "multi_choice"):
                    q_obj["options"] = [o["text"] for o in q.get("options", [])]
                if q.get("marks") is not None:
                    q_obj["marks"] = q["marks"]
                if q.get("negative_marks") is not None:
                    q_obj["negative_marks"] = q["negative_marks"]
                if q.get("image_url"):
                    q_obj["image_url"] = q["image_url"]
                if q.get("has_alt_language") or q.get("prompt_alt") or q.get("options_alt") or q.get("solution_alt"):
                    q_obj["secondary_language"] = q.get("secondary_language") or "Hindi"
                    if q.get("prompt_alt"):
                        q_obj["prompt_alt"] = q["prompt_alt"]
                    if q.get("options_alt"):
                        q_obj["options_alt"] = [o["text"] for o in q["options_alt"]]
                    if q.get("solution_alt"):
                        q_obj["solution_alt"] = q["solution_alt"]
                qs_out.append(q_obj)

            sec_out = {
                "title": s["title"],
                "description": s.get("description", ""),
                "question_type": s["question_type"],
                "time_limit_seconds": s.get("time_limit_seconds", 0),
                "marks_per_question": s.get("marks_per_question", 1.0),
                "negative_marks": s.get("negative_marks", 0.0),
                "questions": qs_out,
            }
            if (s.get("questions_to_serve") or 0) > 0:
                sec_out["questions_to_serve"] = int(s["questions_to_serve"])
            sections_out.append(sec_out)

        payload = {
            "exam": {
                "exam_code": ex.get("exam_code", f"OBE-{1000 + exam_id}"),
                "title": ex["title"],
                "description": ex.get("description", ""),
                "subject": ex["subject"],
                "target_category": ex.get("target_category", "General"),
                "scope": ex["scope"],
                "level": ex["level"],
                "timing_mode": ex["timing_mode"],
                "total_time_seconds": ex.get("total_time_seconds", 0),
                "status": ex.get("status", "draft"),
                "max_attempts": ex.get("max_attempts", 1),
                "result_release_mode": ex.get("result_release_mode", "instant"),
                "result_release_at": ex.get("result_release_at", ""),
                "randomize_questions": bool(ex.get("randomize_questions", True)),
                "randomize_options": bool(ex.get("randomize_options", True)),
            },
            "sections": sections_out,
        }
        slug = re.sub(r"[^a-z0-9]+", "_", ex["title"].lower()).strip("_") or f"exam_{exam_id}"
        _json_response(
            self,
            200,
            payload,
            extra_headers={"Content-Disposition": f'attachment; filename="{slug}.json"'},
        )

    def _admin_clone_exam(self, conn, exam_id: int, admin_id: int) -> None:
        src = get_exam_full(conn, exam_id, include_answers=True)
        if not src:
            return _json_response(self, 404, {"error": "Exam not found"})

        now = utc_now_iso()
        copy_title = f"{src['title']} (Copy)"
        rel_mode = src.get("result_release_mode", "instant")
        rel_at = src.get("result_release_at", "")
        rel_flag = 1 if rel_mode == "instant" else 0
        conn.execute(
            """
            INSERT INTO exams (title, description, subject, scope, level, timing_mode, total_time_seconds, status, target_category, randomize_questions, randomize_options, max_attempts, result_release_mode, result_release_at, results_released, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                copy_title,
                src.get("description", ""),
                src["subject"],
                src["scope"],
                src["level"],
                src["timing_mode"],
                int(src.get("total_time_seconds") or 0),
                src.get("target_category", "General"),
                1 if src.get("randomize_questions", True) else 0,
                1 if src.get("randomize_options", True) else 0,
                int(src.get("max_attempts", 1)),
                rel_mode,
                rel_at,
                rel_flag,
                admin_id,
                now,
                now,
            ),
        )
        new_eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        _assign_exam_code(conn, new_eid)

        q_insert_sql = """
            INSERT INTO questions (section_id, exam_id, question_type, prompt, image_url, options_json, correct_answer_json, marks, negative_marks, difficulty, topic, solution, secondary_language, prompt_alt, options_alt_json, solution_alt, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        for idx, s in enumerate(src.get("sections", [])):
            conn.execute(
                """
                INSERT INTO sections (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks, questions_to_serve)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_eid,
                    s["title"],
                    s.get("description", ""),
                    s["question_type"],
                    idx,
                    int(s.get("time_limit_seconds") or 0),
                    float(s.get("marks_per_question") or 1.0),
                    float(s.get("negative_marks") or 0.0),
                    max(0, int(s.get("questions_to_serve") or 0)),
                ),
            )
            new_sid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            q_batch = []
            for q in s.get("questions", []):
                clean_opts = [{"id": o["id"], "text": o["text"]} for o in (q.get("options") or [])]
                q_batch.append(
                    (
                        new_sid,
                        new_eid,
                        q["question_type"],
                        q["prompt"],
                        q.get("image_url", ""),
                        json.dumps(clean_opts),
                        json.dumps(q["correct_answer"]),
                        q.get("marks"),
                        q.get("negative_marks"),
                        q.get("difficulty", "Medium"),
                        q.get("topic", ""),
                        q.get("solution", ""),
                        q.get("secondary_language", ""),
                        q.get("prompt_alt", ""),
                        json.dumps(q.get("options_alt", [])),
                        q.get("solution_alt", ""),
                        now,
                    )
                )
            if q_batch:
                conn.executemany(q_insert_sql, q_batch)

        conn.commit()
        _json_response(self, 201, {"exam": get_exam_full(conn, new_eid, include_answers=True)})

    def _admin_create_exam(self, conn, body: dict, admin_id: int) -> None:
        title = str(body.get("title") or "").strip()
        if not title:
            return _json_response(self, 400, {"error": "Exam title is required."})
        subject = str(body.get("subject") or "General").strip() or "General"
        scope = body.get("scope") or "Unit"
        level = body.get("level") or "Basic"
        timing_mode = body.get("timing_mode") or "overall"
        total_time_seconds = int(body.get("total_time_seconds") or 0)
        status = normalize_exam_status(body.get("status"), default="draft")
        target_category = str(body.get("target_category") or "General").strip() or "General"
        rand_q = 1 if body.get("randomize_questions", True) else 0
        rand_o = 1 if body.get("randomize_options", True) else 0
        max_attempts = max(0, int(body.get("max_attempts", 1)))
        rel_mode, rel_at, rel_flag = self._resolve_release_settings(body)
        now = utc_now_iso()

        conn.execute(
            """
            INSERT INTO exams (title, description, subject, scope, level, timing_mode, total_time_seconds, status, target_category, randomize_questions, randomize_options, max_attempts, result_release_mode, result_release_at, results_released, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, str(body.get("description") or "").strip(), subject, scope, level, timing_mode, total_time_seconds, status, target_category, rand_q, rand_o, max_attempts, rel_mode, rel_at, rel_flag, admin_id, now, now),
        )
        eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        _assign_exam_code(conn, eid, body.get("exam_code"))

        for idx, sec in enumerate(body.get("sections") or []):
            q_type = sec.get("question_type") or "single_choice"
            if q_type not in VALID_TYPES:
                raise ValueError(f"Invalid section question_type '{q_type}'")
            conn.execute(
                """
                INSERT INTO sections (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks, questions_to_serve)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(sec.get("title") or f"Section {idx+1}").strip(),
                    str(sec.get("description") or "").strip(),
                    q_type,
                    idx,
                    int(sec.get("time_limit_seconds") or 0),
                    float(sec.get("marks_per_question") or 1.0),
                    float(sec.get("negative_marks") or 0.0),
                    max(0, int(sec.get("questions_to_serve") or 0)),
                ),
            )
        conn.commit()
        _json_response(self, 201, {"exam": get_exam_full(conn, eid, include_answers=True)})

    def _admin_update_exam(self, conn, eid: int, body: dict) -> None:
        existing = conn.execute("SELECT * FROM exams WHERE id = ?", (eid,)).fetchone()
        if not existing:
            return _json_response(self, 404, {"error": "Exam not found"})

        title = str(body.get("title", existing["title"])).strip()
        desc = str(body.get("description", existing["description"])).strip()
        subject = str(body.get("subject", existing["subject"])).strip()
        scope = body.get("scope", existing["scope"])
        level = body.get("level", existing["level"])
        timing_mode = body.get("timing_mode", existing["timing_mode"])
        total_time_seconds = int(body.get("total_time_seconds", existing["total_time_seconds"]))
        status = normalize_exam_status(body.get("status", existing["status"]))
        default_cat = (existing["target_category"] or "General") if "target_category" in existing.keys() else "General"
        target_category = str(body.get("target_category", default_cat)).strip() or "General"
        rand_q = 1 if body.get("randomize_questions", bool(existing["randomize_questions"])) else 0
        rand_o = 1 if body.get("randomize_options", bool(existing["randomize_options"])) else 0
        max_attempts = max(0, int(body.get("max_attempts", existing["max_attempts"] if "max_attempts" in existing.keys() else 1)))
        rel_mode, rel_at, rel_flag = self._resolve_release_settings(body, existing=existing)
        was_released = is_exam_results_released(existing)
        ex_code = (existing["exam_code"] or "") if "exam_code" in existing.keys() else ""
        if body.get("exam_code") is not None:
            _assign_exam_code(conn, eid, body.get("exam_code"), existing_code=ex_code)
        elif not ex_code.strip():
            _assign_exam_code(conn, eid)

        conn.execute(
            """
            UPDATE exams
            SET title=?, description=?, subject=?, scope=?, level=?, timing_mode=?, total_time_seconds=?, status=?, target_category=?, randomize_questions=?, randomize_options=?, max_attempts=?, result_release_mode=?, result_release_at=?, results_released=?, updated_at=?
            WHERE id=?
            """,
            (title, desc, subject, scope, level, timing_mode, total_time_seconds, status, target_category, rand_q, rand_o, max_attempts, rel_mode, rel_at, rel_flag, utc_now_iso(), eid),
        )
        conn.commit()
        if status != "draft":
            if rel_flag and not was_released:
                release_exam_results(conn, eid)
            sync_scheduled_result_releases(conn)
        _json_response(self, 200, {"exam": get_exam_full(conn, eid, include_answers=True)})

    def _admin_add_section(self, conn, eid: int, body: dict) -> None:
        ex = conn.execute("SELECT id FROM exams WHERE id = ?", (eid,)).fetchone()
        if not ex:
            return _json_response(self, 404, {"error": "Exam not found"})
        q_type = str(body.get("question_type") or "single_choice").lower()
        if q_type not in VALID_TYPES:
            return _json_response(self, 400, {"error": f"Invalid question_type '{q_type}'"})
        max_ord = conn.execute("SELECT COALESCE(MAX(order_index), -1) FROM sections WHERE exam_id = ?", (eid,)).fetchone()[0]
        conn.execute(
            """
            INSERT INTO sections (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks, questions_to_serve)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                str(body.get("title") or f"Section {max_ord + 2}").strip(),
                str(body.get("description") or "").strip(),
                q_type,
                int(body.get("order_index", max_ord + 1)),
                int(body.get("time_limit_seconds") or 0),
                float(body.get("marks_per_question") or 1.0),
                float(body.get("negative_marks") or 0.0),
                max(0, int(body.get("questions_to_serve") or 0)),
            ),
        )
        conn.commit()
        _json_response(self, 201, {"exam": get_exam_full(conn, eid, include_answers=True)})

    def _admin_update_section(self, conn, sid: int, body: dict) -> None:
        sec = conn.execute("SELECT * FROM sections WHERE id = ?", (sid,)).fetchone()
        if not sec:
            return _json_response(self, 404, {"error": "Section not found"})
        new_type = str(body.get("question_type", sec["question_type"])).lower()
        if new_type != sec["question_type"]:
            q_cnt = conn.execute("SELECT COUNT(*) FROM questions WHERE section_id = ?", (sid,)).fetchone()[0]
            if q_cnt > 0:
                return _json_response(self, 400, {"error": "Cannot change question_type of a section that already contains questions. Delete questions first."})
        cur_pool = int(sec["questions_to_serve"] or 0) if "questions_to_serve" in sec.keys() else 0
        new_pool = max(0, int(body.get("questions_to_serve", cur_pool) or 0))
        conn.execute(
            """
            UPDATE sections
            SET title=?, description=?, question_type=?, time_limit_seconds=?, marks_per_question=?, negative_marks=?, order_index=?, questions_to_serve=?
            WHERE id=?
            """,
            (
                str(body.get("title", sec["title"])).strip(),
                str(body.get("description", sec["description"])).strip(),
                new_type,
                int(body.get("time_limit_seconds", sec["time_limit_seconds"])),
                float(body.get("marks_per_question", sec["marks_per_question"])),
                float(body.get("negative_marks", sec["negative_marks"])),
                int(body.get("order_index", sec["order_index"])),
                new_pool,
                sid,
            ),
        )
        conn.commit()
        recalculate_exam_attempts(conn, sec["exam_id"])
        _json_response(self, 200, {"exam": get_exam_full(conn, sec["exam_id"], include_answers=True)})

    def _admin_add_question(self, conn, sid: int, body: dict) -> None:
        sec = conn.execute("SELECT * FROM sections WHERE id = ?", (sid,)).fetchone()
        if not sec:
            return _json_response(self, 404, {"error": "Section not found"})

        q_type = str(body.get("question_type") or sec["question_type"]).lower()
        if q_type != sec["question_type"]:
            return _json_response(
                self,
                400,
                {"error": f"Section '{sec['title']}' only allows '{sec['question_type']}' questions."},
            )
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return _json_response(self, 400, {"error": "Question prompt is required."})

        options = normalize_options(body.get("options"), q_type)
        tol = float(body.get("tolerance") or 0.0)
        correct_ans = normalize_correct_answer(body.get("correct_answer"), q_type, options, tolerance=tol)
        marks = float(body["marks"]) if body.get("marks") not in (None, "") else None
        neg = float(body["negative_marks"]) if body.get("negative_marks") not in (None, "") else None
        prompt_alt = str(body.get("prompt_alt") or "").strip()
        options_alt = normalize_alt_options(body.get("options_alt"), options, q_type)
        sec_lang = str(body.get("secondary_language") or ("Hindi" if (prompt_alt or options_alt) else "")).strip()
        solution_alt = str(body.get("solution_alt") or "").strip()
        image_url = sanitize_image_url(body.get("image_url") or body.get("diagram_url") or "")

        conn.execute(
            """
            INSERT INTO questions (section_id, exam_id, question_type, prompt, image_url, options_json, correct_answer_json, marks, negative_marks, difficulty, topic, solution, secondary_language, prompt_alt, options_alt_json, solution_alt, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                sec["exam_id"],
                q_type,
                prompt,
                image_url,
                json.dumps(options),
                json.dumps(correct_ans),
                marks,
                neg,
                str(body.get("difficulty") or "Medium"),
                str(body.get("topic") or "").strip(),
                str(body.get("solution") or "").strip(),
                sec_lang,
                prompt_alt,
                json.dumps(options_alt),
                solution_alt,
                utc_now_iso(),
            ),
        )
        conn.commit()
        recalculate_exam_attempts(conn, sec["exam_id"])
        _json_response(self, 201, {"exam": get_exam_full(conn, sec["exam_id"], include_answers=True)})

    def _admin_update_question(self, conn, qid: int, body: dict) -> None:
        q = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
        if not q:
            return _json_response(self, 404, {"error": "Question not found"})

        q_type = q["question_type"]
        prompt = str(body.get("prompt", q["prompt"])).strip()
        raw_opts = body.get("options", json.loads(q["options_json"] or "[]"))
        options = normalize_options(raw_opts, q_type)
        tol = float(body.get("tolerance") or 0.0)
        raw_corr = body.get("correct_answer", json.loads(q["correct_answer_json"]))
        correct_ans = normalize_correct_answer(raw_corr, q_type, options, tolerance=tol)
        marks = float(body["marks"]) if body.get("marks") not in (None, "") else None
        neg = float(body["negative_marks"]) if body.get("negative_marks") not in (None, "") else None
        q_keys = set(q.keys())
        cur_prompt_alt = q["prompt_alt"] if "prompt_alt" in q_keys else ""
        cur_opts_alt = json.loads(q["options_alt_json"] or "[]") if "options_alt_json" in q_keys else []
        cur_sec_lang = q["secondary_language"] if "secondary_language" in q_keys else ""
        cur_sol_alt = q["solution_alt"] if "solution_alt" in q_keys else ""
        cur_img_url = q["image_url"] if "image_url" in q_keys else ""

        prompt_alt = str(body.get("prompt_alt", cur_prompt_alt)).strip()
        raw_opts_alt = body.get("options_alt", cur_opts_alt)
        options_alt = normalize_alt_options(raw_opts_alt, options, q_type)
        sec_lang = str(body.get("secondary_language", cur_sec_lang)).strip() or ("Hindi" if (prompt_alt or options_alt) else "")
        solution_alt = str(body.get("solution_alt", cur_sol_alt)).strip()
        image_url = sanitize_image_url(body.get("image_url", cur_img_url))

        conn.execute(
            """
            UPDATE questions
            SET prompt=?, image_url=?, options_json=?, correct_answer_json=?, marks=?, negative_marks=?, difficulty=?, topic=?, solution=?, secondary_language=?, prompt_alt=?, options_alt_json=?, solution_alt=?
            WHERE id=?
            """,
            (
                prompt,
                image_url,
                json.dumps(options),
                json.dumps(correct_ans),
                marks,
                neg,
                str(body.get("difficulty", q["difficulty"])),
                str(body.get("topic", q["topic"])).strip(),
                str(body.get("solution", q["solution"])).strip(),
                sec_lang,
                prompt_alt,
                json.dumps(options_alt),
                solution_alt,
                qid,
            ),
        )
        conn.commit()
        recalculate_exam_attempts(conn, q["exam_id"])
        _json_response(self, 200, {"exam": get_exam_full(conn, q["exam_id"], include_answers=True)})

    def _admin_import(self, conn, body: dict, commit: bool, admin_id: int) -> None:
        fmt = str(body.get("format") or "json").strip().lower()
        content = str(body.get("content") or "")
        target_section_id = body.get("target_section_id")
        exam_meta_override = body.get("exam_meta")

        if not content.strip():
            raise FormatValidationError("Import content cannot be empty.")

        default_sec_type = None
        target_sec = None
        if target_section_id:
            target_sec = conn.execute("SELECT * FROM sections WHERE id = ?", (int(target_section_id),)).fetchone()
            if not target_sec:
                raise FormatValidationError("Target section not found.")
            default_sec_type = target_sec["question_type"]

        if fmt == "json":
            parsed = parse_json_payload(content, default_section_type=default_sec_type)
        elif fmt == "csv":
            parsed = parse_csv_payload(content, default_section_type=default_sec_type, exam_meta_override=exam_meta_override)
        elif fmt == "txt":
            parsed = parse_txt_payload(content, default_section_type=default_sec_type)
        else:
            raise FormatValidationError(f"Unsupported format '{fmt}'. Use json, csv, or txt.")

        if target_sec and parsed["mode"] == "full_exam":
            # Flatten questions into target section if all match target_sec type, or warn
            all_qs = []
            for s in parsed["sections"]:
                if s["question_type"] != target_sec["question_type"]:
                    raise FormatValidationError(
                        f"Target section '{target_sec['title']}' accepts only '{target_sec['question_type']}', but imported section '{s['title']}' has '{s['question_type']}'."
                    )
                all_qs.extend(s["questions"])
            parsed = {"mode": "questions_only", "question_type": target_sec["question_type"], "questions": all_qs}

        if not target_sec and parsed["mode"] == "questions_only":
            raise FormatValidationError("To import standalone questions without exam/section headers, please select a Target Section first.")

        if not commit:
            return _json_response(self, 200, {"preview": parsed})

        # Commit to DB in batched executemany writes
        q_insert_sql = """
            INSERT INTO questions (section_id, exam_id, question_type, prompt, image_url, options_json, correct_answer_json, marks, negative_marks, difficulty, topic, solution, secondary_language, prompt_alt, options_alt_json, solution_alt, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        now = utc_now_iso()
        if parsed["mode"] == "questions_only":
            q_batch = [
                (
                    target_sec["id"],
                    target_sec["exam_id"],
                    q["question_type"],
                    q["prompt"],
                    q.get("image_url", ""),
                    json.dumps(q["options"]),
                    json.dumps(q["correct_answer"]),
                    q["marks"],
                    q["negative_marks"],
                    q["difficulty"],
                    q["topic"],
                    q["solution"],
                    q.get("secondary_language", ""),
                    q.get("prompt_alt", ""),
                    json.dumps(q.get("options_alt", [])),
                    q.get("solution_alt", ""),
                    now,
                )
                for q in parsed["questions"]
            ]
            if q_batch:
                conn.executemany(q_insert_sql, q_batch)
            conn.commit()
            recalculate_exam_attempts(conn, target_sec["exam_id"])
            return _json_response(self, 201, {"inserted_questions": len(parsed["questions"]), "exam": get_exam_full(conn, target_sec["exam_id"], include_answers=True)})

        # Full exam commit
        em = parsed["exam"]
        if exam_meta_override:
            for k in ("title", "description", "subject", "scope", "level", "timing_mode", "total_time_seconds", "target_category"):
                if exam_meta_override.get(k) not in (None, ""):
                    em[k] = exam_meta_override[k]
            if exam_meta_override.get("status") not in (None, ""):
                em["status"] = normalize_exam_status(exam_meta_override["status"])

        conn.execute(
            """
            INSERT INTO exams (title, description, subject, scope, level, timing_mode, total_time_seconds, status, target_category, randomize_questions, randomize_options, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                em["title"],
                em["description"],
                em["subject"],
                em["scope"],
                em["level"],
                em["timing_mode"],
                int(em.get("total_time_seconds") or 0),
                em["status"],
                str(em.get("target_category") or "General").strip() or "General",
                1 if em.get("randomize_questions", True) else 0,
                1 if em.get("randomize_options", True) else 0,
                admin_id,
                now,
                now,
            ),
        )
        eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        _assign_exam_code(conn, eid, (exam_meta_override or {}).get("exam_code") or em.get("exam_code"))
        total_qs = 0
        for idx, s in enumerate(parsed["sections"]):
            conn.execute(
                """
                INSERT INTO sections (exam_id, title, description, question_type, order_index, time_limit_seconds, marks_per_question, negative_marks, questions_to_serve)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    s["title"],
                    s["description"],
                    s["question_type"],
                    idx,
                    s["time_limit_seconds"],
                    s["marks_per_question"],
                    s["negative_marks"],
                    max(0, int(s.get("questions_to_serve") or 0)),
                ),
            )
            sid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            q_batch = [
                (
                    sid,
                    eid,
                    q["question_type"],
                    q["prompt"],
                    q.get("image_url", ""),
                    json.dumps(q["options"]),
                    json.dumps(q["correct_answer"]),
                    q["marks"],
                    q["negative_marks"],
                    q["difficulty"],
                    q["topic"],
                    q["solution"],
                    q.get("secondary_language", ""),
                    q.get("prompt_alt", ""),
                    json.dumps(q.get("options_alt", [])),
                    q.get("solution_alt", ""),
                    now,
                )
                for q in s["questions"]
            ]
            if q_batch:
                conn.executemany(q_insert_sql, q_batch)
                total_qs += len(q_batch)
        conn.commit()
        _json_response(self, 201, {"created_exam_id": eid, "inserted_questions": total_qs, "exam": get_exam_full(conn, eid, include_answers=True)})

    def _admin_list_students(self, conn, query: dict) -> None:
        clauses = ["role IN ('student', 'gmail_user')"]
        params = []
        role = (query.get("role") or [""])[0].strip()
        class_name = (query.get("class_name") or [""])[0].strip()
        section_name = (query.get("section_name") or [""])[0].strip()
        campus_type = (query.get("campus_type") or [""])[0].strip()
        search = (query.get("search") or [""])[0].strip().lower()

        if role in ("student", "gmail_user"):
            clauses.append("role = ?")
            params.append(role)
        if class_name:
            clauses.append("class_name = ?")
            params.append(class_name)
        if section_name:
            clauses.append("section_name = ?")
            params.append(section_name)
        if campus_type in ("In-Campus", "Outside"):
            clauses.append("campus_type = ?")
            params.append(campus_type)
        if search:
            clauses.append("(LOWER(username) LIKE ? OR LOWER(COALESCE(student_id,'')) LIKE ? OR LOWER(COALESCE(email,'')) LIKE ? OR LOWER(COALESCE(category_tag,'')) LIKE ?)")
            params.extend([f"%{search}%"] * 4)

        rows = conn.execute(
            f"""
            SELECT u.*, (SELECT COUNT(*) FROM attempts a WHERE a.user_id = u.id AND a.status = 'submitted') AS attempt_count
            FROM users u
            WHERE {' AND '.join(clauses)}
            ORDER BY u.id DESC
            """,
            params,
        ).fetchall()

        users_out = []
        for r in rows:
            u = serialize_user(r)
            u["attempt_count"] = r["attempt_count"]
            u["registration_key"] = (r["registration_key"] or "") if "registration_key" in r.keys() else ""
            users_out.append(u)

        classes = [r[0] for r in conn.execute("SELECT DISTINCT class_name FROM users WHERE class_name != '' ORDER BY class_name").fetchall()]
        sections = [r[0] for r in conn.execute("SELECT DISTINCT section_name FROM users WHERE section_name != '' ORDER BY section_name").fetchall()]
        categories = [r[0] for r in conn.execute("SELECT DISTINCT category_tag FROM users WHERE category_tag != '' ORDER BY category_tag").fetchall()]
        managed_subjects = [dict(s) for s in conn.execute("SELECT * FROM subjects ORDER BY name ASC").fetchall()]
        _json_response(self, 200, {"users": users_out, "classes": classes, "sections": sections, "categories": categories, "subjects": managed_subjects})

    def _admin_list_subjects(self, conn) -> None:
        rows = conn.execute("SELECT * FROM subjects ORDER BY name ASC").fetchall()
        exams_rows = conn.execute("SELECT subject, target_category FROM exams").fetchall()
        users_rows = conn.execute("SELECT category_tag FROM users WHERE role IN ('student', 'gmail_user') AND category_tag != ''").fetchall()
        out = []
        for r in rows:
            name_low = r["name"].strip().lower()
            ex_cnt = sum(
                1
                for e in exams_rows
                if (e["subject"] or "").strip().lower() == name_low or (e["target_category"] or "").strip().lower() == name_low
            )
            st_cnt = sum(
                1
                for u in users_rows
                if name_low in {c.strip().lower() for c in (u["category_tag"] or "").split(",") if c.strip()}
            )
            d = dict(r)
            d["exam_count"] = ex_cnt
            d["student_count"] = st_cnt
            out.append(d)
        _json_response(self, 200, {"subjects": out})

    def _admin_create_subject(self, conn, body: dict) -> None:
        name = str(body.get("name") or "").strip()
        desc = str(body.get("description") or "").strip()
        if not name:
            return _json_response(self, 400, {"error": "Subject name is required."})
        if name.lower() == "general":
            return _json_response(self, 400, {"error": "'General' is a built-in universal category."})
        exists = conn.execute("SELECT id FROM subjects WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
        if exists:
            return _json_response(self, 409, {"error": f"Subject '{name}' already exists."})
        conn.execute("INSERT INTO subjects (name, description, created_at) VALUES (?, ?, ?)", (name, desc, utc_now_iso()))
        conn.commit()
        return self._admin_list_subjects(conn)

    def _admin_create_student(self, conn, body: dict) -> None:
        student_id = str(body.get("student_id") or "").strip()
        full_name = str(body.get("full_name") or body.get("username") or "").strip() or f"Pending ({student_id})"
        reg_key = str(body.get("registration_key") or "").strip() or f"KEY-{secrets.token_hex(3).upper()}"
        class_name = str(body.get("class_name") or "").strip()
        section_name = str(body.get("section_name") or "").strip()
        campus_type = body.get("campus_type") or "In-Campus"
        category_tag = str(body.get("category_tag") or "").strip()

        if not student_id:
            return _json_response(self, 400, {"error": "Student ID is required."})
        if campus_type not in ("In-Campus", "Outside"):
            return _json_response(self, 400, {"error": "campus_type must be 'In-Campus' or 'Outside'."})

        exists = conn.execute("SELECT id FROM users WHERE UPPER(student_id) = UPPER(?)", (student_id,)).fetchone()
        if exists:
            return _json_response(self, 409, {"error": f"Student ID '{student_id}' already exists."})

        conn.execute(
            """
            INSERT INTO users (role, username, email, student_id, password_hash, is_activated, registration_key, class_name, section_name, campus_type, category_tag, created_at)
            VALUES ('student', ?, NULL, ?, NULL, 0, ?, ?, ?, ?, ?, ?)
            """,
            (full_name, student_id, reg_key, class_name, section_name, campus_type, category_tag, utc_now_iso()),
        )
        uid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        u = serialize_user(row)
        u["registration_key"] = reg_key
        _json_response(self, 201, {"user": u})

    def _admin_bulk_students(self, conn, body: dict) -> None:
        content = str(body.get("content") or "").strip()
        if not content:
            return _json_response(self, 400, {"error": "CSV content is required."})
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            return _json_response(self, 400, {"error": "CSV headers missing."})

        inserted = 0
        skipped = []
        created_students = []
        now = utc_now_iso()
        for row in reader:
            norm = {(k.strip().lower() if k else ""): (v.strip() if v else "") for k, v in row.items()}
            sid = norm.get("student_id", "")
            if not sid:
                continue
            name = norm.get("full_name") or norm.get("name") or norm.get("username") or f"Pending ({sid})"
            reg_key = norm.get("registration_key") or norm.get("key") or f"KEY-{secrets.token_hex(3).upper()}"
            if conn.execute("SELECT id FROM users WHERE UPPER(student_id) = UPPER(?)", (sid,)).fetchone():
                skipped.append(sid)
                continue
            campus = norm.get("campus_type") or "In-Campus"
            if campus not in ("In-Campus", "Outside"):
                campus = "In-Campus"
            conn.execute(
                """
                INSERT INTO users (role, username, email, student_id, password_hash, is_activated, registration_key, class_name, section_name, campus_type, category_tag, created_at)
                VALUES ('student', ?, NULL, ?, NULL, 0, ?, ?, ?, ?, ?, ?)
                """,
                (name, sid, reg_key, norm.get("class_name", ""), norm.get("section_name", ""), campus, norm.get("category_tag", ""), now),
            )
            inserted += 1
            created_students.append({"student_id": sid, "registration_key": reg_key})
        conn.commit()
        _json_response(self, 201, {"inserted": inserted, "skipped": skipped, "students": created_students})

    def _admin_update_student(self, conn, uid: int, body: dict) -> None:
        row = conn.execute("SELECT * FROM users WHERE id = ? AND role != 'admin'", (uid,)).fetchone()
        if not row:
            return _json_response(self, 404, {"error": "User not found"})

        username = str(body.get("username", row["username"])).strip()
        class_name = str(body.get("class_name", row["class_name"] or "")).strip()
        section_name = str(body.get("section_name", row["section_name"] or "")).strip()
        campus_type = body.get("campus_type", row["campus_type"] or "Outside")
        category_tag = str(body.get("category_tag", row["category_tag"] or "")).strip()

        is_blocked = 1 if body.get("is_blocked", bool(row["is_blocked"]) if "is_blocked" in row.keys() else False) else 0
        block_reason = str(body.get("block_reason", row["block_reason"] or "")).strip() if is_blocked else ""

        if body.get("reset_activation") and row["role"] == "student":
            conn.execute(
                "UPDATE users SET username=?, class_name=?, section_name=?, campus_type=?, category_tag=?, is_blocked=?, block_reason=?, password_hash=NULL, is_activated=0 WHERE id=?",
                (username, class_name, section_name, campus_type, category_tag, is_blocked, block_reason, uid),
            )
        else:
            conn.execute(
                "UPDATE users SET username=?, class_name=?, section_name=?, campus_type=?, category_tag=?, is_blocked=?, block_reason=? WHERE id=?",
                (username, class_name, section_name, campus_type, category_tag, is_blocked, block_reason, uid),
            )
        if is_blocked or body.get("reset_activation"):
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        _json_response(self, 200, {"user": serialize_user(updated)})

    def _admin_exam_analytics(self, conn, exam_id: int, query: dict) -> None:
        exam = get_exam_full(conn, exam_id, include_answers=True)
        if not exam:
            return _json_response(self, 404, {"error": "Exam not found"})

        clauses = ["a.exam_id = ?", "a.status = 'submitted'"]
        params: list = [exam_id]

        class_name = (query.get("class_name") or [""])[0].strip()
        section_name = (query.get("section_name") or [""])[0].strip()
        campus_type = (query.get("campus_type") or [""])[0].strip()
        role = (query.get("role") or [""])[0].strip()
        category_tag = (query.get("category_tag") or [""])[0].strip()

        if class_name:
            clauses.append("u.class_name = ?")
            params.append(class_name)
        if section_name:
            clauses.append("u.section_name = ?")
            params.append(section_name)
        if campus_type in ("In-Campus", "Outside"):
            clauses.append("u.campus_type = ?")
            params.append(campus_type)
        if role in ("student", "gmail_user"):
            clauses.append("u.role = ?")
            params.append(role)
        if category_tag:
            clauses.append("LOWER(COALESCE(u.category_tag, '')) = LOWER(?)")
            params.append(category_tag)

        rows = conn.execute(
            f"""
            SELECT a.*, u.username, u.role, u.student_id, u.email, u.class_name, u.section_name, u.campus_type, u.category_tag
            FROM attempts a
            JOIN users u ON u.id = a.user_id
            WHERE {' AND '.join(clauses)}
            ORDER BY a.total_score DESC, a.total_time_spent_seconds ASC
            """,
            params,
        ).fetchall()

        attempts_list = []
        scores = []
        times = []
        for idx, r in enumerate(rows, start=1):
            attempted = r["correct_count"] + r["incorrect_count"]
            acc = round((r["correct_count"] / attempted) * 100, 1) if attempted > 0 else 0.0
            scores.append(r["total_score"])
            times.append(r["total_time_spent_seconds"])
            attempts_list.append(
                {
                    "rank": idx,
                    "attempt_id": r["id"],
                    "user_id": r["user_id"],
                    "username": r["username"],
                    "role": r["role"],
                    "student_id": r["student_id"],
                    "email": r["email"],
                    "class_name": r["class_name"] or "",
                    "section_name": r["section_name"] or "",
                    "campus_type": r["campus_type"] or "Outside",
                    "category_tag": r["category_tag"] or "",
                    "total_score": r["total_score"],
                    "max_score": r["max_score"],
                    "percentage": r["percentage"],
                    "accuracy": acc,
                    "attempted_count": attempted,
                    "correct_count": r["correct_count"],
                    "incorrect_count": r["incorrect_count"],
                    "unattempted_count": r["unattempted_count"],
                    "total_time_spent_seconds": r["total_time_spent_seconds"],
                    "submitted_at": r["submitted_at"],
                }
            )

        summary = {
            "attempt_count": len(attempts_list),
            "avg_score": round(sum(scores) / len(scores), 2) if scores else 0.0,
            "highest_score": max(scores) if scores else 0.0,
            "lowest_score": min(scores) if scores else 0.0,
            "avg_time_seconds": round(sum(times) / len(times), 1) if times else 0.0,
        }

        # Section-level performance in filtered cohort
        attempt_ids = [a["attempt_id"] for a in attempts_list]
        sec_stats = []
        if attempt_ids:
            placeholders = ",".join("?" for _ in attempt_ids)
            for s in exam["sections"]:
                s_rows = conn.execute(
                    f"""
                    SELECT AVG(marks_awarded) AS avg_m, AVG(time_spent_seconds) AS avg_t,
                           SUM(CASE WHEN is_correct IN (1, 2) THEN 1 ELSE 0 END) AS c_cnt,
                           COUNT(*) AS tot_cnt
                    FROM attempt_answers
                    WHERE section_id = ? AND attempt_id IN ({placeholders})
                    """,
                    [s["id"], *attempt_ids],
                ).fetchone()
                sec_stats.append(
                    {
                        "section_id": s["id"],
                        "title": s["title"],
                        "question_type": s["question_type"],
                        "max_marks": s["section_max_marks"],
                        "avg_question_accuracy": round((s_rows["c_cnt"] / s_rows["tot_cnt"]) * 100, 1) if s_rows and s_rows["tot_cnt"] else 0.0,
                        "avg_question_time_seconds": round(s_rows["avg_t"] or 0.0, 1),
                    }
                )

        question_analysis = build_exam_question_analysis(conn, exam, attempt_ids)
        _json_response(
            self,
            200,
            {
                "exam": exam,
                "summary": summary,
                "attempts": attempts_list,
                "section_stats": sec_stats,
                "question_analysis": question_analysis,
            },
        )

    def _admin_get_attempt_limits(self, conn, exam_id: int) -> None:
        exam_row = conn.execute("SELECT id, title, max_attempts FROM exams WHERE id = ?", (exam_id,)).fetchone()
        if not exam_row:
            return _json_response(self, 404, {"error": "Exam not found"})

        default_limit = int(exam_row["max_attempts"])
        users_rows = conn.execute(
            """
            SELECT u.id, u.username, u.role, u.student_id, u.email, u.class_name, u.section_name, u.campus_type,
                   ov.max_attempts AS override_limit,
                   (
                       (SELECT COUNT(*) FROM attempts a WHERE a.exam_id = ? AND a.user_id = u.id AND a.status = 'submitted')
                       + COALESCE(cnt.deleted_attempts_count, 0)
                   ) AS used_attempts
            FROM users u
            LEFT JOIN exam_user_attempt_limits ov ON ov.exam_id = ? AND ov.user_id = u.id
            LEFT JOIN user_exam_attempt_counters cnt ON cnt.exam_id = ? AND cnt.user_id = u.id
            WHERE u.role IN ('student', 'gmail_user')
            ORDER BY u.username ASC
            """,
            (exam_id, exam_id, exam_id),
        ).fetchall()

        users_out = []
        for r in users_rows:
            ov = r["override_limit"]
            eff = int(ov) if ov is not None else default_limit
            users_out.append(
                {
                    "user_id": r["id"],
                    "username": r["username"],
                    "role": r["role"],
                    "student_id": r["student_id"],
                    "email": r["email"],
                    "class_name": r["class_name"] or "",
                    "section_name": r["section_name"] or "",
                    "campus_type": r["campus_type"] or "Outside",
                    "used_attempts": r["used_attempts"],
                    "override_max_attempts": int(ov) if ov is not None else None,
                    "effective_max_attempts": eff,
                }
            )
        _json_response(self, 200, {
            "exam_id": exam_row["id"],
            "exam_title": exam_row["title"],
            "max_attempts": default_limit,
            "users": users_out,
        })

    def _admin_update_attempt_limits(self, conn, exam_id: int, body: dict) -> None:
        exam_row = conn.execute("SELECT id FROM exams WHERE id = ?", (exam_id,)).fetchone()
        if not exam_row:
            return _json_response(self, 404, {"error": "Exam not found"})

        if body.get("global_max_attempts") is not None:
            g_lim = max(0, int(body["global_max_attempts"]))
            conn.execute("UPDATE exams SET max_attempts = ?, updated_at = ? WHERE id = ?", (g_lim, utc_now_iso(), exam_id))
            if body.get("clear_overrides"):
                conn.execute("DELETE FROM exam_user_attempt_limits WHERE exam_id = ?", (exam_id,))

        user_ids = body.get("user_ids") or []
        if user_ids and "user_max_attempts" in body:
            u_lim = body["user_max_attempts"]
            for uid in user_ids:
                uid_int = int(uid)
                if u_lim is None or u_lim == "":
                    conn.execute(
                        "DELETE FROM exam_user_attempt_limits WHERE exam_id = ? AND user_id = ?",
                        (exam_id, uid_int),
                    )
                else:
                    lim_val = max(0, int(u_lim))
                    conn.execute(
                        """
                        INSERT INTO exam_user_attempt_limits (exam_id, user_id, max_attempts)
                        VALUES (?, ?, ?)
                        ON CONFLICT(exam_id, user_id) DO UPDATE SET max_attempts = excluded.max_attempts
                        """,
                        (exam_id, uid_int, lim_val),
                    )
        conn.commit()
        return self._admin_get_attempt_limits(conn, exam_id)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


# Preserve ExamRequestHandler alias for local server and test suite
ExamRequestHandler = handler


def run_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    _ensure_db_ready()
    server = ReusableThreadingHTTPServer((host, port), handler)
    print(f"Open Book Exam server running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        server.server_close()


if __name__ == "__main__":
    p = int(os.environ.get("PORT", "8080"))
    h = os.environ.get("HOST", "127.0.0.1")
    run_server(host=h, port=p)
