"""Multi-channel PyAudio engine for bidirectional translation, dubbing, and testing."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import os
from pathlib import Path
import threading
import time
from typing import Callable, Dict, List, Optional
import wave

import numpy as np
import pyaudio

from audio_support import AudioInputQueue, PlaybackTiming, StreamingResampler
from config import DEFAULT_JITTER_BUFFER_MS
from dsp import AudioStreamBuffer, SmartDuckingDSP

logger = logging.getLogger(__name__)

__all__ = ["AudioStreamBuffer", "SmartDuckingDSP", "DualChannelAudioEngine"]


class DualChannelAudioEngine:
    """High-performance audio engine for bidirectional translation, sample playback, and mic testing."""

    def __init__(
        self,
        format_type: int = pyaudio.paInt16,
        channels: int = 1,
        rate: int = 16000,
        chunk_size: Optional[int] = None,
        output_rate: int = 24000,
    ) -> None:
        self.format_type = format_type
        self.channels = channels
        self.rate = rate
        chunk_ms = int(os.environ.get("AUDIO_CHUNK_MS", "20"))
        if chunk_ms not in (10, 20, 32):
            raise ValueError("AUDIO_CHUNK_MS must be 10, 20 or 32")
        self.chunk_size = chunk_size or int(rate * chunk_ms / 1000)
        self.output_rate = output_rate
        self.output_chunk_size = round(self.chunk_size * output_rate / rate)

        self.p: pyaudio.PyAudio = pyaudio.PyAudio()

        # Outgoing streams
        self.my_mic_stream: Optional[pyaudio.Stream] = None
        self.call_virtual_mic_stream: Optional[pyaudio.Stream] = None

        # Incoming streams
        self.call_input_stream: Optional[pyaudio.Stream] = None
        self.headphones_stream: Optional[pyaudio.Stream] = None

        # Mic testing stream
        self.mic_test_stream: Optional[pyaudio.Stream] = None

        # Input Queues for Gemini Live
        self.outgoing_input_queue = AudioInputQueue(rate, self.chunk_size)
        self.incoming_input_queue = AudioInputQueue(rate, self.chunk_size)

        # Low-latency 30 ms default startup cushion; adapts pause-aware on jitter.
        self.outgoing_playback_buffer = AudioStreamBuffer(
            sample_rate=output_rate,
            jitter_buffer_ms=DEFAULT_JITTER_BUFFER_MS,
        )
        self.incoming_playback_buffer = AudioStreamBuffer(
            sample_rate=output_rate,
            jitter_buffer_ms=DEFAULT_JITTER_BUFFER_MS,
        )

        # Mic Test Audio Collector (Recorded translated PCM)
        self.mic_test_recorded_pcm: List[np.ndarray] = []
        self._recording_mic_test = False
        self.mic_test_file_path: Path = Path(__file__).parent / "samples" / "mic_test_result.wav"

        # Smart Ducking DSP Engine (Fast 25ms attack)
        self.incoming_ducking_dsp = SmartDuckingDSP(
            sample_rate=output_rate,
            ducking_factor=0.2,
            attack_ms=25.0,
            hold_ms=350.0,
            release_ms=150.0,
        )

        # Status flags
        self.is_call_running: bool = False
        self.is_dubbing_running: bool = False
        self.is_sample_running: bool = False
        self.is_mic_test_running: bool = False
        self.is_incoming_ducking: bool = False

        # Dedicated thread pool so PortAudio C calls never contend with FastAPI's default pool.
        self._io_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="audio-io")
        self._stream_lock: threading.Lock = threading.Lock()
        self._io_locks: Dict[int, threading.Lock] = {}
        self._output_latencies: Dict[int, float] = {}
        self._playback_tasks: set[asyncio.Task] = set()
        self._outgoing_playback_running = False
        self._incoming_playback_running = False
        self._background = AudioStreamBuffer(output_rate, 30)
        self._background_resampler = StreamingResampler(rate, output_rate)
        self._silence_output = np.zeros(self.output_chunk_size, dtype=np.int16)
        self._silence_output_bytes = self._silence_output.tobytes()
        self._silence_input_bytes = b"\x00" * (self.chunk_size * 2 * self.channels)

        self.on_audio_error = None
        self.on_outgoing_playback = None
        self.on_incoming_playback = None
        self.input_overflows = 0
        self.output_underflows = 0

        # Telemetry Callbacks
        self.outgoing_telemetry_cb: Optional[Callable[[float], None]] = None
        self.incoming_telemetry_cb: Optional[Callable[[float, bool], None]] = None

    def list_devices(self) -> List[Dict[str, str | int]]:
        """List all available audio input and output devices."""
        devices: List[Dict[str, str | int]] = []
        with self._stream_lock:
            has_active_streams = (
                self.is_call_running
                or self.is_dubbing_running
                or self.is_sample_running
                or self.is_mic_test_running
                or any(
                    getattr(self, attr, None) is not None
                    for attr in (
                        "my_mic_stream",
                        "call_virtual_mic_stream",
                        "call_input_stream",
                        "headphones_stream",
                        "mic_test_stream",
                    )
                )
            )
            if not has_active_streams:
                try:
                    if hasattr(self.p, "terminate"):
                        self.p.terminate()
                    self.p = pyaudio.PyAudio()
                except Exception as exc:
                    logger.warning("Failed to refresh PyAudio devices: %s", exc)

            device_count = self.p.get_device_count() if hasattr(self.p, "get_device_count") else 0
            for i in range(device_count):
                try:
                    info = self.p.get_device_info_by_index(i)
                    devices.append(
                        {
                            "index": i,
                            "name": str(info.get("name")),
                            "max_input_channels": int(info.get("maxInputChannels", 0)),
                            "max_output_channels": int(info.get("maxOutputChannels", 0)),
                            "default_sample_rate": int(info.get("defaultSampleRate", 0)),
                        }
                    )
                except Exception:
                    pass
        return devices

    def set_ducking_factor(self, factor: float) -> None:
        self.incoming_ducking_dsp.set_ducking_factor(factor)

    def set_jitter_buffer_ms(self, ms: int) -> None:
        self.outgoing_playback_buffer.set_jitter_buffer_ms(ms)
        self.incoming_playback_buffer.set_jitter_buffer_ms(ms)

    @staticmethod
    def _calculate_rms(audio_data: np.ndarray) -> float:
        if len(audio_data) == 0:
            return 0.0
        float_data = audio_data.astype(np.float32)
        return float(np.sqrt(np.mean(float_data * float_data)))

    @staticmethod
    def _rms_to_db(rms: float) -> float:
        if rms > 0.0:
            return float(20.0 * np.log10(rms / 32767.0))
        return -100.0

    def _calculate_rms_db(self, audio_data: np.ndarray) -> float:
        return self._rms_to_db(self._calculate_rms(audio_data))

    def _safe_read(self, stream, chunk_size):
        if stream is None:
            return None
        lock = self._io_locks.get(id(stream))
        if lock is None:
            return None
        with lock:
            try:
                return stream.read(chunk_size, exception_on_overflow=False)
            except OSError as exc:
                err_msg = str(exc).lower()
                if getattr(exc, "errno", None) == pyaudio.paInputOverflowed or "overflow" in err_msg:
                    self.input_overflows += 1
                    if chunk_size == self.chunk_size:
                        return self._silence_input_bytes
                    return b"\x00" * (chunk_size * 2 * self.channels)
                if getattr(exc, "errno", None) == -9988 or "stream closed" in err_msg or "not open" in err_msg:
                    return None
                raise

    def _safe_write(self, stream, data):
        if stream is None:
            return False
        lock = self._io_locks.get(id(stream))
        if lock is None:
            return False
        with lock:
            try:
                stream.write(data, exception_on_underflow=False)
            except OSError as exc:
                err_msg = str(exc).lower()
                if getattr(exc, "errno", None) == pyaudio.paOutputUnderflowed or "underflow" in err_msg:
                    self.output_underflows += 1
                    return True
                if getattr(exc, "errno", None) == -9988 or "stream closed" in err_msg or "not open" in err_msg:
                    return False
                raise
        return True

    def _open_stream(self, **kwargs):
        stream = self.p.open(**kwargs)
        stream_id = id(stream)
        self._io_locks[stream_id] = threading.Lock()
        if kwargs.get("output"):
            try:
                self._output_latencies[stream_id] = float(stream.get_output_latency())
            except Exception:
                self._output_latencies[stream_id] = 0.0
        return stream

    def _safe_close_stream(self, stream_attr):
        with self._stream_lock:
            stream = getattr(self, stream_attr, None)
            if stream is not None:
                stream_id = id(stream)
                lock = self._io_locks.get(stream_id)
                if lock is not None:
                    with lock:
                        self._close_stream_handle(stream)
                else:
                    self._close_stream_handle(stream)
                setattr(self, stream_attr, None)
                self._io_locks.pop(stream_id, None)
                self._output_latencies.pop(stream_id, None)

    @staticmethod
    def _close_stream_handle(stream) -> None:
        try:
            if stream.is_active():
                stream.stop_stream()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def _prepare(self):
        self._drain_queues()
        self.outgoing_playback_buffer.reset()
        self.incoming_playback_buffer.reset()
        self._background.reset()
        self._background_resampler = StreamingResampler(self.rate, self.output_rate)
        self.input_overflows = self.output_underflows = 0
        self.incoming_ducking_dsp.current_gain = 1.0
        self.incoming_ducking_dsp.last_voice_activity_time = 0.0
        self.incoming_ducking_dsp.is_active = False

    def start_playback(self, outgoing=False, incoming=False):
        self._outgoing_playback_running = outgoing and self.call_virtual_mic_stream is not None
        self._incoming_playback_running = incoming
        for channel, enabled in (("outgoing", self._outgoing_playback_running), ("incoming", incoming)):
            if enabled:
                task = asyncio.create_task(self._playback_loop(channel), name=f"playback-{channel}")
                self._playback_tasks.add(task)
                task.add_done_callback(self._playback_tasks.discard)

    async def _playback_loop(self, channel):
        outgoing = channel == "outgoing"
        buffer = self.outgoing_playback_buffer if outgoing else self.incoming_playback_buffer
        callback = self.on_outgoing_playback if outgoing else self.on_incoming_playback
        loop = asyncio.get_running_loop()
        try:
            while (self._outgoing_playback_running if outgoing else self._incoming_playback_running):
                stream = self.call_virtual_mic_stream if outgoing else self.headphones_stream
                if stream is None:
                    break
                audio, timings = buffer.pop_with_timing(self.output_chunk_size)
                if outgoing:
                    payload = audio.tobytes() if audio is not None else self._silence_output_bytes
                else:
                    background = self._background.pop(self.output_chunk_size)
                    if audio is None and background is None and not self.incoming_ducking_dsp.is_active:
                        payload = self._silence_output_bytes
                        self.is_incoming_ducking = False
                    else:
                        if background is None:
                            background = self._silence_output
                        output, self.is_incoming_ducking = self.incoming_ducking_dsp.process(background, audio)
                        payload = output.tobytes()
                submitted_at = time.monotonic()
                latency = self._output_latencies.get(id(stream), 0.0)
                written = await loop.run_in_executor(self._io_executor, self._safe_write, stream, payload)
                if not written:
                    break
                if callback:
                    for timing in timings:
                        callback(timing, submitted_at, latency)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            is_active = self._outgoing_playback_running if outgoing else self._incoming_playback_running
            if outgoing:
                self._outgoing_playback_running = False
            else:
                self._incoming_playback_running = False
            self.output_underflows += 1
            if is_active and self.on_audio_error:
                self.on_audio_error(f"Помилка відтворення {channel}: {exc}", "AUDIO_OUTPUT")

    async def _finish_playback(self, timeout):
        self.outgoing_playback_buffer.flush()
        self.incoming_playback_buffer.flush()
        self._background.flush()
        deadline = time.monotonic() + timeout
        while ((self._outgoing_playback_running and self.outgoing_playback_buffer.has_audio())
               or (self._incoming_playback_running and (self.incoming_playback_buffer.has_audio() or self._background.has_audio()))):
            if time.monotonic() >= deadline:
                if self.on_audio_error:
                    self.on_audio_error("Не вдалося повністю відтворити переклад до завершення таймауту.", "PLAYBACK_TIMEOUT")
                break
            await asyncio.sleep(0.01)
        self._outgoing_playback_running = self._incoming_playback_running = False
        if self._playback_tasks:
            await asyncio.gather(*list(self._playback_tasks), return_exceptions=True)
        return not (self.outgoing_playback_buffer.has_audio() or self.incoming_playback_buffer.has_audio() or self._background.has_audio())

    def diagnostics(self):
        return {
            "outgoing": {"input": self.outgoing_input_queue.snapshot(), "playback": self.outgoing_playback_buffer.snapshot()},
            "incoming": {"input": self.incoming_input_queue.snapshot(), "playback": self.incoming_playback_buffer.snapshot()},
            "input_errors": self.input_overflows,
            "output_errors": self.output_underflows,
            "chunk_ms": self.chunk_size * 1000 / self.rate,
            "output_rate": self.output_rate,
        }

    def push_outgoing_tts_chunk(self, chunk: np.ndarray, timing: Optional[PlaybackTiming] = None) -> None:
        if self._recording_mic_test:
            self.mic_test_recorded_pcm.append(chunk.copy())
        else:
            self.outgoing_playback_buffer.push(chunk, timing)

    def push_incoming_tts_chunk(self, chunk: np.ndarray, timing: Optional[PlaybackTiming] = None) -> None:
        self.incoming_playback_buffer.push(chunk, timing)

    def clear_playback_buffers(self) -> None:
        self.outgoing_playback_buffer.clear()
        self.incoming_playback_buffer.clear()

    def start_call(
        self,
        my_mic_index: Optional[int] = None,
        call_virtual_mic_index: Optional[int] = None,
        call_input_index: Optional[int] = None,
        headphones_index: Optional[int] = None,
    ) -> None:
        if self.is_call_running:
            return

        self._prepare()

        with self._stream_lock:
            self.my_mic_stream = self._open_stream(
                format=self.format_type,
                channels=self.channels,
                rate=self.rate,
                input=True,
                input_device_index=my_mic_index,
                frames_per_buffer=self.chunk_size,
            )

            if call_virtual_mic_index is not None:
                self.call_virtual_mic_stream = self._open_stream(
                    format=self.format_type,
                    channels=self.channels,
                    rate=self.output_rate,
                    output=True,
                    output_device_index=call_virtual_mic_index,
                    frames_per_buffer=self.output_chunk_size,
                )

            if call_input_index is not None:
                self.call_input_stream = self._open_stream(
                    format=self.format_type,
                    channels=self.channels,
                    rate=self.rate,
                    input=True,
                    input_device_index=call_input_index,
                    frames_per_buffer=self.chunk_size,
                )

            self.headphones_stream = self._open_stream(
                format=self.format_type,
                channels=self.channels,
                rate=self.output_rate,
                output=True,
                output_device_index=headphones_index,
                frames_per_buffer=self.output_chunk_size,
            )

        self.is_call_running = True

    async def graceful_stop_call(self, timeout: float = 15.0) -> bool:
        self.is_call_running = False
        complete = await self._finish_playback(timeout)
        await asyncio.to_thread(self.stop_call)
        return complete

    def stop_call(self) -> None:
        self.is_call_running = False
        self._outgoing_playback_running = self._incoming_playback_running = False

        for stream_attr in (
            "my_mic_stream",
            "call_virtual_mic_stream",
            "call_input_stream",
            "headphones_stream",
        ):
            self._safe_close_stream(stream_attr)

        self._drain_queues()
        self.clear_playback_buffers()

    def start_dubbing(
        self,
        input_device_index: Optional[int] = None,
        headphones_index: Optional[int] = None,
    ) -> None:
        if self.is_dubbing_running:
            return

        self._prepare()

        with self._stream_lock:
            if input_device_index is not None:
                self.call_input_stream = self._open_stream(
                    format=self.format_type,
                    channels=self.channels,
                    rate=self.rate,
                    input=True,
                    input_device_index=input_device_index,
                    frames_per_buffer=self.chunk_size,
                )

            self.headphones_stream = self._open_stream(
                format=self.format_type,
                channels=self.channels,
                rate=self.output_rate,
                output=True,
                output_device_index=headphones_index,
                frames_per_buffer=self.output_chunk_size,
            )

        self.is_dubbing_running = True

    async def graceful_stop_dubbing(self, timeout: float = 15.0) -> bool:
        self.is_dubbing_running = False
        complete = await self._finish_playback(timeout)
        await asyncio.to_thread(self.stop_dubbing)
        return complete

    def stop_dubbing(self) -> None:
        self.is_dubbing_running = False
        self._incoming_playback_running = False

        for stream_attr in ("call_input_stream", "headphones_stream"):
            self._safe_close_stream(stream_attr)

        self._drain_queues()
        self.clear_playback_buffers()

    def start_sample_test(self, headphones_index: Optional[int] = None) -> None:
        if self.is_sample_running:
            return

        self._prepare()

        with self._stream_lock:
            self.headphones_stream = self._open_stream(
                format=self.format_type,
                channels=self.channels,
                rate=self.output_rate,
                output=True,
                output_device_index=headphones_index,
                frames_per_buffer=self.output_chunk_size,
            )
        self.is_sample_running = True

    def stop_sample_test(self) -> None:
        self.is_sample_running = False
        self._incoming_playback_running = False
        self._safe_close_stream("headphones_stream")
        self._drain_queues()
        self.clear_playback_buffers()

    def start_mic_test(self, mic_index: Optional[int] = None) -> None:
        """Start microphone test recording session."""
        if self.is_mic_test_running:
            return

        self.mic_test_recorded_pcm = []
        self._prepare()

        with self._stream_lock:
            self.mic_test_stream = self._open_stream(
                format=self.format_type,
                channels=self.channels,
                rate=self.rate,
                input=True,
                input_device_index=mic_index,
                frames_per_buffer=self.chunk_size,
            )
        self.is_mic_test_running = True
        self._recording_mic_test = True

    def stop_mic_test(self) -> Optional[str]:
        """Stop mic test recording and save translated WAV file."""
        self.is_mic_test_running = False
        self._recording_mic_test = False
        self._safe_close_stream("mic_test_stream")
        self._drain_queues()

        if len(self.mic_test_recorded_pcm) > 0:
            full_audio = np.concatenate(self.mic_test_recorded_pcm)
            self.mic_test_file_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(self.mic_test_file_path), "wb") as wf:
                wf.setnchannels(self.channels)
                wf.setsampwidth(2)
                wf.setframerate(self.output_rate)
                wf.writeframes(full_audio.tobytes())
            return str(self.mic_test_file_path)
        return None

    def _drain_queues(self) -> None:
        for q in (self.outgoing_input_queue, self.incoming_input_queue):
            while not q.empty():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    break

    async def _capture_loop(self, stream_attr, queue, active, telemetry=None, background=False):
        loop = asyncio.get_running_loop()
        try:
            while active():
                stream = getattr(self, stream_attr)
                if stream is None:
                    return
                raw = await loop.run_in_executor(self._io_executor, self._safe_read, stream, self.chunk_size)
                if raw is None:
                    return
                captured_at = time.monotonic() - self.chunk_size / self.rate
                samples = np.frombuffer(raw, dtype=np.int16)
                rms = self._calculate_rms(samples)
                queue.capture(raw, captured_at, rms=rms)
                if background:
                    converted = self._background_resampler.process(samples)
                    self._background.push(converted)
                    self._background.flush()
                if telemetry:
                    telemetry(self._rms_to_db(rms))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.input_overflows += 1
            if active() and self.on_audio_error:
                self.on_audio_error(f"Помилка захоплення: {exc}", "AUDIO_INPUT")

    async def outgoing_process_loop(self):
        await self._capture_loop(
            "my_mic_stream",
            self.outgoing_input_queue,
            lambda: self.is_call_running,
            self.outgoing_telemetry_cb,
        )

    async def mic_test_loop(self):
        await self._capture_loop(
            "mic_test_stream",
            self.outgoing_input_queue,
            lambda: self.is_mic_test_running,
            self.outgoing_telemetry_cb,
        )

    async def incoming_process_loop(self):
        def telemetry(db):
            if self.incoming_telemetry_cb:
                self.incoming_telemetry_cb(db, self.is_incoming_ducking)

        await self._capture_loop(
            "call_input_stream",
            self.incoming_input_queue,
            lambda: self.is_call_running or self.is_dubbing_running,
            telemetry,
            background=True,
        )
        tail = self._background_resampler.process(np.empty(0, dtype=np.int16), last=True)
        self._background.push(tail)
        self._background.flush()

    async def sample_playback_loop(self, sample_filepath: str):
        """Feed a WAV at absolute real-time deadlines; playback has its own device clock."""
        with wave.open(sample_filepath, "rb") as wf:
            if wf.getframerate() != self.rate or wf.getnchannels() != 1 or wf.getsampwidth() != 2:
                raise ValueError("Sample must be mono 16-bit PCM at 16 kHz")
            started_at = time.monotonic()
            frames_sent = 0
            while self.is_sample_running:
                raw = wf.readframes(self.chunk_size)
                if not raw:
                    break
                capture_at = started_at + frames_sent / self.rate
                await asyncio.sleep(max(0.0, capture_at - time.monotonic()))
                if not self.is_sample_running:
                    break
                samples = np.frombuffer(raw, dtype=np.int16)
                rms = self._calculate_rms(samples)
                self.incoming_input_queue.capture(raw, capture_at, rms=rms)
                self._background.push(self._background_resampler.process(samples))
                self._background.flush()
                frames_sent += len(samples)
                if self.incoming_telemetry_cb:
                    self.incoming_telemetry_cb(self._rms_to_db(rms), self.is_incoming_ducking)
            await asyncio.sleep(max(0.0, started_at + frames_sent / self.rate - time.monotonic()))
            self._background.push(self._background_resampler.process(np.empty(0, dtype=np.int16), last=True))
            self._background.flush()

    def terminate(self) -> None:
        """Cleanup PyAudio instance and audio I/O executor."""
        self.stop_call()
        self.stop_dubbing()
        self.stop_sample_test()
        self.stop_mic_test()
        self._io_executor.shutdown(wait=False, cancel_futures=True)
        with self._stream_lock:
            try:
                self.p.terminate()
            except Exception:
                pass
