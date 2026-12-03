"""Online cosine-similarity speaker tracker built on spectral voice embeddings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from domains.acoustics.speaker_gate import VoiceFeatureExtractor


@dataclass
class _SpeakerProfile:
    """Internal state for a tracked speaker centroid."""

    speaker_id: str
    label: str
    centroid: np.ndarray


class OnlineSpeakerTracker:
    """Tracks active speakers online using ~320 ms PCM16 spectral embeddings."""

    def __init__(
        self,
        sample_rate: int = 16000,
        similarity_threshold: float = 0.78,
        max_speakers: int = 6,
    ) -> None:
        """Initialize the tracker with spectral extractor and clustering thresholds."""
        self.sample_rate: int = sample_rate
        self.similarity_threshold: float = similarity_threshold
        self.max_speakers: int = max(1, max_speakers)

        self._extractor: VoiceFeatureExtractor = VoiceFeatureExtractor(
            sample_rate=sample_rate
        )
        self._window_samples: int = max(320, int(0.32 * self.sample_rate))
        self._buffer: np.ndarray = np.empty(0, dtype=np.int16)

        self._speakers: dict[str, _SpeakerProfile] = {}
        self._active_speaker_id: Optional[str] = None
        self._active_speaker_label: Optional[str] = None

    def process(self, samples: np.ndarray) -> tuple[Optional[str], Optional[str]]:
        """Accumulate PCM16 mono samples and return (speaker_id, speaker_label)."""
        pcm = np.asarray(samples, dtype=np.int16).ravel()
        if pcm.size > 0:
            self._buffer = (
                pcm if self._buffer.size == 0 else np.concatenate((self._buffer, pcm))
            )

        while self._buffer.size >= self._window_samples:
            window = self._buffer[: self._window_samples]
            self._buffer = self._buffer[self._window_samples :]
            embedding = self._extractor.extract_from_samples(window)
            if embedding is not None:
                self._assign_speaker(embedding)

        return self._active_speaker_id, self._active_speaker_label

    def _assign_speaker(self, embedding: np.ndarray) -> None:
        """Match embedding against known centroids or enroll a new speaker."""
        best_id: Optional[str] = None
        best_sim: float = -1.0

        for speaker_id, profile in self._speakers.items():
            sim = float(np.dot(profile.centroid, embedding))
            if sim > best_sim:
                best_sim = sim
                best_id = speaker_id

        if best_id is not None and best_sim >= self.similarity_threshold:
            profile = self._speakers[best_id]
            updated = (0.85 * profile.centroid + 0.15 * embedding).astype(np.float32)
            norm = float(np.linalg.norm(updated))
            if norm > 1e-12:
                profile.centroid = (updated / norm).astype(np.float32)
            self._active_speaker_id = profile.speaker_id
            self._active_speaker_label = profile.label
            return

        if len(self._speakers) < self.max_speakers:
            idx = len(self._speakers) + 1
            speaker_id = f"speaker_{idx}"
            label = f"Спікер {idx}"
            self._speakers[speaker_id] = _SpeakerProfile(
                speaker_id=speaker_id,
                label=label,
                centroid=embedding.astype(np.float32),
            )
            self._active_speaker_id = speaker_id
            self._active_speaker_label = label

    def reset(self) -> None:
        """Clear all tracked speakers, buffers, and active speaker state."""
        self._buffer = np.empty(0, dtype=np.int16)
        self._speakers.clear()
        self._active_speaker_id = None
        self._active_speaker_label = None

    def snapshot(self) -> dict[str, Optional[str] | int]:
        """Return current active speaker metadata and total detected speaker count."""
        return {
            "active_speaker_id": self._active_speaker_id,
            "active_speaker_label": self._active_speaker_label,
            "speakers_detected": len(self._speakers),
        }
