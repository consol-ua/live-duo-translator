"""Lightweight streaming prosody analyzer for PCM16 mono audio chunks."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum

import numpy as np


class ParalinguisticTag(str, Enum):
    """Detected paralinguistic prosody state for active speech."""

    NEUTRAL = "neutral"
    URGENT = "urgent"
    HESITANT = "hesitant"
    EMPHATIC = "emphatic"
    CALM = "calm"


@dataclass(frozen=True)
class _FrameStats:
    rms: float
    crest_factor: float
    is_voiced: bool


class ProsodyAnalyzer:
    """Streaming prosody classifier over rolling PCM16 mono audio frames."""

    _PCM16_SCALE: float = 32768.0
    _SILENCE_RMS_THRESHOLD: float = 0.015

    def __init__(self, sample_rate: int = 16000, window_frames: int = 15) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if window_frames <= 0:
            raise ValueError("window_frames must be positive")

        self.sample_rate: int = sample_rate
        self.window_frames: int = window_frames
        self._frames: deque[_FrameStats] = deque(maxlen=window_frames)
        self._current_tag: ParalinguisticTag = ParalinguisticTag.NEUTRAL

    @property
    def current_tag(self) -> ParalinguisticTag:
        """Return the most recently classified paralinguistic tag."""
        return self._current_tag

    def reset(self) -> None:
        """Clear rolling frame history and reset the current tag to neutral."""
        self._frames.clear()
        self._current_tag = ParalinguisticTag.NEUTRAL

    def process(self, samples: np.ndarray) -> ParalinguisticTag:
        """Analyze a PCM16 mono chunk and update the current prosody tag."""
        arr = np.asarray(samples, dtype=np.float32).ravel()
        if arr.size == 0:
            if not self._frames:
                self._current_tag = ParalinguisticTag.NEUTRAL
            return self._current_tag

        if np.issubdtype(samples.dtype, np.integer) or float(np.max(np.abs(arr))) > 1.5:
            arr = arr / self._PCM16_SCALE

        rms = float(np.sqrt(np.mean(arr * arr)))
        peak = float(np.max(np.abs(arr)))
        crest_factor = peak / rms if rms > 1e-6 else 0.0
        is_voiced = rms >= self._SILENCE_RMS_THRESHOLD

        self._frames.append(
            _FrameStats(rms=rms, crest_factor=crest_factor, is_voiced=is_voiced)
        )
        self._current_tag = self._classify_window(current_is_voiced=is_voiced)
        return self._current_tag

    def _classify_window(self, current_is_voiced: bool) -> ParalinguisticTag:
        voiced_frames = [frame for frame in self._frames if frame.is_voiced]
        total_frames = len(self._frames)
        if total_frames == 0 or not voiced_frames:
            return ParalinguisticTag.NEUTRAL

        voiced_ratio = len(voiced_frames) / total_frames
        if not current_is_voiced and voiced_ratio < 0.2:
            return ParalinguisticTag.NEUTRAL

        transitions = sum(
            1
            for prev, curr in zip(self._frames, list(self._frames)[1:])
            if prev.is_voiced != curr.is_voiced
        )
        transition_rate = transitions / max(total_frames - 1, 1)

        if transition_rate >= 0.25 and voiced_ratio < 0.85:
            return ParalinguisticTag.HESITANT

        voiced_rms = np.array([frame.rms for frame in voiced_frames], dtype=np.float32)
        mean_rms = float(np.mean(voiced_rms))
        rms_std = float(np.std(voiced_rms))
        rms_cv = rms_std / max(mean_rms, 1e-6)
        mean_crest = float(np.mean([frame.crest_factor for frame in voiced_frames]))

        if mean_rms >= 0.25 or (mean_rms >= 0.15 and rms_cv >= 0.15):
            return ParalinguisticTag.URGENT

        if mean_crest >= 2.5 or rms_cv >= 0.20:
            return ParalinguisticTag.EMPHATIC

        if rms_cv < 0.15 and mean_crest < 2.2 and transition_rate < 0.25:
            return ParalinguisticTag.CALM

        return ParalinguisticTag.NEUTRAL
