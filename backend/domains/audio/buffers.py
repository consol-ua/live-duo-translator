"""Streaming FIFO jitter buffer with adaptive underrun recovery."""

from __future__ import annotations

from collections import deque
import threading
import time
from typing import Optional

import numpy as np

from audio_support import AudioOverload, PlaybackTiming


class AudioStreamBuffer:
    """FIFO with explicit startup/recovery targets; never discard translated samples."""

    def __init__(
        self,
        sample_rate: int = 24000,
        jitter_buffer_ms: int = 20,
        min_jitter_ms: int = 20,
    ) -> None:
        self.sample_rate = sample_rate
        self.min_jitter_ms = max(0, min_jitter_ms)
        self.jitter_buffer_ms = max(self.min_jitter_ms, min(300, jitter_buffer_ms))
        self.recovery_ms = self.jitter_buffer_ms
        self._chunks: deque = deque()
        self._total_samples = 0
        self._is_buffering = True
        self._turn_ended = True
        self._was_playing = False
        self._last_adaptation = time.monotonic()
        self.underruns = 0
        self._lock = threading.Lock()

    def set_jitter_buffer_ms(self, ms: int) -> None:
        with self._lock:
            self.jitter_buffer_ms = max(self.min_jitter_ms, min(300, ms))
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
            self._chunks.append((samples.copy(), timing, now))
            self._total_samples += len(samples)
            self._turn_ended = False
            # Reduce recovery cushion after a stable five-second interval.
            if now - self._last_adaptation >= 5.0:
                self.recovery_ms = max(self.jitter_buffer_ms, self.recovery_ms - 10)
                self._last_adaptation = now

    def pop_with_timing(self, num_samples: int):
        with self._lock:
            if not self._total_samples:
                if self._was_playing and not self._turn_ended:
                    self.underruns += 1
                    self.recovery_ms = min(300, self.recovery_ms + 20)
                    self._last_adaptation = time.monotonic()
                self._was_playing = False
                self._is_buffering = True
                return None, []
            target_samples = self.target_buffer_samples
            if target_samples > 0 and self._is_buffering and not self._turn_ended:
                if self._total_samples < target_samples:
                    return None, []
            self._is_buffering = False
            self._was_playing = True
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
                self.underruns += 1
                self.recovery_ms = min(300, self.recovery_ms + 20)
                self._last_adaptation = time.monotonic()
                self._is_buffering = True
                self._was_playing = False
            return output, timings

    def pop(self, num_samples: int) -> Optional[np.ndarray]:
        return self.pop_with_timing(num_samples)[0]

    def flush(self) -> None:
        with self._lock:
            self._turn_ended = True
            self._is_buffering = False

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0
            self._is_buffering = True
            self._turn_ended = True
            self._was_playing = False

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
