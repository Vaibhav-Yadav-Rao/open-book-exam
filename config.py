"""Environment configuration loader for Open Book Exam."""

import hashlib
import os

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(ROOT_DIR, ".env")


def load_dotenv(path: str = ENV_FILE) -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


load_dotenv()


def get_google_client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def get_admin_setup_key() -> str:
    return os.environ.get("ADMIN_SETUP_KEY", "").strip()


def get_allowed_cors_origin() -> str:
    return os.environ.get("CORS_ALLOWED_ORIGIN", "").strip()


def get_session_secret() -> bytes:
    """Derive a consistent HMAC key shared across serverless worker instances."""
    explicit = os.environ.get("SESSION_SECRET", "").strip()
    if explicit:
        seed = explicit
    else:
        parts = [
            os.environ.get("ADMIN_SETUP_KEY", "").strip(),
            os.environ.get("ADMIN_PASSWORD", "").strip(),
            os.environ.get("ADMIN_EMAIL", "").strip().lower(),
            os.environ.get("GOOGLE_CLIENT_ID", "").strip(),
        ]
        if any(parts):
            seed = "|".join(parts)
        else:
            seed = f"local-dev:{os.path.abspath(ROOT_DIR)}"
    return hashlib.sha256(f"open-book-exam-session-v1:{seed}".encode("utf-8")).digest()
