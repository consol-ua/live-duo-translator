"""Application runtime state, transcript history, and sample catalog."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from domains.translation import AUTO_VOICE_ID


AVAILABLE_SAMPLES = [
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


class AppState:
    """Mutable session state shared across HTTP endpoints and WebSocket broadcast."""

    def __init__(self) -> None:
        self.is_call_active: bool = False
        self.is_dubbing_active: bool = False
        self.is_testing_active: bool = False
        self.is_mic_test_active: bool = False
        self.active_sample_id: Optional[str] = None
        self.partner_lang: str = "en"
        self.outgoing_voice: str = AUTO_VOICE_ID
        self.incoming_voice: str = AUTO_VOICE_ID
        self.jitter_buffer_ms: int = 20
        self.last_error: Optional[str] = None
        self.mic_test_latency_ms: Optional[int] = None
        self.is_stopping: bool = False
        self.history_version: int = 0
        self.logs_version: int = 0

        # Outgoing (My Voice: UA -> Target)
        self.outgoing_stt: str = ""
        self.outgoing_translation: str = ""
        self.outgoing_volume_db: float = -100.0
        self.outgoing_stt_history: List[Dict[str, str]] = []
        self.outgoing_trans_history: List[Dict[str, str]] = []

        # Incoming (Call / Sample: Target -> UA)
        self.incoming_stt: str = ""
        self.incoming_translation: str = ""
        self.incoming_volume_db: float = -100.0
        self.is_incoming_ducking: bool = False
        self.incoming_stt_history: List[Dict[str, str]] = []
        self.incoming_trans_history: List[Dict[str, str]] = []


def update_transcript_history(
    history: List[Dict[str, str]],
    new_text: str,
    max_entries: int = 150,
) -> bool:
    """Append or extend the latest transcript entry. Returns True if history changed."""
    text_clean = new_text.strip()
    if not text_clean:
        return False
    now_str = datetime.now().strftime("%H:%M:%S")

    if not history:
        history.append({"timestamp": now_str, "text": text_clean})
    else:
        last_entry = history[-1]
        if text_clean.startswith(last_entry["text"]) or last_entry["text"].startswith(text_clean):
            if last_entry["text"] == text_clean:
                return False
            last_entry["text"] = text_clean
        else:
            history.append({"timestamp": now_str, "text": text_clean})

    if len(history) > max_entries:
        history.pop(0)
    return True
