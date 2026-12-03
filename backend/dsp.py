"""Real-time audio buffering and sidechain ducking DSP."""
from __future__ import annotations

from collections import deque
import threading
import time
from typing import Optional

import numpy as np

from audio_support import AudioOverload, PlaybackTiming
from config import DEFAULT_JITTER_BUFFER_MS, MAX_JITTER_BUFFER_MS, MIN_JITTER_BUFFER_MS


class AudioStreamBuffer:
    """FIFO with pause-aware adaptive recovery; never discards translated samples."""

    PAUSE_RESET_THRESHOLD_S: float = 0.55
    RECOVERY_DECAY_INTERVAL_S: float = 4.0

    def __init__(self, sample_rate: int = 24000, jitter_buffer_ms: int = DEFAULT_JITTER_BUFFER_MS):
        self.sample_rate = sample_rate
        self.jitter_buffer_ms = max(MIN_JITTER_BUFFER_MS, min(MAX_JITTER_BUFFER_MS, jitter_buffer_ms))
        self.recovery_ms = self.jitter_buffer_ms
        self._chunks: deque[tuple[np.ndarray, Optional[PlaybackTiming], float]] = deque()
        self._total_samples = 0
        self._is_buffering = True
        self._turn_ended = True
        self._was_playing = False
        self._last_adaptation = time.monotonic()
        self._underrun_at: Optional[float] = None
        self.underruns = 0
        self._lock = threading.Lock()

    def set_jitter_buffer_ms(self, ms: int) -> None:
        with self._lock:
            self.jitter_buffer_ms = max(MIN_JITTER_BUFFER_MS, min(MAX_JITTER_BUFFER_MS, ms))
            self.recovery_ms = self.jitter_buffer_ms

    @property
    def target_buffer_samples(self) -> int:
        return int(self.sample_rate * self.recovery_ms / 1000)

    def push(self, samples: np.ndarray, timing: Optional[PlaybackTiming] = None) -> None:
        if not len(samples):
            return
        with self._lock:
            if self._total_samples + len(samples) > self.sample_rate * 15:
                raise AudioOverload("Буфер перекладу перевищив 15 с; відтворення не встигає за потоком.")
            now = time.monotonic()
            # Natural inter-phrase gaps (>= 0.55s) in continuous streams should not permanently inflate recovery_ms.
            if self._underrun_at is not None:
                if (now - self._underrun_at) >= self.PAUSE_RESET_THRESHOLD_S:
                    self.recovery_ms = self.jitter_buffer_ms
                self._underrun_at = None
            elif now - self._last_adaptation >= self.RECOVERY_DECAY_INTERVAL_S:
                self.recovery_ms = max(self.jitter_buffer_ms, self.recovery_ms - 10)
                self._last_adaptation = now
            self._chunks.append((samples.copy(), timing, now))
            self._total_samples += len(samples)
            self._turn_ended = False

    def pop_with_timing(self, num_samples: int):
        with self._lock:
            if not self._total_samples:
                if self._was_playing and not self._turn_ended:
                    now = time.monotonic()
                    self.underruns += 1
                    self._underrun_at = now
                    self.recovery_ms = min(MAX_JITTER_BUFFER_MS, self.recovery_ms + 20)
                    self._last_adaptation = now
                self._was_playing = False
                self._is_buffering = True
                return None, []
            if self._is_buffering and not self._turn_ended:
                if self._total_samples < self.target_buffer_samples:
                    return None, []
            self._is_buffering = False
            self._was_playing = True
            self._underrun_at = None

            # Zero-copy fast path when the head chunk matches num_samples exactly.
            head_chunk, head_timing, _ = self._chunks[0]
            if len(head_chunk) == num_samples:
                self._chunks.popleft()
                self._total_samples -= num_samples
                timings = [head_timing] if head_timing is not None else []
                return head_chunk, timings

            output = np.zeros(num_samples, dtype=np.int16)
            written = 0
            timings = []
            while written < num_samples and self._chunks:
                chunk, timing, received_at = self._chunks.popleft()
                count = min(len(chunk), num_samples - written)
                output[written:written + count] = chunk[:count]
                if timing is not None:
                    timings.append(timing)
                written += count
                self._total_samples -= count
                if count < len(chunk):
                    self._chunks.appendleft((chunk[count:], None, received_at))
            if written < num_samples and not self._turn_ended:
                now = time.monotonic()
                self.underruns += 1
                self._underrun_at = now
                self.recovery_ms = min(MAX_JITTER_BUFFER_MS, self.recovery_ms + 20)
                self._last_adaptation = now
                self._is_buffering = True
                self._was_playing = False
            return output, timings

    def pop(self, num_samples: int) -> Optional[np.ndarray]:
        return self.pop_with_timing(num_samples)[0]

    def flush(self) -> None:
        with self._lock:
            self._turn_ended = True
            self._is_buffering = False
            self._underrun_at = None

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0
            self._is_buffering = True
            self._turn_ended = True
            self._was_playing = False
            self._underrun_at = None

    def reset(self) -> None:
        self.clear()
        self.underruns = 0
        self.recovery_ms = self.jitter_buffer_ms
        self._last_adaptation = time.monotonic()

    def has_audio(self) -> bool:
        with self._lock:
            return self._total_samples > 0

    def snapshot(self) -> dict:
        with self._lock:
            age = (time.monotonic() - self._chunks[0][2]) * 1000 if self._chunks else 0.0
            return {
                "queued_ms": round(self._total_samples * 1000 / self.sample_rate, 1),
                "oldest_ms": round(age, 1),
                "target_ms": self.recovery_ms,
                "underruns": self.underruns,
                "overloaded": age > 1000,
            }


class SmartDuckingDSP:
    """Sidechain compression with smooth attack, hold time, and release curves."""

    def __init__(
        self,
        sample_rate: int = 16000,
        ducking_factor: float = 0.2,
        attack_ms: float = 40.0,
        hold_ms: float = 500.0,
        release_ms: float = 200.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.ducking_factor = max(0.0, min(1.0, ducking_factor))
        self.attack_ms = attack_ms
        self.hold_ms = hold_ms
        self.release_ms = release_ms

        self.current_gain: float = 1.0
        self.last_voice_activity_time: float = 0.0
        self.is_active: bool = False

    def set_ducking_factor(self, factor: float) -> None:
        self.ducking_factor = max(0.0, min(1.0, factor))

    def process(
        self,
        background_chunk: np.ndarray,
        voiceover_chunk: Optional[np.ndarray],
    ) -> tuple[np.ndarray, bool]:
        """Smoothly attenuate background audio and mix in voiceover."""
        chunk_len = len(background_chunk)
        if chunk_len == 0:
            return background_chunk, False

        now = time.monotonic()
        chunk_duration = chunk_len / self.sample_rate

        has_voiceover = voiceover_chunk is not None and bool(np.any(np.abs(voiceover_chunk) > 50))

        # Zero-allocation pass-through when idle and gain is unity.
        if (
            not has_voiceover
            and not self.is_active
            and abs(self.current_gain - 1.0) < 1e-6
            and (voiceover_chunk is None or len(voiceover_chunk) == 0)
        ):
            return background_chunk, False

        if has_voiceover:
            self.last_voice_activity_time = now
            target_gain = self.ducking_factor
            self.is_active = True
        else:
            time_since_voice = (now - self.last_voice_activity_time) * 1000.0
            if time_since_voice < self.hold_ms:
                target_gain = self.ducking_factor
                self.is_active = True
            else:
                target_gain = 1.0
                self.is_active = False

        if target_gain < self.current_gain:
            rate_per_sec = (1.0 - self.ducking_factor) / (self.attack_ms / 1000.0)
            end_gain = max(target_gain, self.current_gain - rate_per_sec * chunk_duration)
        else:
            rate_per_sec = (1.0 - self.ducking_factor) / (self.release_ms / 1000.0)
            end_gain = min(target_gain, self.current_gain + rate_per_sec * chunk_duration)

        bg_float = background_chunk.astype(np.float32)
        if abs(self.current_gain - end_gain) < 1e-6:
            ducked_bg = bg_float if abs(end_gain - 1.0) < 1e-6 else bg_float * end_gain
        else:
            gain_ramp = np.linspace(self.current_gain, end_gain, chunk_len, dtype=np.float32)
            ducked_bg = bg_float * gain_ramp
        self.current_gain = end_gain

        if voiceover_chunk is not None and len(voiceover_chunk) > 0:
            vo_float = voiceover_chunk.astype(np.float32)
            if len(vo_float) < chunk_len:
                vo_float = np.pad(vo_float, (0, chunk_len - len(vo_float)))
            elif len(vo_float) > chunk_len:
                vo_float = vo_float[:chunk_len]
            mixed = ducked_bg + vo_float
        else:
            mixed = ducked_bg

        mixed_clipped = np.clip(mixed, -32768, 32767).astype(np.int16)
        is_ducking = self.current_gain < 0.95 or self.is_active
        return mixed_clipped, is_ducking
