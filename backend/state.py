"""Application state, transcript accumulation, and WebSocket connection management."""
from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Deque, Dict, List, Optional, Set

from fastapi import WebSocket

from config import DEFAULT_JITTER_BUFFER_MS, GEMINI_LIVE_MODEL

MAX_IN_MEMORY_LOGS = 150
SENTENCE_END_CHARS = (".", "!", "?", "…")


class TranscriptAccumulator:
    """Merge incremental Gemini Live transcription chunks into coherent phrases and history."""

    def __init__(self, max_entries: int = 150) -> None:
        self.max_entries = max_entries
        self._turn_open = False

    def reset(self) -> None:
        self._turn_open = False

    def complete_turn(self) -> None:
        self._turn_open = False

    def push(self, history: List[Dict[str, str]], new_text: str) -> str:
        if not new_text or not new_text.strip():
            return history[-1]["text"] if history else ""

        text_clean = new_text.strip()
        now_str = datetime.now().strftime("%H:%M:%S")

        if not history or not self._turn_open:
            history.append({"timestamp": now_str, "text": text_clean})
            self._turn_open = True
        else:
            last_entry = history[-1]
            last_text = last_entry["text"]
            if text_clean.startswith(last_text) or last_text.startswith(text_clean):
                last_entry["text"] = text_clean
            elif last_text.endswith(SENTENCE_END_CHARS) and not new_text.startswith((".", ",", "!", "?", "…", ":", ";")):
                history.append({"timestamp": now_str, "text": text_clean})
            else:
                if new_text[0].isspace() or new_text[0] in (".", ",", "!", "?", "…", ":", ";"):
                    combined = f"{last_text}{new_text}".strip()
                else:
                    combined = f"{last_text} {text_clean}".strip()
                last_entry["text"] = combined

        if len(history) > self.max_entries:
            history.pop(0)

        return history[-1]["text"]


def update_transcript_history(
    history: List[Dict[str, str]],
    new_text: str,
    max_entries: int = 150,
) -> None:
    """Stateless helper preserved for direct callers."""
    text_clean = new_text.strip()
    if not text_clean:
        return
    now_str = datetime.now().strftime("%H:%M:%S")

    if not history:
        history.append({"timestamp": now_str, "text": text_clean})
    else:
        last_entry = history[-1]
        if text_clean.startswith(last_entry["text"]) or last_entry["text"].startswith(text_clean):
            last_entry["text"] = text_clean
        else:
            history.append({"timestamp": now_str, "text": text_clean})

    if len(history) > max_entries:
        history.pop(0)


class AppState:
    def __init__(self) -> None:
        self.model_id: str = GEMINI_LIVE_MODEL
        self.is_call_active: bool = False
        self.is_dubbing_active: bool = False
        self.is_testing_active: bool = False
        self.is_mic_test_active: bool = False
        self.active_sample_id: Optional[str] = None
        self.partner_lang: str = "en"
        self.outgoing_voice: str = "Puck"
        self.incoming_voice: str = "Aoede"
        self.jitter_buffer_ms: int = DEFAULT_JITTER_BUFFER_MS
        self.last_error: Optional[str] = None
        self.mic_test_latency_ms: Optional[int] = None
        self.is_stopping: bool = False

        # Outgoing (My Voice: UA -> Target)
        self.outgoing_stt: str = ""
        self.outgoing_translation: str = ""
        self.outgoing_volume_db: float = -100.0
        self.outgoing_stt_history: List[Dict[str, str]] = []
        self.outgoing_trans_history: List[Dict[str, str]] = []
        self.outgoing_stt_acc = TranscriptAccumulator()
        self.outgoing_trans_acc = TranscriptAccumulator()

        # Incoming (Call / Sample: Target -> UA)
        self.incoming_stt: str = ""
        self.incoming_translation: str = ""
        self.incoming_volume_db: float = -100.0
        self.is_incoming_ducking: bool = False
        self.incoming_stt_history: List[Dict[str, str]] = []
        self.incoming_trans_history: List[Dict[str, str]] = []
        self.incoming_stt_acc = TranscriptAccumulator()
        self.incoming_trans_acc = TranscriptAccumulator()

    def clear_outgoing_transcripts(self) -> None:
        self.outgoing_stt = ""
        self.outgoing_translation = ""
        self.outgoing_stt_history = []
        self.outgoing_trans_history = []
        self.outgoing_stt_acc.reset()
        self.outgoing_trans_acc.reset()

    def clear_incoming_transcripts(self) -> None:
        self.incoming_stt = ""
        self.incoming_translation = ""
        self.incoming_stt_history = []
        self.incoming_trans_history = []
        self.incoming_stt_acc.reset()
        self.incoming_trans_acc.reset()

    def clear_all_transcripts(self) -> None:
        self.clear_outgoing_transcripts()
        self.clear_incoming_transcripts()


class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections.discard(websocket)

    async def broadcast(self, message: dict) -> None:
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception:
                self.active_connections.discard(connection)


in_memory_logs: Deque[Dict[str, str]] = deque(maxlen=MAX_IN_MEMORY_LOGS)
