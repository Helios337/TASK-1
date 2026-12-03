import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
MODEL = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini")


def has_api_key() -> bool:
    """Reject empty values and the placeholder that ships in .env.example."""
    key = OPENROUTER_API_KEY.strip()
    return len(key) >= 40 and "your-key-here" not in key


SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")
ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin")

DB_PATH = _path(os.getenv("DB_PATH", "data/task1.db"))
APP_URL = os.getenv("APP_URL", "http://localhost:8000")

BUSINESS_NAME = "Lumen Outfitters"
BUSINESS_TAGLINE = "Trail apparel and boots, built to last."
