import os
from pathlib import Path

from dotenv import load_dotenv

from bot.prompts import SYSTEM_PROMPT as DEFAULT_SYSTEM_PROMPT

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
BOT_NAME = os.getenv("BOT_NAME", "Secretary Bot").strip()
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "secretary.db")))

AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").strip().lower()
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "").strip()
AI_BASE_URL = os.getenv("AI_BASE_URL", "").strip().rstrip("/")

SYSTEM_PROMPT = os.getenv("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT).strip()

REPLY_MODE = os.getenv("REPLY_MODE", "auto").strip().lower()
MAX_HISTORY = max(2, int(os.getenv("MAX_HISTORY", "20")))
PAUSE_MINUTES = max(0, int(os.getenv("PAUSE_MINUTES", "30")))
ADMIN_CHAT_ID = int(os.getenv("ADMIN_CHAT_ID", "-5395706266"))

DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
POLL_OFFSET_PATH = BASE_DIR / "data" / "poll_offset.txt"

ALLOWED_UPDATES = [
    "message",
    "callback_query",
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
]

DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
    "google": "gemini-2.5-flash",
    "ollama": "llama3.2",
}

GEMINI_FALLBACK_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",
]


def ai_model() -> str:
    if AI_MODEL:
        return AI_MODEL
    return DEFAULT_MODELS.get(AI_PROVIDER, "gpt-4o-mini")


def load_poll_offset() -> int:
    try:
        if POLL_OFFSET_PATH.exists():
            return int(POLL_OFFSET_PATH.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        pass
    return 0


def save_poll_offset(offset: int) -> None:
    try:
        POLL_OFFSET_PATH.parent.mkdir(parents=True, exist_ok=True)
        POLL_OFFSET_PATH.write_text(str(offset), encoding="utf-8")
    except OSError:
        pass


def telegram_api_base() -> str:
    return f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
