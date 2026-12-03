"""Streaming high-pass filtering and adaptive noise gate for PCM16 audio."""

from __future__ import annotations

import numpy as np
from scipy import signal


class NoiseSuppressor:
    """Suppresses low-frequency rumble and stationary background noise on PCM16 chunks."""

    def __init__(
        self,
        sample_rate: int = 16000,
        enabled: bool = True,
        highpass_hz: float = 85.0,
        noise_floor_db: float = -45.0,
    ) -> None:
        """Initialize the streaming IIR high-pass filter and adaptive noise gate."""
        self.sample_rate: int = sample_rate
        self.enabled: bool = enabled
        self.highpass_hz: float = highpass_hz
        self.noise_floor_db: float = noise_floor_db

        self._sos: np.ndarray = signal.butter(
            N=4,
            Wn=self.highpass_hz,
            btype="highpass",
            fs=self.sample_rate,
            output="sos",
        )
        self._sos_zi: np.ndarray = np.zeros((self._sos.shape[0], 2), dtype=np.float64)
        self._adaptive_floor_db: float = self.noise_floor_db
        self._gain: float = 1.0

    def reset(self) -> None:
        """Reset filter state and adaptive noise gate parameters."""
        self._sos_zi = np.zeros((self._sos.shape[0], 2), dtype=np.float64)
        self._adaptive_floor_db = self.noise_floor_db
        self._gain = 1.0

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Filter and gate a PCM16 audio chunk, returning int16 of the same shape."""
        pcm = np.asarray(samples, dtype=np.int16)
        if pcm.size == 0 or not self.enabled:
            return pcm.copy()

        original_shape = pcm.shape
        float_samples = pcm.astype(np.float64).ravel() / 32768.0

        filtered, self._sos_zi = signal.sosfilt(self._sos, float_samples, zi=self._sos_zi)

        rms = float(np.sqrt(np.mean(filtered * filtered)))
        rms_db = 20.0 * float(np.log10(max(rms, 1e-10)))

        # Adapt the noise floor slowly only during quiet/non-speech frames.
        if rms_db <= self._adaptive_floor_db + 6.0:
            updated_floor = 0.92 * self._adaptive_floor_db + 0.08 * rms_db
            self._adaptive_floor_db = float(
                np.clip(updated_floor, -75.0, self.noise_floor_db + 12.0)
            )

        gate_threshold_db = max(self.noise_floor_db, self._adaptive_floor_db + 3.0)
        close_db = gate_threshold_db - 6.0
        open_db = gate_threshold_db + 3.0
        min_gain = 0.03

        if rms_db >= open_db:
            target_gain = 1.0
        elif rms_db <= close_db:
            target_gain = min_gain
        else:
            ratio = (rms_db - close_db) / (open_db - close_db)
            target_gain = min_gain + (1.0 - min_gain) * ratio

        # Smooth gain transitions across frames to avoid clicks.
        prev_gain = self._gain
        alpha = 0.65 if target_gain > prev_gain else 0.35
        next_gain = prev_gain + alpha * (target_gain - prev_gain)
        self._gain = float(next_gain)

        gain_curve = np.linspace(prev_gain, next_gain, filtered.size, dtype=np.float64)
        gated = filtered * gain_curve

        out = np.clip(np.round(gated * 32768.0), -32768, 32767).astype(np.int16)
        return out.reshape(original_shape)
