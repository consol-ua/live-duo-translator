"""Combined acoustic frontend pipeline for noise suppression and speaker lock."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import numpy as np

from domains.acoustics.noise_suppressor import NoiseSuppressor
from domains.acoustics.speaker_gate import PrimarySpeakerGate


class AcousticFrontendFilter:
    """Combines NoiseSuppressor and PrimarySpeakerGate for streaming PCM16 audio."""

    def __init__(
        self,
        sample_rate: int = 16000,
        noise_suppression: bool = True,
        speaker_lock: bool = False,
        reference_wav_path: Optional[Path] = None,
        highpass_hz: float = 85.0,
        noise_floor_db: float = -45.0,
        similarity_threshold: float = 0.72,
        hangover_ms: float = 600.0,
    ) -> None:
        """Initialize the two-stage acoustic frontend filter."""
        self.noise_suppressor = NoiseSuppressor(
            sample_rate=sample_rate,
            enabled=noise_suppression,
            highpass_hz=highpass_hz,
            noise_floor_db=noise_floor_db,
        )
        self.speaker_gate = PrimarySpeakerGate(
            sample_rate=sample_rate,
            enabled=speaker_lock,
            similarity_threshold=similarity_threshold,
            hangover_ms=hangover_ms,
            reference_wav_path=reference_wav_path,
        )

    def configure(self, noise_suppression: bool, speaker_lock: bool) -> None:
        """Toggle noise suppression and speaker lock stages."""
        self.noise_suppressor.enabled = noise_suppression
        self.speaker_gate.enabled = speaker_lock

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Process a PCM16 audio chunk through noise suppression then speaker gate."""
        cleaned = self.noise_suppressor.process(samples)
        return self.speaker_gate.process(cleaned)

    def reset(self) -> None:
        """Reset internal state of both acoustic stages."""
        self.noise_suppressor.reset()
        self.speaker_gate.reset()

    def snapshot(self) -> dict[str, Any]:
        """Return current configuration and telemetry for the acoustic pipeline."""
        return {
            "noise_suppression_enabled": self.noise_suppressor.enabled,
            "speaker_lock_enabled": self.speaker_gate.enabled,
            "has_enrolled_profile": self.speaker_gate.has_profile,
            "rejected_frames": self.speaker_gate.rejected_frames,
            "last_similarity": self.speaker_gate.last_similarity,
        }
