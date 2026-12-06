import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

APP_ENV = os.environ.get("APP_ENV", "development").lower()


class Config:
    APP_NAME = "Cebu Event Tickets"
    APP_ENV = APP_ENV

    # Secrets come from the environment only. See .env.example.
    SECRET_KEY = os.environ.get("SECRET_KEY") or None

    DATABASE = os.environ.get("DATABASE_PATH") or str(BASE_DIR / "instance" / "events.db")

    DEMO_STAFF_USERNAME = os.environ.get("DEMO_STAFF_USERNAME", "staff")
    DEMO_STAFF_PASSWORD = os.environ.get("DEMO_STAFF_PASSWORD", "ChangeMe-Demo-2026")

    # Cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = APP_ENV == "production"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # Forms here are tiny. Reject anything large.
    MAX_CONTENT_LENGTH = 16 * 1024

    # Rate limiting (in memory, fine for a single process)
    RATELIMIT_STORAGE_URI = "memory://"
    RATELIMIT_ENABLED = True
