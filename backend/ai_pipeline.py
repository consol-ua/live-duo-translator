import asyncio
import os
import re
import time
from typing import Callable, Optional

import numpy as np
from google import genai
from google.genai import types
from google.genai.errors import APIError

from audio_support import CapturedAudio, LatencyStats, PlaybackTiming, StreamingResampler
from domains.translation import (
    AUTO_VOICE_ID,
    DEFAULT_MODEL,
    GEMINI_LIVE_API_VERSION,
    VALID_VOICE_NAMES,
    build_live_connect_config,
)


class GeminiLiveAudioSession:
    """Independent Gemini 4 Live Translate streaming session for a single audio channel."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        target_lang: str = "uk",
        voice_name: str = AUTO_VOICE_ID,
        sample_rate: int = 16000,
        channel_name: str = "channel",
        output_sample_rate: int = 24000,
        echo_target_language: bool = False,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self.target_lang = target_lang
        self.voice_name = voice_name if voice_name in VALID_VOICE_NAMES else AUTO_VOICE_ID
        self.sample_rate = sample_rate
        self.output_sample_rate = output_sample_rate
        self.channel_name = channel_name
        self.echo_target_language = echo_target_language
        self.model = model

        self.client: Optional[genai.Client] = None
        if self.api_key:
            self._init_client(self.api_key)

        self.is_running = False
        self.is_turn_complete = False
        self.last_audio_received_time = 0.0
        self.measured_latency_ms = None
        self._captured_at = None
        self._sent_at = None
        self._first_audio = False
        self._awaiting_response = False
        self._tasks = set()
        self._runner = None
        self._finished = asyncio.Event()
        self._turn_done = asyncio.Event()
        self._resampler = None
        self._source_rate = None
        self._pending_timing = None
        self._resume_handle: Optional[str] = None
        self.send_to_audio = LatencyStats()
        self.capture_to_audio = LatencyStats()
        self.capture_to_playback = LatencyStats()
        self.receive_to_playback = LatencyStats()
        self.send_wait = LatencyStats()
        self.simulated = False
        self._failed = False
        self._has_audio_input = False
        self._drain_timeout = 5.0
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
                http_options=types.HttpOptions(api_version=GEMINI_LIVE_API_VERSION),
            )
        except Exception as e:
            print(f"[GeminiLiveAudioSession:{self.channel_name}] Init client error: {e}")
            self.client = None

    def set_api_key(self, api_key: str) -> None:
        """Update Gemini API Key dynamically."""
        self._finished.clear()
        self.api_key = api_key.strip()
        if self.api_key:
            try:
                self.client = genai.Client(
                    api_key=self.api_key,
                    http_options=types.HttpOptions(api_version=GEMINI_LIVE_API_VERSION),
                )
            except Exception as e:
                self.client = None
                self._report_error(f"Помилка ініціалізації клієнта з ключем: {e}", "KEY_ERROR")
        else:
            self.client = None

    def set_voice(self, voice_name: str) -> bool:
        """Update voice name for speech synthesis when not running. Returns True if applied."""
        if self.is_running:
            print(f"[GeminiLiveAudioSession:{self.channel_name}] Warning: Voice change ignored during active session.")
            return False
        if voice_name in VALID_VOICE_NAMES:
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

    def metrics(self):
        return {
            "send_to_audio": self.send_to_audio.snapshot(),
            "capture_to_audio": self.capture_to_audio.snapshot(),
            "capture_to_playback_estimate": self.capture_to_playback.snapshot(),
            "receive_to_playback_estimate": self.receive_to_playback.snapshot(),
            "send_wait": self.send_wait.snapshot(),
            "simulated": self.simulated,
        }

    def mark_playback(self, timing: PlaybackTiming, submitted_at: float, output_latency: float):
        # Driver latency is an estimate, not an acoustic loopback measurement.
        estimated_at = submitted_at + output_latency
        self.capture_to_playback.add((estimated_at - timing.captured_at) * 1000)
        self.receive_to_playback.add((estimated_at - timing.received_at) * 1000)

    async def finish(self, input_queue, timeout: float = 5.0) -> bool:
        """Gracefully drain the session.

        `timeout` bounds how long we wait for the model's final speech turn.
        The outer guard is intentionally longer so the inner drain can expire
        first and finish cleanly instead of being reported as a hang.
        """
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

    def _emit_audio(self, raw: bytes, mime_type: str):
        match = re.search(r"rate=(\d+)", mime_type)
        source_rate = int(match.group(1)) if match else 24000
        if self._resampler is None:
            self._source_rate = source_rate
            self._resampler = StreamingResampler(source_rate, self.output_sample_rate)
        elif source_rate != self._source_rate:
            raise ValueError("Gemini changed PCM sample rate within a turn")
        now = time.monotonic()
        self.last_audio_received_time = now
        raw_samples = np.frombuffer(raw, dtype="<i2")
        if not self._first_audio:
            if self._captured_at is not None and self._sent_at is not None and np.any(raw_samples):
                self.measured_latency_ms = round((now - self._sent_at) * 1000)
                self.send_to_audio.add((now - self._sent_at) * 1000)
                self.capture_to_audio.add((now - self._captured_at) * 1000)
                self._pending_timing = PlaybackTiming(self._captured_at, now)
                self._first_audio = True
        samples = self._resampler.process(raw_samples)
        if self.on_audio_chunk and len(samples):
            self.on_audio_chunk(samples, self._pending_timing)
            self._pending_timing = None

    def _complete_turn(self):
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
        if self.on_turn_complete:
            self.on_turn_complete()

    async def run(self, input_queue: asyncio.Queue) -> None:
        self._runner = asyncio.current_task()
        self._finished.clear()
        try:
            await self._run(input_queue)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._report_error(str(exc), "SESSION_ERROR")
        finally:
            self.is_running = False
            self._finished.set()

    async def _run(self, input_queue: asyncio.Queue) -> None:
        """Runs bidirectional streaming audio translation session with Gemini Live API."""
        self.is_running = True
        self._finished.clear()
        self.is_turn_complete = False
        self._turn_done.clear()
        self._captured_at = self._sent_at = None
        self._first_audio = self._awaiting_response = False
        self._failed = self._has_audio_input = self._drain_incomplete = False
        self._resampler = None
        self._pending_timing = None
        self._resume_handle = None
        self.measured_latency_ms = None
        self.send_to_audio = LatencyStats()
        self.capture_to_audio = LatencyStats()
        self.capture_to_playback = LatencyStats()
        self.receive_to_playback = LatencyStats()
        self.send_wait = LatencyStats()
        self.simulated = not self.client or not self.api_key
        if self.simulated:
            self._report_error("Gemini API ключ не вказано. Демонстраційний режим, метрики перекладу недоступні.", "NO_API_KEY")
            try:
                await self._run_simulation(input_queue)
            finally:
                self.is_running = False
                self._finished.set()
            return

        if self.voice_name not in VALID_VOICE_NAMES:
            self.voice_name = AUTO_VOICE_ID

        config = build_live_connect_config(
            target_lang=self.target_lang,
            voice_name=self.voice_name,
            echo_target_language=self.echo_target_language,
            enable_transcriptions=True,
            resume_handle=self._resume_handle,
        )

        try:
            async with self.client.aio.live.connect(model=self.model, config=config) as session:
                mime_type = f"audio/pcm;rate={self.sample_rate}"

                async def send_audio_worker():
                    while self.is_running:
                        chunk = await input_queue.get()
                        if chunk is None:
                            await session.send_realtime_input(audio_stream_end=True)
                            return
                        if not isinstance(chunk, CapturedAudio):
                            raise TypeError("Audio input must include a monotonic capture timestamp")
                        now = time.monotonic()
                        self.send_wait.add((now - chunk.captured_at) * 1000)
                        if now - chunk.captured_at > 5.0:
                            raise RuntimeError("Аудіо відстає більш ніж на 5 с; сесію зупинено без прихованої втрати мовлення.")

                        pcm = np.frombuffer(chunk.data, dtype="<i2")
                        has_signal = bool(pcm.any())
                        if has_signal:
                            self._has_audio_input = True
                            self._awaiting_response = True
                            self.is_turn_complete = False
                            self._turn_done.clear()
                            if self._captured_at is None:
                                # Equivalent to RMS > 300 without sqrt on every chunk.
                                if float(np.mean(pcm.astype(np.float32) ** 2)) > 90000.0:
                                    self._captured_at = chunk.captured_at
                                    self._sent_at = now

                        await session.send_realtime_input(
                            audio=types.Blob(data=chunk.data, mime_type=mime_type)
                        )

                async def receive_audio_worker():
                    while self.is_running:
                        received = False
                        completed = False
                        last_content = None
                        async for response in session.receive():
                            received = True
                            resumption_update = getattr(response, "session_resumption_update", None)
                            if (
                                resumption_update
                                and getattr(resumption_update, "resumable", False)
                                and getattr(resumption_update, "new_handle", None)
                            ):
                                self._resume_handle = resumption_update.new_handle

                            content = response.server_content
                            last_content = content
                            if not content:
                                continue
                            if content.interrupted:
                                # Discard only this channel's interrupted output and filter state.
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
                                        self._emit_audio(part.inline_data.data, part.inline_data.mime_type or "audio/pcm;rate=24000")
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
                if receiver in done:
                    await receiver
                    raise ConnectionError("Gemini receiver stopped unexpectedly")
                await sender
                if self._awaiting_response and not self._turn_done.is_set():
                    turn_wait = asyncio.create_task(self._turn_done.wait())
                    self._tasks.add(turn_wait)
                    done, _ = await asyncio.wait({turn_wait, receiver}, timeout=self._drain_timeout, return_when=asyncio.FIRST_COMPLETED)
                    if receiver in done:
                        await receiver
                    if turn_wait not in done:
                        self._drain_incomplete = True
                        print(f"[GeminiLive:{self.channel_name}] Final turn not completed within {self._drain_timeout:.1f}s; closing session.")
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
            self._finished.set()

    async def _run_simulation(self, input_queue):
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

    def stop(self):
        """Abort immediately; normal stop uses finish() to preserve the final speech turn."""
        self.is_running = False
        for task in self._tasks:
            task.cancel()
        if self._runner is not None and not self._runner.done() and self._runner is not asyncio.current_task():
            self._runner.cancel()
