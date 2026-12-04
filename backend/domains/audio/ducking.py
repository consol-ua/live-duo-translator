"""Sidechain ducking DSP with smooth attack, hold, and release curves."""

from __future__ import annotations

import time
from typing import Optional

import numpy as np


class SmartDuckingDSP:
    """
    Sidechain compression with smooth attack, hold time, and release curves.
    Prevents volume pumping and audio popping between words.
    """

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
        """
        Smoothly attenuates background audio and mixes in the voiceover.
        Returns: (mixed_pcm_int16, is_ducking_active)
        """
        chunk_len = len(background_chunk)
        if chunk_len == 0:
            return background_chunk, False

        now = time.monotonic()
        chunk_duration = chunk_len / self.sample_rate

        has_voiceover = voiceover_chunk is not None and np.any(np.abs(voiceover_chunk) > 50)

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
            max_gain_delta = rate_per_sec * chunk_duration
            end_gain = max(target_gain, self.current_gain - max_gain_delta)
        else:
            rate_per_sec = (1.0 - self.ducking_factor) / (self.release_ms / 1000.0)
            max_gain_delta = rate_per_sec * chunk_duration
            end_gain = min(target_gain, self.current_gain + max_gain_delta)

        if abs(self.current_gain - end_gain) < 1e-6:
            gain_ramp = np.full(chunk_len, end_gain, dtype=np.float32)
        else:
            gain_ramp = np.linspace(self.current_gain, end_gain, chunk_len, dtype=np.float32)
        self.current_gain = end_gain

        bg_float = background_chunk.astype(np.float32)
        ducked_bg = bg_float * gain_ramp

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
