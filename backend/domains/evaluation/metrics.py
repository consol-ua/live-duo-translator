"""Telemetry tracking for the evaluation noise simulation domain."""

from __future__ import annotations

from typing import Any, Dict, Optional

from .noise_mixer import NoiseMixer, NoiseScenario


class EvaluationTracker:
    """Tracks evaluation noise injection state and per-frame RMS telemetry."""

    def __init__(
        self,
        scenario: NoiseScenario = NoiseScenario.NONE,
        snr_db: float = 10.0,
    ) -> None:
        """Initialize tracker with scenario and clamped SNR."""
        self.scenario: NoiseScenario = NoiseScenario(scenario)
        self.snr_db: float = NoiseMixer._clamp_snr(snr_db)
        self.frames_processed: int = 0
        self.signal_rms_db: Optional[float] = None
        self.noise_rms_db: Optional[float] = None

    def configure(
        self,
        scenario: Optional[NoiseScenario] = None,
        snr_db: Optional[float] = None,
    ) -> None:
        """Update tracked scenario and/or SNR configuration."""
        if scenario is not None:
            self.scenario = NoiseScenario(scenario)
        if snr_db is not None:
            self.snr_db = NoiseMixer._clamp_snr(snr_db)

    def record_frame(
        self,
        signal_rms_db: Optional[float],
        noise_rms_db: Optional[float],
    ) -> None:
        """Record telemetry from a processed audio frame."""
        self.frames_processed += 1
        self.signal_rms_db = signal_rms_db
        self.noise_rms_db = noise_rms_db

    def reset(self) -> None:
        """Reset frame counters and RMS measurements."""
        self.frames_processed = 0
        self.signal_rms_db = None
        self.noise_rms_db = None

    def snapshot(self) -> Dict[str, Any]:
        """Return a JSON-serializable snapshot of evaluation telemetry."""
        return {
            "noise_scenario": self.scenario.value,
            "snr_db": self.snr_db,
            "injected_noise_rms_db": self.noise_rms_db,
            "signal_rms_db": self.signal_rms_db,
            "frames_processed": self.frames_processed,
        }
