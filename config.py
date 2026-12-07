"""Environment configuration loader for Open Book Exam."""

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
