"""Gemini Live Translate streaming audio session."""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Callable, Optional

from google import genai
from google.genai import types
from google.genai.errors import APIError
import numpy as np

from audio_support import CapturedAudio, LatencyStats, PlaybackTiming, StreamingResampler
from config import (
    GEMINI_API_VERSION,
    GEMINI_LIVE_MODEL,
    LANGUAGE_NAMES,
    PREBUILT_VOICE_NAMES,
    VALID_VOICE_IDS,
    VOICE_AUTO_ID,
)

# Keep legacy export name in case external callers inspect it.
VALID_VOICE_NAMES = PREBUILT_VOICE_NAMES


class GeminiLiveAudioSession:
    """Independent Gemini 4 Live Translate streaming session for a single audio channel."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        target_lang: str = "uk",
        voice_name: str = "Puck",
        sample_rate: int = 16000,
        channel_name: str = "channel",
        output_sample_rate: int = 24000,
        model: str = GEMINI_LIVE_MODEL,
        source_lang: str = "uk",
        echo_target_language: bool = True,
        idle_drain_tail_s: float = 1.5,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        self.model = model
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.echo_target_language = echo_target_language
        self.idle_drain_tail_s = idle_drain_tail_s
        self.voice_name = voice_name if voice_name in VALID_VOICE_IDS else "Puck"
        self.sample_rate = sample_rate
        self.output_sample_rate = output_sample_rate
        self.channel_name = channel_name

        self.client: Optional[genai.Client] = None
        if self.api_key:
            self._init_client(self.api_key)

        self.is_running = False
        self.is_turn_complete = False
        self.last_audio_received_time = 0.0
        self.last_voiced_audio_time = 0.0
        self.measured_latency_ms = None
        self._captured_at = None
        self._sent_at = None
        self._first_audio = False
        self._awaiting_response = False
        self._tasks: set[asyncio.Task] = set()
        self._runner: Optional[asyncio.Task] = None
        self._finished = asyncio.Event()
        self._connected = asyncio.Event()
        self._turn_done = asyncio.Event()
        self._resampler = None
        self._source_rate = None
        self._pending_timing = None
        self._resumption_handle: Optional[str] = None
        self._reconnect_requested = False
        self._reconnect_event = asyncio.Event()

        self.send_to_audio = LatencyStats()
        self.capture_to_audio = LatencyStats()
        self.capture_to_playback = LatencyStats()
        self.receive_to_playback = LatencyStats()
        self.send_wait = LatencyStats()
        self.simulated = False
        self._failed = False
        self._has_audio_input = False
        self._drain_timeout = 10.0
        self._drain_incomplete = False

        # Callbacks for audio, text, telemetry and completion
        self.on_audio_chunk: Optional[Callable[[np.ndarray, Optional[PlaybackTiming]], None]] = None
        self.on_stt_result: Optional[Callable[[str, bool], None]] = None
        self.on_translated_result: Optional[Callable[[str], None]] = None
        self.on_error: Optional[Callable[[str, str], None]] = None
        self.on_interrupt: Optional[Callable[[], None]] = None
        self.on_turn_complete: Optional[Callable[[], None]] = None

    def _init_client(self, api_key: str) -> None:
        try:
            self.client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(api_version=GEMINI_API_VERSION),
            )
        except Exception as exc:
            self.client = None
            self._report_error(f"Помилка ініціалізації клієнта з ключем: {exc}", "KEY_ERROR")

    def set_api_key(self, api_key: str) -> None:
        """Update Gemini API Key dynamically."""
        self._finished.clear()
        self.api_key = api_key.strip()
        if self.api_key:
            self._init_client(self.api_key)
        else:
            self.client = None

    def set_voice(self, voice_name: str) -> bool:
        """Update voice name for speech synthesis when not running. Returns True if applied."""
        if self.is_running:
            print(f"[GeminiLiveAudioSession:{self.channel_name}] Warning: Voice change ignored during active session.")
            return False
        if voice_name in VALID_VOICE_IDS:
            self.voice_name = voice_name
            return True
        print(f"[GeminiLiveAudioSession:{self.channel_name}] Warning: Unknown voice '{voice_name}', ignoring.")
        return False

    def _report_error(self, message: str, error_type: str = "API_ERROR") -> None:
        """Log error and notify UI callback."""
        print(f"[GeminiLive:{self.channel_name} ERROR] ({error_type}) {message}")
        if error_type != "NO_API_KEY":
            self._failed = True
        if self.on_error:
            self.on_error(message, error_type)

    def metrics(self) -> dict:
        return {
            "send_to_audio": self.send_to_audio.snapshot(),
            "capture_to_audio": self.capture_to_audio.snapshot(),
            "capture_to_playback_estimate": self.capture_to_playback.snapshot(),
            "receive_to_playback_estimate": self.receive_to_playback.snapshot(),
            "send_wait": self.send_wait.snapshot(),
            "simulated": self.simulated,
            "model": self.model,
            "voice_mode": "clone" if self.voice_name == VOICE_AUTO_ID else self.voice_name,
        }

    def mark_playback(self, timing: PlaybackTiming, submitted_at: float, output_latency: float) -> None:
        # Driver latency is an estimate, not an acoustic loopback measurement.
        estimated_at = submitted_at + output_latency
        self.capture_to_playback.add((estimated_at - timing.captured_at) * 1000)
        self.receive_to_playback.add((estimated_at - timing.received_at) * 1000)

    async def wait_connected(self, timeout: float = 5.0) -> bool:
        """Await initial WebSocket handshake (or immediate simulation start)."""
        if self._connected.is_set() or self._finished.is_set():
            return self.is_running and not self._failed
        conn_task = asyncio.create_task(self._connected.wait())
        fin_task = asyncio.create_task(self._finished.wait())
        try:
            _, pending = await asyncio.wait(
                {conn_task, fin_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
        except asyncio.CancelledError:
            conn_task.cancel()
            fin_task.cancel()
            raise
        return self._connected.is_set() and self.is_running and not self._failed

    async def finish(self, input_queue, timeout: float = 10.0) -> bool:
        """Gracefully drain the session."""
        if self._finished.is_set():
            return not (self._failed or self._drain_incomplete)
        if self._failed or not self.is_running:
            return False
        self._drain_timeout = timeout
        try:
            await asyncio.wait_for(input_queue.put(None), timeout)
            await asyncio.wait_for(self._finished.wait(), timeout + min(5.0, timeout))
        except asyncio.TimeoutError:
            self._report_error("Не отримано завершення перекладу до таймауту.", "DRAIN_TIMEOUT")
            self.stop()
            await self._finished.wait()
        return not (self._failed or self._drain_incomplete)

    def _build_live_config(self) -> types.LiveConnectConfig:
        """Build Gemini 4 Live Translate configuration optimized for minimal latency."""
        if self.channel_name == "outgoing":
            src_code = self.source_lang or "uk"
            tgt_code = self.target_lang
        else:
            src_code = self.source_lang if self.source_lang and self.source_lang != "uk" else "en"
            tgt_code = self.target_lang or "uk"

        src_name = LANGUAGE_NAMES.get(src_code, src_code)
        tgt_name = LANGUAGE_NAMES.get(tgt_code, tgt_code)
        system_prompt = (
            f"The speaker speaks {src_name}. "
            f"Translate immediately and naturally into {tgt_name}."
        )

        speech_config = None
        if self.voice_name in PREBUILT_VOICE_NAMES:
            speech_config = types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice_name)
                )
            )

        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=speech_config,
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=system_prompt)]
            ),
            translation_config=types.TranslationConfig(
                target_language_code=self.target_lang,
                echo_target_language=self.echo_target_language,
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                activity_handling=types.ActivityHandling.NO_INTERRUPTION,
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    prefix_padding_ms=80,
                    silence_duration_ms=250,
                ),
            ),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            session_resumption=types.SessionResumptionConfig(
                handle=self._resumption_handle,
            ),
        )

    def _emit_audio(self, raw: bytes, mime_type: str) -> None:
        match = re.search(r"rate=(\d+)", mime_type)
        source_rate = int(match.group(1)) if match else 24000
        if self._resampler is None:
            self._source_rate = source_rate
            self._resampler = StreamingResampler(source_rate, self.output_sample_rate)
        elif source_rate != self._source_rate:
            raise ValueError("Gemini changed PCM sample rate within a turn")
        now = time.monotonic()
        self.last_audio_received_time = now
        raw_int16 = np.frombuffer(raw, dtype="<i2")
        if len(raw_int16):
            raw_float = raw_int16.astype(np.float32)
            if float(np.sqrt(np.mean(raw_float * raw_float))) > 45.0:
                self.last_voiced_audio_time = now
        if not self._first_audio:
            if self._captured_at is not None and self._sent_at is not None:
                self.measured_latency_ms = round((now - self._sent_at) * 1000)
                self.send_to_audio.add((now - self._sent_at) * 1000)
                self.capture_to_audio.add((now - self._captured_at) * 1000)
                self._pending_timing = PlaybackTiming(self._captured_at, now)
            self._first_audio = True
        samples = self._resampler.process(raw_int16)
        if self.on_audio_chunk and len(samples):
            self.on_audio_chunk(samples, self._pending_timing)
            self._pending_timing = None

    def _complete_turn(self) -> None:
        if self._resampler is not None:
            tail = self._resampler.process(np.empty(0, dtype=np.int16), last=True)
            if self.on_audio_chunk and len(tail):
                self.on_audio_chunk(tail, self._pending_timing)
        self._resampler = None
        self._source_rate = None
        self._pending_timing = None
        self.is_turn_complete = True
        self._awaiting_response = False
        self._turn_done.set()
        self._captured_at = self._sent_at = None
        self._first_audio = False
        self.last_audio_received_time = 0.0
        self.last_voiced_audio_time = 0.0
        if self.on_turn_complete:
            self.on_turn_complete()

    async def run(self, input_queue: asyncio.Queue) -> None:
        self._runner = asyncio.current_task()
        self._finished.clear()
        self._connected.clear()
        try:
            await self._run(input_queue)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._report_error(str(exc), "SESSION_ERROR")
        finally:
            self.is_running = False
            self._connected.set()
            self._finished.set()

    async def _run(self, input_queue: asyncio.Queue) -> None:
        """Runs bidirectional streaming audio translation session with Gemini Live API."""
        self.is_running = True
        self._finished.clear()
        self._connected.clear()
        self.is_turn_complete = False
        self._turn_done.clear()
        self._captured_at = self._sent_at = None
        self._first_audio = self._awaiting_response = False
        self._failed = self._has_audio_input = self._drain_incomplete = False
        self._resampler = None
        self._source_rate = None
        self._pending_timing = None
        self._resumption_handle = None
        self._reconnect_requested = False
        self._reconnect_event.clear()
        self.last_audio_received_time = 0.0
        self.last_voiced_audio_time = 0.0
        self.measured_latency_ms = None
        self.send_to_audio = LatencyStats()
        self.capture_to_audio = LatencyStats()
        self.capture_to_playback = LatencyStats()
        self.receive_to_playback = LatencyStats()
        self.send_wait = LatencyStats()
        self.simulated = not self.client or not self.api_key

        if self.simulated:
            self._report_error(
                "Gemini API ключ не вказано. Демонстраційний режим, метрики перекладу недоступні.",
                "NO_API_KEY",
            )
            self._connected.set()
            try:
                await self._run_simulation(input_queue)
            finally:
                self.is_running = False
                self._finished.set()
            return

        if self.voice_name not in VALID_VOICE_IDS:
            self.voice_name = "Aoede" if self.channel_name == "incoming" else "Puck"

        try:
            while self.is_running:
                self._reconnect_requested = False
                self._reconnect_event.clear()
                config = self._build_live_config()
                stream_ended_at: Optional[float] = None

                async with self.client.aio.live.connect(model=self.model, config=config) as session:
                    self._connected.set()

                    async def send_audio_worker() -> None:
                        nonlocal stream_ended_at
                        while self.is_running and not self._reconnect_requested:
                            get_task = asyncio.create_task(input_queue.get())
                            reconnect_task = asyncio.create_task(self._reconnect_event.wait())
                            done, pending = await asyncio.wait(
                                {get_task, reconnect_task},
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            for task in pending:
                                task.cancel()
                            await asyncio.gather(*pending, return_exceptions=True)

                            if reconnect_task in done and get_task not in done:
                                return

                            chunk = get_task.result()
                            if chunk is None:
                                stream_ended_at = time.monotonic()
                                await session.send_realtime_input(audio_stream_end=True)
                                return
                            if not isinstance(chunk, CapturedAudio):
                                raise TypeError("Audio input must include a monotonic capture timestamp")
                            now = time.monotonic()
                            self.send_wait.add((now - chunk.captured_at) * 1000)
                            if now - chunk.captured_at > 5.0:
                                raise RuntimeError(
                                    "Аудіо відстає більш ніж на 5 с; сесію зупинено без прихованої втрати мовлення."
                                )

                            if chunk.rms is not None:
                                rms = chunk.rms
                                has_signal = rms > 0.0
                            else:
                                pcm = np.frombuffer(chunk.data, dtype="<i2").astype(np.float32)
                                has_signal = bool(np.any(pcm))
                                rms = float(np.sqrt(np.mean(pcm * pcm))) if len(pcm) else 0.0

                            if has_signal:
                                self._has_audio_input = True
                                self._awaiting_response = True
                                self.is_turn_complete = False
                                self._turn_done.clear()
                            if rms > 300.0 and self._captured_at is None:
                                self._captured_at = chunk.captured_at
                                self._sent_at = now
                            await session.send_realtime_input(
                                audio=types.Blob(data=chunk.data, mime_type=f"audio/pcm;rate={self.sample_rate}")
                            )

                    async def receive_audio_worker() -> None:
                        while self.is_running:
                            received = False
                            completed = False
                            last_content = None
                            async for response in session.receive():
                                received = True
                                resumption_update = getattr(response, "session_resumption_update", None)
                                if resumption_update and getattr(resumption_update, "new_handle", None):
                                    self._resumption_handle = resumption_update.new_handle

                                if getattr(response, "go_away", None) is not None and self._resumption_handle:
                                    self._reconnect_requested = True
                                    self._reconnect_event.set()
                                    return

                                content = response.server_content
                                last_content = content
                                if not content:
                                    continue
                                if content.interrupted:
                                    self._resampler = None
                                    self._source_rate = None
                                    self._pending_timing = None
                                    self._first_audio = False
                                    if self.on_interrupt:
                                        self.on_interrupt()
                                    continue
                                if content.model_turn:
                                    for part in content.model_turn.parts or []:
                                        if part.inline_data and part.inline_data.data:
                                            self._emit_audio(
                                                part.inline_data.data,
                                                part.inline_data.mime_type or "audio/pcm;rate=24000",
                                            )
                                if content.input_transcription and content.input_transcription.text and self.on_stt_result:
                                    self.on_stt_result(content.input_transcription.text, True)
                                if content.output_transcription and content.output_transcription.text and self.on_translated_result:
                                    self.on_translated_result(content.output_transcription.text)
                                if content.turn_complete:
                                    self._complete_turn()
                                    completed = True
                            if not received:
                                raise ConnectionError("Gemini closed the audio receive stream")
                            if not completed and getattr(last_content, "interaction_status", None) == types.InteractionStatus.IDLE:
                                self._complete_turn()

                    sender = asyncio.create_task(send_audio_worker())
                    receiver = asyncio.create_task(receive_audio_worker())
                    self._tasks = {sender, receiver}
                    done, _ = await asyncio.wait(self._tasks, return_when=asyncio.FIRST_COMPLETED)

                    if self._reconnect_requested:
                        if not sender.done():
                            sender.cancel()
                        await asyncio.gather(sender, receiver, return_exceptions=True)
                        self._tasks.clear()
                        continue

                    if receiver in done:
                        await receiver
                        raise ConnectionError("Gemini receiver stopped unexpectedly")
                    await sender

                    if self._awaiting_response and not self._turn_done.is_set():
                        turn_wait = asyncio.create_task(self._turn_done.wait())

                        async def idle_tail_watcher() -> None:
                            # Continuous live-translate streams often omit turn_complete and keep
                            # emitting silent PCM frames; settle cleanly once voiced output is idle.
                            while not self._turn_done.is_set():
                                await asyncio.sleep(0.1)
                                if stream_ended_at is None:
                                    continue
                                now = time.monotonic()
                                if self.last_voiced_audio_time > 0.0:
                                    anchor = max(self.last_voiced_audio_time, stream_ended_at)
                                    if (now - anchor) >= self.idle_drain_tail_s:
                                        self._complete_turn()
                                        return
                                elif self.last_audio_received_time > 0.0:
                                    anchor = max(self.last_audio_received_time, stream_ended_at)
                                    if (now - anchor) >= self.idle_drain_tail_s:
                                        self._complete_turn()
                                        return

                        tail_watch = asyncio.create_task(idle_tail_watcher())
                        self._tasks.update({turn_wait, tail_watch})
                        done, _ = await asyncio.wait(
                            {turn_wait, receiver, tail_watch},
                            timeout=self._drain_timeout,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if receiver in done:
                            await receiver
                        if not self._turn_done.is_set():
                            self._drain_incomplete = True
                            print(
                                f"[GeminiLive:{self.channel_name}] Final turn not completed within "
                                f"{self._drain_timeout:.1f}s; closing session."
                            )
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.is_running:
                message = str(exc)
                if isinstance(exc, APIError):
                    message = f"Gemini API [{exc.code}]: {exc.message}"
                self._report_error(message, "SESSION_ERROR")
        finally:
            self.is_running = False
            for task in self._tasks:
                if not task.done():
                    task.cancel()
            if self._tasks:
                await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
            self._connected.set()
            self._finished.set()

    async def _run_simulation(self, input_queue: asyncio.Queue) -> None:
        last_tone = 0.0
        while self.is_running:
            chunk = await input_queue.get()
            if chunk is None:
                self._complete_turn()
                return
            now = time.monotonic()
            if now - last_tone < 2.0:
                continue
            last_tone = now
            if self.on_translated_result:
                self.on_translated_result("Демонстраційний сигнал — це не переклад Gemini.")
            t = np.arange(round(self.output_sample_rate * 0.4)) / self.output_sample_rate
            tone = (np.sin(2 * np.pi * 440 * t) * 0.25 * 32767).astype(np.int16)
            if self.on_audio_chunk:
                self.on_audio_chunk(tone, None)
            if self.on_turn_complete:
                self.on_turn_complete()

    def stop(self) -> None:
        """Abort immediately; normal stop uses finish() to preserve the final speech turn."""
        self.is_running = False
        self._reconnect_event.set()
        for task in self._tasks:
            task.cancel()
        if self._runner is not None and not self._runner.done() and self._runner is not asyncio.current_task():
            self._runner.cancel()
