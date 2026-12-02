from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    enable_google_search: bool
    pixabay_api_key: str
    youtube_client_id: str
    youtube_client_secret: str
    youtube_refresh_token: str
    youtube_privacy_status: str
    tts_provider: str
    tts_voice: str
    tts_rate: str
    gemini_tts_model: str
    gemini_tts_voice: str
    gemini_tts_speed: float
    gemini_image_model: str
    target_duration_minutes: int
    telegram_bot_token: str
    telegram_chat_id: str
    topics_file: Path
    output_dir: Path
    bgm_file: Path


def load_settings() -> Settings:
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip(),
        enable_google_search=os.getenv("ENABLE_GOOGLE_SEARCH", "true").strip().lower() == "true",
        pixabay_api_key=os.getenv("PIXABAY_API_KEY", "").strip(),
        youtube_client_id=os.getenv("YOUTUBE_CLIENT_ID", "").strip(),
        youtube_client_secret=os.getenv("YOUTUBE_CLIENT_SECRET", "").strip(),
        youtube_refresh_token=os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip(),
        youtube_privacy_status=os.getenv("YOUTUBE_PRIVACY_STATUS", "unlisted").strip(),
        tts_provider=os.getenv("TTS_PROVIDER", "gemini").strip().lower(),
        tts_voice=os.getenv("TTS_VOICE", "zh-TW-HsiaoChenNeural").strip(),
        tts_rate=os.getenv("TTS_RATE", "+15%").strip(),
        gemini_tts_model=os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip(),
        gemini_tts_voice=os.getenv("GEMINI_TTS_VOICE", "Kore").strip(),
        gemini_tts_speed=float(os.getenv("GEMINI_TTS_SPEED", "1.18")),
        gemini_image_model=os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image").strip(),
        target_duration_minutes=int(os.getenv("TARGET_DURATION_MINUTES", "10")),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        topics_file=PROJECT_ROOT / "topics.yaml",
        output_dir=PROJECT_ROOT / "output",
        bgm_file=PROJECT_ROOT / "assets" / "bgm.mp3",
    )
