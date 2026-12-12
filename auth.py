"""Authentication, password hashing, Google ID token verification, and session helpers."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import config

SESSION_TTL_HOURS = 48
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def verify_admin_setup_key(candidate: str) -> bool:
    expected = config.get_admin_setup_key()
    if not expected or not candidate:
        return False
    return hmac.compare_digest(candidate.strip(), expected)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    try:
        scheme, salt, hex_digest = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def is_valid_email(email: str) -> bool:
    return bool(email and EMAIL_RE.match(email.strip()))


def is_gmail(email: str) -> bool:
    if not is_valid_email(email):
        return False
    domain = email.strip().lower().split("@", 1)[1]
    return domain in ("gmail.com", "googlemail.com")


def verify_google_id_token(id_token: str, expected_client_id: str) -> dict:
    """
    Verify a Google Identity Services ID token (JWT) via Google's tokeninfo endpoint.
    Returns verified claims { email, name, sub } or raises ValueError.
    """
    if not expected_client_id:
        raise ValueError("Google Sign-In is not configured on the server (GOOGLE_CLIENT_ID missing).")
    if not id_token or len(id_token) < 20:
        raise ValueError("Invalid Google credential token.")

    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={urllib.parse.quote(id_token)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            claims = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ValueError(f"Google token verification failed (HTTP {exc.code}).") from exc
    except Exception as exc:
        raise ValueError(f"Unable to reach Google verification service: {exc}") from exc

    aud = str(claims.get("aud") or "").strip()
    if aud != expected_client_id:
        raise ValueError("Google token audience mismatch.")

    iss = str(claims.get("iss") or "").strip()
    if iss not in ("accounts.google.com", "https://accounts.google.com"):
        raise ValueError("Invalid Google token issuer.")

    email_verified = str(claims.get("email_verified") or "").lower() == "true"
    if not email_verified:
        raise ValueError("Google account email is not verified.")

    try:
        exp = int(claims.get("exp") or 0)
    except ValueError:
        exp = 0
    if exp <= int(time.time()):
        raise ValueError("Google sign-in token has expired. Please try again.")

    email = str(claims.get("email") or "").strip().lower()
    if not is_valid_email(email):
        raise ValueError("Google token did not provide a valid email address.")

    name = str(claims.get("name") or email.split("@")[0]).strip()
    return {"email": email, "name": name, "sub": str(claims.get("sub") or "")}


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _decode_signed_token(token: str) -> dict | None:
    if not token or not token.startswith("obe1.") or len(token) > 1024:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    _, payload_b64, sig_b64 = parts
    expected_sig = _b64u_encode(
        hmac.new(config.get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None
    try:
        payload = json.loads(_b64u_decode(payload_b64).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp") or 0) <= int(time.time()):
            return None
        return payload
    except Exception:
        return None


def create_session(conn, user_id: int) -> str:
    row = conn.execute("SELECT id, role, email, student_id FROM users WHERE id = ?", (user_id,)).fetchone()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=SESSION_TTL_HOURS)
    exp_ts = int(expires.timestamp())
    jti = secrets.token_hex(12)
    ident = ""
    role = ""
    if row:
        role = row["role"]
        ident = (row["student_id"] or "") if role == "student" else (row["email"] or "")
    payload_bytes = json.dumps(
        {"uid": int(user_id), "role": role, "ident": str(ident).lower(), "exp": exp_ts, "jti": jti},
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = _b64u_encode(payload_bytes)
    sig_b64 = _b64u_encode(
        hmac.new(config.get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    token = f"obe1.{payload_b64}.{sig_b64}"
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
    conn.execute("DELETE FROM revoked_tokens WHERE expires_at <= ?", (now.isoformat(),))
    conn.execute(
        "INSERT OR REPLACE INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token, user_id, now.isoformat(), expires.isoformat()),
    )
    conn.commit()
    return token


def get_user_by_token(conn, token: str | None) -> dict | None:
    if not token or len(token) > 1024:
        return None

    payload = _decode_signed_token(token)
    if payload is not None:
        jti = str(payload.get("jti") or "")
        uid = int(payload.get("uid") or 0)
        role = str(payload.get("role") or "")
        ident = str(payload.get("ident") or "").strip().lower()
        row = conn.execute(
            """
            SELECT u.*, EXISTS(SELECT 1 FROM revoked_tokens r WHERE r.jti = ?) AS is_revoked
            FROM users u
            WHERE u.id = ?
            """,
            (jti, uid),
        ).fetchone()
        if row and row["is_revoked"]:
            return None
        if row:
            actual_ident = (row["student_id"] or "") if row["role"] == "student" else (row["email"] or "")
            if row["role"] != role or (ident and str(actual_ident).strip().lower() != ident):
                row = None
        if not row and role == "admin" and ident:
            row = conn.execute(
                """
                SELECT u.*, EXISTS(SELECT 1 FROM revoked_tokens r WHERE r.jti = ?) AS is_revoked
                FROM users u
                WHERE u.role = 'admin' AND LOWER(u.email) = ?
                """,
                (jti, ident),
            ).fetchone()
            if row and row["is_revoked"]:
                return None
        if not row or row["is_blocked"]:
            return None
        return serialize_user(row)

    row = conn.execute(
        """
        SELECT u.*, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ?
        """,
        (token,),
    ).fetchone()
    if not row:
        return None
    try:
        if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
            return None
    except Exception:
        return None
    if row["is_blocked"]:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        return None
    return serialize_user(row)


def revoke_session(conn, token: str | None) -> None:
    if token:
        payload = _decode_signed_token(token)
        if payload and payload.get("jti"):
            exp_iso = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc).isoformat()
            conn.execute(
                "INSERT OR IGNORE INTO revoked_tokens (jti, expires_at) VALUES (?, ?)",
                (str(payload["jti"]), exp_iso),
            )
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()


def serialize_user(row) -> dict:
    return {
        "id": row["id"],
        "role": row["role"],
        "username": row["username"],
        "email": row["email"],
        "student_id": row["student_id"],
        "is_activated": bool(row["is_activated"]),
        "is_blocked": bool(row["is_blocked"]) if "is_blocked" in row.keys() else False,
        "block_reason": (row["block_reason"] or "") if "block_reason" in row.keys() else "",
        "class_name": row["class_name"] or "",
        "section_name": row["section_name"] or "",
        "campus_type": row["campus_type"] or "Outside",
        "category_tag": row["category_tag"] or "",
        "created_at": row["created_at"],
    }
