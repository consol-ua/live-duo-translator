"""Async lifecycle orchestration for Call, Dubbing, Sample Test, and Mic Test sessions."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Iterable, Set, Tuple

from fastapi import HTTPException

from config import VALID_VOICE_IDS
from schemas import CallStartRequest, DubbingStartRequest, MicTestStartRequest, SampleStartRequest


async def cancel_tasks(task_set: Set[asyncio.Task]) -> None:
    tasks = list(task_set)
    for t in tasks:
        if not t.done():
            t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    task_set.clear()


async def finish_audio_tasks(tasks: Iterable[asyncio.Task], sessions: list[Tuple[Any, Any]], drain_timeout: float = 10.0) -> bool:
    captures = [task for task in tasks if task.get_name().startswith("capture-")]
    if captures:
        await asyncio.gather(*captures, return_exceptions=True)
    results = await asyncio.gather(*(session.finish(queue, drain_timeout) for session, queue in sessions))
    return all(results)


def _is_any_session_busy(state: Any) -> bool:
    return bool(
        state.is_stopping
        or state.is_call_active
        or state.is_dubbing_active
        or state.is_testing_active
        or state.is_mic_test_active
    )


def _resolve_api_key(req_key: str | None) -> str:
    return req_key or os.environ.get("GEMINI_API_KEY", "")


def _configure_session(session: Any, api_key: str, source_lang: str, target_lang: str, voice_name: str) -> bool:
    session.set_api_key(api_key)
    session.source_lang = source_lang
    session.target_lang = target_lang
    return session.set_voice(voice_name)


async def _prewarm_sessions(sessions: list[Any], queues: list[Any], task_set: Set[asyncio.Task], timeout: float = 5.0) -> None:
    """Connect Gemini Live WebSocket(s) before starting audio capture to eliminate cold-start lag."""
    ai_tasks = []
    for session, queue in zip(sessions, queues):
        task = asyncio.create_task(session.run(queue))
        task_set.add(task)
        ai_tasks.append(task)
    await asyncio.gather(*(s.wait_connected(timeout=timeout) for s in sessions))


async def start_call_session(ctx: Any, req: CallStartRequest) -> dict:
    state = ctx.state
    if _is_any_session_busy(state):
        return {"status": "already_running"}

    if req.call_virtual_mic_index is None:
        state.last_error = "Оберіть віртуальний мікрофон для відтворення вихідного перекладу."
        raise HTTPException(status_code=400, detail=state.last_error)
    if req.outgoing_voice not in VALID_VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"Невідомий голос для виходу: {req.outgoing_voice}")
    if req.incoming_voice not in VALID_VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"Невідомий голос для входу: {req.incoming_voice}")

    state.last_error = None
    api_key = _resolve_api_key(req.api_key)
    state.partner_lang = req.partner_lang
    state.outgoing_voice = req.outgoing_voice
    state.incoming_voice = req.incoming_voice
    state.jitter_buffer_ms = req.jitter_buffer_ms

    _configure_session(ctx.outgoing_ai, api_key, "uk", req.partner_lang, req.outgoing_voice)
    _configure_session(ctx.incoming_ai, api_key, req.partner_lang, "uk", req.incoming_voice)

    ctx.audio_engine.set_ducking_factor(req.ducking_factor)
    ctx.audio_engine.set_jitter_buffer_ms(req.jitter_buffer_ms)
    state.clear_all_transcripts()

    ctx.add_log_entry(
        "INFO",
        f"Запуск дзвінка (мова: {req.partner_lang}, вихідний голос: {req.outgoing_voice}, вхідний: {req.incoming_voice}).",
        "call",
    )

    try:
        ctx.audio_engine.start_call(
            my_mic_index=req.my_mic_index,
            call_virtual_mic_index=req.call_virtual_mic_index,
            call_input_index=req.call_input_index,
            headphones_index=req.headphones_index,
        )
    except Exception as exc:
        await asyncio.to_thread(ctx.audio_engine.stop_call)
        err_msg = f"Помилка аудіопристроїв: {exc}"
        ctx.add_log_entry("ERROR", err_msg, "audio")
        state.last_error = err_msg
        raise HTTPException(status_code=500, detail=err_msg)

    await _prewarm_sessions(
        [ctx.outgoing_ai, ctx.incoming_ai],
        [ctx.audio_engine.outgoing_input_queue, ctx.audio_engine.incoming_input_queue],
        ctx.active_call_tasks,
    )

    ctx.audio_engine.start_playback(outgoing=True, incoming=req.call_input_index is not None)
    t1 = asyncio.create_task(ctx.audio_engine.outgoing_process_loop(), name="capture-outgoing")
    t2 = asyncio.create_task(ctx.audio_engine.incoming_process_loop(), name="capture-incoming")
    ctx.active_call_tasks.update([t1, t2])

    state.is_call_active = True
    return {"status": "call_started"}


async def stop_call_session(ctx: Any) -> dict:
    state = ctx.state
    async with ctx.session_stop_lock:
        if not state.is_call_active and not ctx.active_call_tasks:
            return {"status": "not_running"}
        state.is_stopping = True
        try:
            ctx.audio_engine.is_call_running = False
            complete = await finish_audio_tasks(
                ctx.active_call_tasks,
                [
                    (ctx.outgoing_ai, ctx.audio_engine.outgoing_input_queue),
                    (ctx.incoming_ai, ctx.audio_engine.incoming_input_queue),
                ],
            )
            played = await ctx.audio_engine.graceful_stop_call()
            complete = complete and played
        finally:
            await cancel_tasks(ctx.active_call_tasks)
            state.is_call_active = state.is_stopping = False
    ctx.add_log_entry("INFO", "Синхронний дзвінок зупинено.", "call")
    return {"status": "call_stopped", "complete": complete}


async def start_dubbing_session(ctx: Any, req: DubbingStartRequest) -> dict:
    state = ctx.state
    if _is_any_session_busy(state):
        return {"status": "already_running"}

    if req.input_device_index is None:
        state.last_error = "Оберіть аудіовхід для дублювання."
        raise HTTPException(status_code=400, detail=state.last_error)
    if req.voice_name not in VALID_VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"Невідомий голос для дубляжу: {req.voice_name}")

    state.last_error = None
    api_key = _resolve_api_key(req.api_key)
    if not _configure_session(ctx.incoming_ai, api_key, req.source_lang, "uk", req.voice_name):
        ctx.add_log_entry("WARN", f"Голос '{req.voice_name}' не застосовано (попередня сесія ще активна).", "dubbing")

    state.partner_lang = req.source_lang
    state.incoming_voice = req.voice_name
    state.jitter_buffer_ms = req.jitter_buffer_ms

    ctx.audio_engine.set_ducking_factor(req.ducking_factor)
    ctx.audio_engine.set_jitter_buffer_ms(req.jitter_buffer_ms)
    state.clear_incoming_transcripts()
    state.is_dubbing_active = True

    ctx.add_log_entry(
        "INFO",
        f"Запуск дублювання відео (джерело: {req.source_lang}, голос дубляжу: {req.voice_name}).",
        "dubbing",
    )

    try:
        ctx.audio_engine.start_dubbing(
            input_device_index=req.input_device_index,
            headphones_index=req.headphones_index,
        )
    except Exception as exc:
        await asyncio.to_thread(ctx.audio_engine.stop_dubbing)
        err_msg = f"Помилка аудіопристроїв дублювання: {exc}"
        ctx.add_log_entry("ERROR", err_msg, "audio")
        state.last_error = err_msg
        state.is_dubbing_active = False
        raise HTTPException(status_code=500, detail=err_msg)

    await _prewarm_sessions(
        [ctx.incoming_ai],
        [ctx.audio_engine.incoming_input_queue],
        ctx.active_dubbing_tasks,
    )

    ctx.audio_engine.start_playback(incoming=req.input_device_index is not None)
    t1 = asyncio.create_task(ctx.audio_engine.incoming_process_loop(), name="capture-incoming")
    ctx.active_dubbing_tasks.add(t1)

    return {"status": "dubbing_started"}


async def stop_dubbing_session(ctx: Any) -> dict:
    state = ctx.state
    async with ctx.session_stop_lock:
        if not state.is_dubbing_active and not ctx.active_dubbing_tasks:
            return {"status": "not_running"}
        state.is_stopping = True
        try:
            ctx.audio_engine.is_dubbing_running = False
            complete = await finish_audio_tasks(
                ctx.active_dubbing_tasks,
                [(ctx.incoming_ai, ctx.audio_engine.incoming_input_queue)],
                drain_timeout=3.0,
            )
            played = await ctx.audio_engine.graceful_stop_dubbing()
            complete = complete and played
        finally:
            await cancel_tasks(ctx.active_dubbing_tasks)
            state.is_dubbing_active = state.is_stopping = False
    ctx.add_log_entry("INFO", "Дублювання відео зупинено.", "dubbing")
    return {"status": "dubbing_stopped", "complete": complete}


async def start_sample_session(ctx: Any, req: SampleStartRequest) -> dict:
    state = ctx.state
    if _is_any_session_busy(state):
        return {"status": "already_running"}

    if req.voice_name not in VALID_VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"Невідомий голос для тестування: {req.voice_name}")

    sample_meta = next((s for s in ctx.AVAILABLE_SAMPLES if s["id"] == req.sample_id), None)
    if not sample_meta:
        raise HTTPException(status_code=404, detail="Sample not found")

    sample_path = ctx.SAMPLES_DIR / sample_meta["filename"]
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail=f"Sample file {sample_meta['filename']} missing")

    state.last_error = None
    _configure_session(ctx.incoming_ai, _resolve_api_key(req.api_key), req.partner_lang, "uk", req.voice_name)

    state.partner_lang = req.partner_lang
    state.incoming_voice = req.voice_name
    state.jitter_buffer_ms = req.jitter_buffer_ms

    ctx.audio_engine.set_ducking_factor(req.ducking_factor)
    ctx.audio_engine.set_jitter_buffer_ms(req.jitter_buffer_ms)
    state.clear_incoming_transcripts()
    state.active_sample_id = req.sample_id
    state.is_testing_active = True

    ctx.add_log_entry("INFO", f"Запуск семплу '{sample_meta['title']}' (голос: {req.voice_name}).", "sample")

    try:
        ctx.audio_engine.start_sample_test(headphones_index=req.headphones_index)
    except Exception as exc:
        await asyncio.to_thread(ctx.audio_engine.stop_sample_test)
        err_msg = f"Помилка виводу звуку: {exc}"
        ctx.add_log_entry("ERROR", err_msg, "audio")
        state.last_error = err_msg
        state.is_testing_active = False
        raise HTTPException(status_code=500, detail=err_msg)

    await _prewarm_sessions(
        [ctx.incoming_ai],
        [ctx.audio_engine.incoming_input_queue],
        ctx.active_sample_tasks,
    )
    ctx.audio_engine.start_playback(incoming=True)

    async def run_sample() -> None:
        completed = False
        try:
            await ctx.audio_engine.sample_playback_loop(str(sample_path))
            state.is_stopping = True
            completed = await ctx.incoming_ai.finish(ctx.audio_engine.incoming_input_queue)
            played = await ctx.audio_engine._finish_playback(timeout=15.0)
            completed = completed and played
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            ctx.on_ai_error(str(exc), "SAMPLE_ERROR")
        finally:
            ctx.incoming_ai.stop()
            ctx.audio_engine._incoming_playback_running = False
            await asyncio.gather(*list(ctx.audio_engine._playback_tasks), return_exceptions=True)
            await asyncio.to_thread(ctx.audio_engine.stop_sample_test)
            state.is_testing_active = False
            state.active_sample_id = None
            state.is_stopping = False
            ctx.add_log_entry(
                "INFO",
                "Відтворення семплу завершено." if completed else "Відтворення семплу зупинено через помилку.",
                "sample",
            )

    t_sample = asyncio.create_task(run_sample())
    ctx.active_sample_tasks.add(t_sample)
    return {"status": "sample_testing_started", "sample": sample_meta}


async def stop_sample_session(ctx: Any) -> dict:
    state = ctx.state
    async with ctx.session_stop_lock:
        if not state.is_testing_active and not ctx.active_sample_tasks:
            return {"status": "not_running"}
        state.is_stopping = True
        ctx.audio_engine.is_sample_running = False
        if ctx.active_sample_tasks:
            await asyncio.gather(*list(ctx.active_sample_tasks), return_exceptions=True)
        ctx.active_sample_tasks.clear()
        state.is_testing_active = state.is_stopping = False
        state.active_sample_id = None
    return {"status": "sample_testing_stopped"}


async def start_mic_test_session(ctx: Any, req: MicTestStartRequest) -> dict:
    state = ctx.state
    if _is_any_session_busy(state):
        return {"status": "already_running"}

    if req.voice_name not in VALID_VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"Невідомий голос для тесту мікрофона: {req.voice_name}")

    state.last_error = None
    _configure_session(ctx.outgoing_ai, _resolve_api_key(req.api_key), "uk", req.partner_lang, req.voice_name)

    state.partner_lang = req.partner_lang
    state.outgoing_voice = req.voice_name
    state.clear_outgoing_transcripts()
    state.mic_test_latency_ms = None
    state.is_mic_test_active = True

    ctx.add_log_entry("INFO", f"Початок тесту мікрофона (UA -> {req.partner_lang}, голос: {req.voice_name}).", "mic_test")

    try:
        ctx.audio_engine.start_mic_test(mic_index=req.mic_index)
    except Exception as exc:
        await asyncio.to_thread(ctx.audio_engine.stop_mic_test)
        err_msg = f"Помилка ініціалізації мікрофона: {exc}"
        ctx.add_log_entry("ERROR", err_msg, "audio")
        state.last_error = err_msg
        state.is_mic_test_active = False
        raise HTTPException(status_code=500, detail=err_msg)

    await _prewarm_sessions(
        [ctx.outgoing_ai],
        [ctx.audio_engine.outgoing_input_queue],
        ctx.active_mic_test_tasks,
    )

    t_engine = asyncio.create_task(ctx.audio_engine.mic_test_loop(), name="capture-mic-test")
    ctx.active_mic_test_tasks.add(t_engine)
    return {"status": "mic_test_started"}


async def stop_mic_test_session(ctx: Any) -> dict:
    state = ctx.state
    if not state.is_mic_test_active:
        return {"status": "not_running"}

    async with ctx.session_stop_lock:
        state.is_stopping = True
        try:
            ctx.audio_engine.is_mic_test_running = False
            complete = await finish_audio_tasks(
                ctx.active_mic_test_tasks,
                [(ctx.outgoing_ai, ctx.audio_engine.outgoing_input_queue)],
            )
            file_path = await asyncio.to_thread(ctx.audio_engine.stop_mic_test)
        finally:
            await cancel_tasks(ctx.active_mic_test_tasks)
            state.is_mic_test_active = state.is_stopping = False
    latency = ctx.outgoing_ai.measured_latency_ms
    state.mic_test_latency_ms = latency
    return {
        "status": "mic_test_finished",
        "complete": complete,
        "latency_ms": latency,
        "metrics": ctx.outgoing_ai.metrics(),
        "stt_text": state.outgoing_stt,
        "translated_text": state.outgoing_translation,
        "audio_url": "http://127.0.0.1:8000/test_mic/audio",
        "has_audio": file_path is not None,
    }
