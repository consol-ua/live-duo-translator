"""Backend configuration, model settings, and static domain catalogs."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List

GEMINI_LIVE_MODEL: str = os.environ.get("GEMINI_LIVE_MODEL", "gemini-4-live-translate")
GEMINI_API_VERSION: str = "v1beta"

MIN_JITTER_BUFFER_MS: int = 20
MAX_JITTER_BUFFER_MS: int = 300
DEFAULT_JITTER_BUFFER_MS: int = 30

VOICE_AUTO_ID: str = "auto"
PREBUILT_VOICE_NAMES: set[str] = {"Puck", "Charon", "Fenrir", "Aoede", "Kore"}

AVAILABLE_VOICES: List[Dict[str, str]] = [
    {
        "id": VOICE_AUTO_ID,
        "label": "Auto (Клон голосу мовця — Gemini 4)",
        "gender": "auto",
    },
    {"id": "Puck", "label": "Puck (Чоловічий / Енергійний, природний)", "gender": "male"},
    {"id": "Charon", "label": "Charon (Чоловічий / Впевнений, спокійний)", "gender": "male"},
    {"id": "Fenrir", "label": "Fenrir (Чоловічий / Низький тембр)", "gender": "male"},
    {"id": "Aoede", "label": "Aoede (Жіночий / Виразний, глибокий)", "gender": "female"},
    {"id": "Kore", "label": "Kore (Жіночий / Спокійний, м'який)", "gender": "female"},
]
VALID_VOICE_IDS: set[str] = {v["id"] for v in AVAILABLE_VOICES}

LANGUAGE_NAMES: Dict[str, str] = {
    "uk": "Ukrainian",
    "en": "English",
    "de": "German",
    "pl": "Polish",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "ja": "Japanese",
    "zh": "Chinese",
}

SAMPLES_DIR: Path = Path(__file__).parent / "samples"
AVAILABLE_SAMPLES: List[Dict[str, str]] = [
    {
        "id": "it_standup",
        "title": "IT Daily Standup",
        "category": "IT & Team",
        "description": "Daily status report: backend microservices, DB queries optimization, WebSocket integration.",
        "filename": "it_standup.wav",
        "transcript_original": "Hey team, good morning. Yesterday I finished refactoring the backend microservices and optimized several slow database queries. Today I'm focusing on the WebSocket telemetry integration and running end-to-end latency benchmarks. No blockers on my end.",
        "transcript_translated": "Всім привіт, доброго ранку. Вчора я завершив рефакторинг бекенд-мікросервісів та оптимізував кілька повільних запитів до бази даних. Сьогодні я зосереджуюсь на інтеграції телеметрії через WebSocket та тестуванні затримок. З мого боку блокерів немає.",
    },
    {
        "id": "tech_interview",
        "title": "System Architecture Interview",
        "category": "Job Interview",
        "description": "Technical question about high-load distributed streaming and geographic failover.",
        "filename": "tech_interview.wav",
        "transcript_original": "Could you explain your architectural approach to designing a high-load, low-latency audio streaming pipeline with multi-region failover and automatic jitter buffer synchronization?",
        "transcript_translated": "Чи могли б ви пояснити свій архітектурний підхід до проєктування високонавантаженого аудіострімінгу з низькою затримкою, географічним резервуванням та автоматичною синхронізацією джиттер-буфера?",
    },
    {
        "id": "small_talk",
        "title": "Casual Small Talk",
        "category": "General Conversation",
        "description": "Friendly conversation about weekly activities, pleasant weather, and weekend plans.",
        "filename": "small_talk.wav",
        "transcript_original": "Hi there! The weather has been great all week. Are you planning any outdoor activities or weekend trips?",
        "transcript_translated": "Привіт! Погода весь тиждень чудова. Чи плануєш щось на відкритому повітрі або поїздку на вихідні?",
    },
]
