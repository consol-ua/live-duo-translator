"""Deterministic synthetic noise generation and SNR-calibrated PCM16 mixing."""

from __future__ import annotations

from enum import Enum
from typing import Optional

import numpy as np


class NoiseScenario(str, Enum):
    """Supported synthetic background noise scenarios."""

    NONE = "none"
    TV_DIALOGUE = "tv_dialogue"
    CAR_CABIN = "car_cabin"
    OFFICE_CHATTER = "office_chatter"
    HOSPITAL_PA = "hospital_pa"


class NoiseMixer:
    """Deterministic PCM16 mono noise generator and SNR-calibrated mixer."""

    MIN_SNR_DB: float = -5.0
    MAX_SNR_DB: float = 20.0
    FALLBACK_SIGNAL_RMS: float = 1500.0
    _PCM16_FULL_SCALE: float = 32767.0
    _SILENCE_DB: float = -120.0
    _DEFAULT_SEED: int = 42

    def __init__(
        self,
        sample_rate: int = 16000,
        scenario: NoiseScenario = NoiseScenario.NONE,
        snr_db: float = 10.0,
        seed: int = _DEFAULT_SEED,
    ) -> None:
        """Initialize the noise mixer with sample rate, scenario, and clamped SNR."""
        if sample_rate <= 0:
            raise ValueError(f"sample_rate must be positive, got {sample_rate}")

        self.sample_rate: int = int(sample_rate)
        self.scenario: NoiseScenario = NoiseScenario(scenario)
        self.snr_db: float = self._clamp_snr(snr_db)
        self._seed: int = int(seed)
        self._rng: np.random.Generator = np.random.default_rng(self._seed)
        self._sample_offset: int = 0

        self.last_signal_rms_db: Optional[float] = None
        self.last_noise_rms_db: Optional[float] = None

    @classmethod
    def _clamp_snr(cls, snr_db: float) -> float:
        """Clamp SNR in dB to [MIN_SNR_DB, MAX_SNR_DB]."""
        return float(max(cls.MIN_SNR_DB, min(cls.MAX_SNR_DB, float(snr_db))))

    @classmethod
    def _rms_to_db(cls, rms: float) -> float:
        """Convert linear PCM16 RMS amplitude to dBFS."""
        if rms <= 1e-9:
            return cls._SILENCE_DB
        return float(20.0 * np.log10(rms / cls._PCM16_FULL_SCALE))

    def configure(
        self,
        scenario: Optional[NoiseScenario] = None,
        snr_db: Optional[float] = None,
    ) -> None:
        """Update scenario and/or SNR configuration at runtime."""
        if scenario is not None:
            self.scenario = NoiseScenario(scenario)
        if snr_db is not None:
            self.snr_db = self._clamp_snr(snr_db)

    def reset(self) -> None:
        """Reset phase offset, PRNG state, and last measured RMS telemetry."""
        self._rng = np.random.default_rng(self._seed)
        self._sample_offset = 0
        self.last_signal_rms_db = None
        self.last_noise_rms_db = None

    def mix(self, signal_samples: np.ndarray) -> np.ndarray:
        """Mix deterministic synthetic noise into PCM16 mono signal samples."""
        if signal_samples.size == 0:
            self.last_signal_rms_db = None
            self.last_noise_rms_db = None
            return signal_samples.astype(np.int16, copy=False)

        signal_float = signal_samples.astype(np.float64, copy=False)
        signal_rms = float(np.sqrt(np.mean(signal_float**2)))
        self.last_signal_rms_db = self._rms_to_db(signal_rms)

        if self.scenario == NoiseScenario.NONE:
            self.last_noise_rms_db = None
            return signal_samples

        num_samples = signal_samples.shape[0]
        raw_noise = self._generate_raw_noise(num_samples)
        raw_rms = float(np.sqrt(np.mean(raw_noise**2)))

        ref_rms = signal_rms if signal_rms > 1e-6 else self.FALLBACK_SIGNAL_RMS
        target_noise_rms = ref_rms / (10.0 ** (self.snr_db / 20.0))

        if raw_rms > 1e-12:
            scaled_noise = raw_noise * (target_noise_rms / raw_rms)
        else:
            scaled_noise = raw_noise

        actual_noise_rms = float(np.sqrt(np.mean(scaled_noise**2)))
        self.last_noise_rms_db = self._rms_to_db(actual_noise_rms)

        self._sample_offset += num_samples
        mixed = np.clip(np.rint(signal_float + scaled_noise), -32768.0, 32767.0)
        return mixed.astype(np.int16)

    def _time_axis(self, num_samples: int) -> np.ndarray:
        """Return continuous time axis in seconds across sequential frames."""
        indices = np.arange(num_samples, dtype=np.float64) + self._sample_offset
        return indices / float(self.sample_rate)

    def _generate_raw_noise(self, num_samples: int) -> np.ndarray:
        """Dispatch raw unscaled noise generation for the active scenario."""
        t = self._time_axis(num_samples)
        if self.scenario == NoiseScenario.TV_DIALOGUE:
            return self._gen_tv_dialogue(t)
        if self.scenario == NoiseScenario.CAR_CABIN:
            return self._gen_car_cabin(t)
        if self.scenario == NoiseScenario.OFFICE_CHATTER:
            return self._gen_office_chatter(t)
        if self.scenario == NoiseScenario.HOSPITAL_PA:
            return self._gen_hospital_pa(t)
        return np.zeros(num_samples, dtype=np.float64)

    def _gen_tv_dialogue(self, t: np.ndarray) -> np.ndarray:
        """Multi-formant speech-like TV dialogue with 120 Hz + 210 Hz fundamentals."""
        # Voice 1 (120 Hz fundamental + formants) with 3.5 Hz syllabic modulation
        env1 = 0.5 * (1.0 + np.sin(2.0 * np.pi * 3.5 * t + 0.3))
        env1 *= 0.65 + 0.35 * np.sin(2.0 * np.pi * 0.7 * t)
        voice1 = (
            0.45 * np.sin(2.0 * np.pi * 120.0 * t)
            + 0.30 * np.sin(2.0 * np.pi * 240.0 * t + 0.4)
            + 0.25 * np.sin(2.0 * np.pi * 480.0 * t + 0.9)
            + 0.15 * np.sin(2.0 * np.pi * 1250.0 * t + 1.2)
            + 0.08 * np.sin(2.0 * np.pi * 2400.0 * t + 0.2)
        ) * env1

        # Voice 2 (210 Hz fundamental + formants) with 4.4 Hz syllabic modulation
        env2 = 0.5 * (1.0 + np.sin(2.0 * np.pi * 4.4 * t + 1.7))
        env2 *= 0.65 + 0.35 * np.cos(2.0 * np.pi * 0.9 * t)
        voice2 = (
            0.40 * np.sin(2.0 * np.pi * 210.0 * t + 0.5)
            + 0.28 * np.sin(2.0 * np.pi * 420.0 * t + 1.1)
            + 0.20 * np.sin(2.0 * np.pi * 840.0 * t + 0.3)
            + 0.14 * np.sin(2.0 * np.pi * 1550.0 * t + 1.8)
            + 0.07 * np.sin(2.0 * np.pi * 2700.0 * t + 0.7)
        ) * env2

        fricatives = 0.08 * self._rng.standard_normal(t.shape[0])
        return voice1 + 0.85 * voice2 + fricatives

    def _gen_car_cabin(self, t: np.ndarray) -> np.ndarray:
        """Low-frequency road rumble (60-180 Hz) combined with broadband wind hiss."""
        rumble_mod = 0.8 + 0.2 * np.sin(2.0 * np.pi * 1.1 * t)
        rumble = (
            0.55 * np.sin(2.0 * np.pi * 68.0 * t)
            + 0.40 * np.sin(2.0 * np.pi * 96.0 * t + 0.6)
            + 0.30 * np.sin(2.0 * np.pi * 134.0 * t + 1.3)
            + 0.20 * np.sin(2.0 * np.pi * 172.0 * t + 2.1)
        ) * rumble_mod

        white = self._rng.standard_normal(t.shape[0])
        # Simple 1st-order difference emphasizes high-frequency wind hiss
        wind_hiss = 0.22 * white + 0.12 * np.diff(white, prepend=white[0])
        return rumble + wind_hiss

    def _gen_office_chatter(self, t: np.ndarray) -> np.ndarray:
        """Babble-like modulated mid-band noise with occasional keyboard clicks."""
        babble = (
            0.30 * np.sin(2.0 * np.pi * 320.0 * t) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 3.2 * t))
            + 0.28 * np.sin(2.0 * np.pi * 510.0 * t + 0.7) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 4.1 * t + 1.1))
            + 0.24 * np.sin(2.0 * np.pi * 780.0 * t + 1.4) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 4.8 * t + 2.3))
            + 0.18 * np.sin(2.0 * np.pi * 1180.0 * t + 0.3) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 3.7 * t + 0.8))
        )
        room_noise = 0.20 * self._rng.standard_normal(t.shape[0])

        # Periodic keyboard-like transient clicks every ~0.18s
        click_period = 0.18
        phase_in_period = np.mod(t, click_period)
        click_env = np.exp(-phase_in_period / 0.004)
        clicks = 0.45 * click_env * np.sin(2.0 * np.pi * 2200.0 * phase_in_period)

        return babble + room_noise + clicks

    def _gen_hospital_pa(self, t: np.ndarray) -> np.ndarray:
        """Background room noise with periodic two-tone chime and PA bursts."""
        room_hum = (
            0.18 * np.sin(2.0 * np.pi * 60.0 * t)
            + 0.10 * np.sin(2.0 * np.pi * 120.0 * t + 0.5)
            + 0.16 * self._rng.standard_normal(t.shape[0])
        )

        # Periodic chime / PA tone burst repeating every 1.5 seconds
        cycle = np.mod(t, 1.5)
        chime1_mask = (cycle >= 0.05) & (cycle < 0.30)
        chime2_mask = (cycle >= 0.30) & (cycle < 0.65)
        pa_voice_mask = (cycle >= 0.70) & (cycle < 1.25)

        chime = np.zeros_like(t)
        chime[chime1_mask] = (
            0.70
            * np.exp(-(cycle[chime1_mask] - 0.05) / 0.09)
            * np.sin(2.0 * np.pi * 880.0 * cycle[chime1_mask])
        )
        chime[chime2_mask] = (
            0.70
            * np.exp(-(cycle[chime2_mask] - 0.30) / 0.12)
            * np.sin(2.0 * np.pi * 1174.66 * cycle[chime2_mask])
        )

        pa_burst = np.zeros_like(t)
        pa_t = cycle[pa_voice_mask]
        pa_burst[pa_voice_mask] = (
            0.40
            * (0.5 + 0.5 * np.sin(2.0 * np.pi * 4.0 * pa_t))
            * (
                0.6 * np.sin(2.0 * np.pi * 340.0 * pa_t)
                + 0.4 * np.sin(2.0 * np.pi * 680.0 * pa_t)
            )
        )

        return room_hum + chime + pa_burst
