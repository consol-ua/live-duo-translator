"""FastAPI server entry point, WebSocket state broadcaster, and REST routes."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
from typing import Set

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

# Load .env file from backend or root directory before importing config
env_path = Path(__file__).parent / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
else:
    load_dotenv()

from ai_pipeline import GeminiLiveAudioSession  # noqa: E402
from audio_engine import DualChannelAudioEngine  # noqa: E402
from config import AVAILABLE_SAMPLES, AVAILABLE_VOICES, SAMPLES_DIR  # noqa: E402
from schemas import (  # noqa: E402
    CallStartRequest,
    DubbingStartRequest,
    DuckingRequest,
    JitterBufferRequest,
    MicTestStartRequest,
    SampleStartRequest,
)
from session_manager import (  # noqa: E402
    cancel_tasks,
    start_call_session,
    start_dubbing_session,
    start_mic_test_session,
    start_sample_session,
    stop_call_session,
    stop_dubbing_session,
    stop_mic_test_session,
    stop_sample_session,
)
from state import (  # noqa: E402
    AppState,
    ConnectionManager,
    in_memory_logs,
    update_transcript_history,
)

# Setup Logging
LOGS_DIR = Path(__file__).parent / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "app.log"

logger = logging.getLogger("gemini_translator")
logger.setLevel(logging.INFO)
file_handler = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3)
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s"))
logger.addHandler(file_handler)

_ctx = sys.modules[__name__]


def add_log_entry(level: str, message: str, source: str = "system") -> None:
    now_str = datetime.now().strftime("%H:%M:%S")
    entry = {
        "timestamp": now_str,
        "level": level.upper(),
        "message": message,
        "source": source,
    }
    in_memory_logs.append(entry)

    if level.upper() == "ERROR":
        logger.error(f"[{source}] {message}")
    elif level.upper() == "WARN":
        logger.warning(f"[{source}] {message}")
    else:
        logger.info(f"[{source}] {message}")


add_log_entry("INFO", "Сервер перекладача успішно ініціалізовано.", "system")


@asynccontextmanager
async def lifespan(app: FastAPI):
    broadcast_task = asyncio.create_task(state_broadcast_loop())
    try:
        yield
    finally:
        broadcast_task.cancel()
        try:
            await broadcast_task
        except asyncio.CancelledError:
            pass
        audio_engine.is_call_running = audio_engine.is_dubbing_running = False
        audio_engine.is_sample_running = audio_engine.is_mic_test_running = False
        outgoing_ai.stop()
        incoming_ai.stop()
        for tasks in (active_call_tasks, active_dubbing_tasks, active_sample_tasks, active_mic_test_tasks):
            await cancel_tasks(tasks)
        audio_engine._outgoing_playback_running = audio_engine._incoming_playback_running = False
        playback_tasks = list(audio_engine._playback_tasks)
        for task in playback_tasks:
            task.cancel()
        await asyncio.gather(*playback_tasks, return_exceptions=True)
        await asyncio.to_thread(audio_engine.terminate)


app = FastAPI(
    title="Real-Time Call Translation & Voiceover Backend",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global Audio Engine & AI Sessions
audio_engine = DualChannelAudioEngine()
outgoing_ai = GeminiLiveAudioSession(
    api_key=os.environ.get("GEMINI_API_KEY", ""),
    source_lang="uk",
    target_lang="en",
    voice_name="Puck",
    channel_name="outgoing",
)
incoming_ai = GeminiLiveAudioSession(
    api_key=os.environ.get("GEMINI_API_KEY", ""),
    source_lang="en",
    target_lang="uk",
    voice_name="Aoede",
    channel_name="incoming",
)

outgoing_ai.on_audio_chunk = audio_engine.push_outgoing_tts_chunk
incoming_ai.on_audio_chunk = audio_engine.push_incoming_tts_chunk
outgoing_ai.on_interrupt = audio_engine.outgoing_playback_buffer.clear
incoming_ai.on_interrupt = audio_engine.incoming_playback_buffer.clear

state = AppState()
manager = ConnectionManager()
session_stop_lock = asyncio.Lock()

active_call_tasks: Set[asyncio.Task] = set()
active_dubbing_tasks: Set[asyncio.Task] = set()
active_sample_tasks: Set[asyncio.Task] = set()
active_mic_test_tasks: Set[asyncio.Task] = set()


def on_outgoing_telemetry(db: float) -> None:
    state.outgoing_volume_db = db


def on_incoming_telemetry(db: float, is_ducking: bool) -> None:
    state.incoming_volume_db = db
    state.is_incoming_ducking = is_ducking


audio_engine.outgoing_telemetry_cb = on_outgoing_telemetry
audio_engine.incoming_telemetry_cb = on_incoming_telemetry


def on_out_stt(text: str, is_final: bool) -> None:
    if text:
        state.outgoing_stt = state.outgoing_stt_acc.push(state.outgoing_stt_history, text)


def on_out_trans(text: str) -> None:
    if text:
        state.outgoing_translation = state.outgoing_trans_acc.push(state.outgoing_trans_history, text)


def on_in_stt(text: str, is_final: bool) -> None:
    if text:
        state.incoming_stt = state.incoming_stt_acc.push(state.incoming_stt_history, text)


def on_in_trans(text: str) -> None:
    if text:
        state.incoming_translation = state.incoming_trans_acc.push(state.incoming_trans_history, text)


def _on_outgoing_turn_complete() -> None:
    state.outgoing_stt_acc.complete_turn()
    state.outgoing_trans_acc.complete_turn()
    audio_engine.outgoing_playback_buffer.flush()


def _on_incoming_turn_complete() -> None:
    state.incoming_stt_acc.complete_turn()
    state.incoming_trans_acc.complete_turn()
    audio_engine.incoming_playback_buffer.flush()


def on_ai_error(error_msg: str, error_type: str) -> None:
    state.last_error = error_msg
    add_log_entry("ERROR", error_msg, f"GeminiAPI:{error_type}")
    if error_type != "NO_API_KEY" and not state.is_stopping:
        asyncio.create_task(stop_failed_session())


outgoing_ai.on_stt_result = on_out_stt
outgoing_ai.on_translated_result = on_out_trans
outgoing_ai.on_error = on_ai_error
outgoing_ai.on_turn_complete = _on_outgoing_turn_complete

incoming_ai.on_stt_result = on_in_stt
incoming_ai.on_translated_result = on_in_trans
incoming_ai.on_error = on_ai_error
incoming_ai.on_turn_complete = _on_incoming_turn_complete

audio_engine.on_audio_error = on_ai_error
audio_engine.on_outgoing_playback = outgoing_ai.mark_playback
audio_engine.on_incoming_playback = incoming_ai.mark_playback


def audio_metrics() -> dict:
    return {
        **audio_engine.diagnostics(),
        "outgoing_latency": outgoing_ai.metrics(),
        "incoming_latency": incoming_ai.metrics(),
    }


async def state_broadcast_loop() -> None:
    """Broadcast UI telemetry at 10 Hz; audio never travels through this WebSocket."""
    while True:
        if manager.active_connections:
            payload = {
                "model_id": state.model_id,
                "is_call_active": state.is_call_active,
                "is_dubbing_active": state.is_dubbing_active,
                "is_testing_active": state.is_testing_active,
                "is_mic_test_active": state.is_mic_test_active,
                "active_sample_id": state.active_sample_id,
                "partner_lang": state.partner_lang,
                "outgoing_voice": state.outgoing_voice,
                "incoming_voice": state.incoming_voice,
                "jitter_buffer_ms": state.jitter_buffer_ms,
                "mic_test_latency_ms": state.mic_test_latency_ms,
                "audio_metrics": audio_metrics(),
                "is_stopping": state.is_stopping,
                "last_error": state.last_error,
                "logs": list(in_memory_logs)[-40:],
                "outgoing": {
                    "stt_text": state.outgoing_stt,
                    "translated_text": state.outgoing_translation,
                    "stt_history": state.outgoing_stt_history,
                    "translated_history": state.outgoing_trans_history,
                    "volume_db": round(state.outgoing_volume_db, 1),
                },
                "incoming": {
                    "stt_text": state.incoming_stt,
                    "translated_text": state.incoming_translation,
                    "stt_history": state.incoming_stt_history,
                    "translated_history": state.incoming_trans_history,
                    "volume_db": round(state.incoming_volume_db, 1),
                    "is_ducking": state.is_incoming_ducking,
                },
            }
            await manager.broadcast(payload)
        await asyncio.sleep(0.1)


async def stop_failed_session() -> None:
    try:
        if state.is_call_active:
            await stop_call()
        elif state.is_dubbing_active:
            await stop_dubbing()
        elif state.is_testing_active:
            await stop_sample_test()
        elif state.is_mic_test_active:
            await stop_mic_test_endpoint()
    except Exception as exc:
        logger.error(f"Помилка при зупинці сесії після збою: {exc}")


@app.get("/devices")
def get_devices():
    return {"devices": audio_engine.list_devices()}


@app.get("/voices")
def get_voices():
    return {"voices": AVAILABLE_VOICES}


@app.get("/samples")
def get_samples():
    return {"samples": AVAILABLE_SAMPLES}


@app.get("/metrics")
async def get_metrics():
    return audio_metrics()


@app.get("/logs")
def get_logs():
    return {"logs": list(in_memory_logs)}


@app.post("/call/start")
async def start_call(req: CallStartRequest):
    return await start_call_session(_ctx, req)


@app.post("/call/stop")
async def stop_call():
    return await stop_call_session(_ctx)


@app.post("/dubbing/start")
async def start_dubbing(req: DubbingStartRequest):
    return await start_dubbing_session(_ctx, req)


@app.post("/dubbing/stop")
async def stop_dubbing():
    return await stop_dubbing_session(_ctx)


@app.post("/samples/start")
async def start_sample_test(req: SampleStartRequest):
    return await start_sample_session(_ctx, req)


@app.post("/samples/stop")
async def stop_sample_test():
    return await stop_sample_session(_ctx)


@app.post("/test_mic/start")
async def start_mic_test_endpoint(req: MicTestStartRequest):
    return await start_mic_test_session(_ctx, req)


@app.post("/test_mic/stop")
async def stop_mic_test_endpoint():
    return await stop_mic_test_session(_ctx)


@app.get("/test_mic/audio")
def get_mic_test_audio():
    """Download or stream recorded mic test translated WAV."""
    wav_path = audio_engine.mic_test_file_path
    if not wav_path.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")
    return FileResponse(str(wav_path), media_type="audio/wav")


@app.post("/ducking")
def set_ducking(req: DuckingRequest):
    audio_engine.set_ducking_factor(req.ducking_factor)
    return {"ducking_factor": audio_engine.incoming_ducking_dsp.ducking_factor}


@app.post("/jitter_buffer")
def set_jitter_buffer(req: JitterBufferRequest):
    state.jitter_buffer_ms = req.jitter_buffer_ms
    audio_engine.set_jitter_buffer_ms(req.jitter_buffer_ms)
    add_log_entry("INFO", f"Розмір Jitter Buffer: {req.jitter_buffer_ms} мс.", "audio")
    return {"jitter_buffer_ms": req.jitter_buffer_ms}


@app.post("/transcripts/clear")
def clear_transcripts_endpoint():
    state.clear_all_transcripts()
    return {"status": "cleared"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
