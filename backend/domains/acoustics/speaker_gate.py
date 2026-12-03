"""Spectral voice feature extraction and primary speaker gating."""

from __future__ import annotations

from pathlib import Path
from typing import Optional
import wave

import numpy as np
from scipy import signal


class VoiceFeatureExtractor:
    """Extracts L2-normalized log-spectral band embeddings from PCM16 speech."""

    def __init__(self, sample_rate: int = 16000, n_bands: int = 32) -> None:
        """Configure spectral band layout over the human speech range (100-7500 Hz)."""
        self.sample_rate: int = sample_rate
        self.n_bands: int = n_bands
        self._min_hz: float = 100.0
        self._max_hz: float = min(7500.0, float(sample_rate) * 0.48)
        self._band_edges: np.ndarray = np.geomspace(
            self._min_hz, self._max_hz, self.n_bands + 1
        )
        self._min_samples: int = max(64, int(0.02 * self.sample_rate))
        self._silence_rms: float = 1e-3

    def extract_from_samples(self, samples: np.ndarray) -> Optional[np.ndarray]:
        """Return an L2-normalized float32 embedding, or None if silent or too short."""
        pcm = np.asarray(samples, dtype=np.int16).ravel()
        if pcm.size < self._min_samples:
            return None

        float_audio = pcm.astype(np.float64) / 32768.0
        rms = float(np.sqrt(np.mean(float_audio * float_audio)))
        if rms < self._silence_rms:
            return None

        normalized = float_audio / (rms + 1e-12)
        window = np.hanning(normalized.size)
        spectrum = np.fft.rfft(normalized * window)
        power = np.abs(spectrum) ** 2
        freqs = np.fft.rfftfreq(normalized.size, d=1.0 / float(self.sample_rate))

        band_energies = np.zeros(self.n_bands, dtype=np.float64)
        for idx in range(self.n_bands):
            low_hz = self._band_edges[idx]
            high_hz = self._band_edges[idx + 1]
            mask = (freqs >= low_hz) & (freqs < high_hz)
            if np.any(mask):
                band_energies[idx] = float(np.mean(power[mask]))
            else:
                center_hz = 0.5 * (low_hz + high_hz)
                nearest_bin = int(np.argmin(np.abs(freqs - center_hz)))
                band_energies[idx] = float(power[nearest_bin])

        log_features = np.log1p(band_energies).astype(np.float32)
        norm = float(np.linalg.norm(log_features))
        if norm <= 1e-12:
            return None
        return (log_features / norm).astype(np.float32)

    def extract_from_wav(self, wav_path: Path) -> Optional[np.ndarray]:
        """Read a mono or stereo 16-bit WAV file and return the mean voiced embedding."""
        path = Path(wav_path)
        if not path.is_file():
            return None

        with wave.open(str(path), "rb") as wf:
            n_channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            wav_sr = wf.getframerate()
            n_frames = wf.getnframes()
            if sample_width != 2 or n_frames == 0:
                return None
            raw = wf.readframes(n_frames)

        pcm = np.frombuffer(raw, dtype=np.int16)
        if n_channels > 1:
            pcm = pcm.reshape(-1, n_channels).mean(axis=1).astype(np.int16)

        if wav_sr != self.sample_rate:
            gcd = int(np.gcd(wav_sr, self.sample_rate))
            up = self.sample_rate // gcd
            down = wav_sr // gcd
            resampled = signal.resample_poly(pcm.astype(np.float64), up, down)
            pcm = np.clip(np.round(resampled), -32768, 32767).astype(np.int16)

        win_size = int(0.32 * self.sample_rate)
        hop_size = int(0.16 * self.sample_rate)
        embeddings: list[np.ndarray] = []

        if pcm.size >= win_size:
            for start in range(0, pcm.size - win_size + 1, hop_size):
                emb = self.extract_from_samples(pcm[start : start + win_size])
                if emb is not None:
                    embeddings.append(emb)

        if not embeddings:
            return self.extract_from_samples(pcm)

        mean_emb = np.mean(np.stack(embeddings, axis=0), axis=0).astype(np.float32)
        norm = float(np.linalg.norm(mean_emb))
        if norm <= 1e-12:
            return None
        return (mean_emb / norm).astype(np.float32)


class PrimarySpeakerGate:
    """Attenuates non-matching speakers when speaker lock is enabled."""

    def __init__(
        self,
        sample_rate: int = 16000,
        enabled: bool = False,
        similarity_threshold: float = 0.72,
        hangover_ms: float = 600.0,
        reference_wav_path: Optional[Path] = None,
    ) -> None:
        """Initialize speaker gate with optional reference WAV enrollment."""
        self.sample_rate: int = sample_rate
        self.enabled: bool = enabled
        self.similarity_threshold: float = similarity_threshold
        self.hangover_ms: float = hangover_ms

        self._extractor: VoiceFeatureExtractor = VoiceFeatureExtractor(sample_rate=sample_rate)
        self._reference_embedding: Optional[np.ndarray] = None

        self._window_samples: int = int(0.32 * self.sample_rate)
        self._min_eval_samples: int = max(320, int(0.08 * self.sample_rate))
        self._speech_rms_threshold: float = 0.004
        self._buffer: np.ndarray = np.empty(0, dtype=np.int16)
        self._hangover_samples: int = 0

        self.last_similarity: Optional[float] = None
        self.rejected_frames: int = 0
        self.accepted_frames: int = 0

        if reference_wav_path is not None:
            ref_path = Path(reference_wav_path)
            if ref_path.is_file():
                emb = self._extractor.extract_from_wav(ref_path)
                if emb is not None:
                    self.set_reference_embedding(emb)

    @property
    def has_profile(self) -> bool:
        """Return True if a reference speaker embedding is enrolled."""
        return self._reference_embedding is not None

    def set_reference_embedding(self, emb: np.ndarray) -> None:
        """Enroll a normalized 1D reference speaker embedding."""
        vec = np.asarray(emb, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-12:
            raise ValueError("Reference embedding must have non-zero norm.")
        self._reference_embedding = (vec / norm).astype(np.float32)

    def reset(self) -> None:
        """Reset sliding buffer, hangover timer, and telemetry counters."""
        self._buffer = np.empty(0, dtype=np.int16)
        self._hangover_samples = 0
        self.last_similarity = None
        self.rejected_frames = 0
        self.accepted_frames = 0

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Gate an audio chunk against the enrolled primary speaker profile."""
        pcm = np.asarray(samples, dtype=np.int16)
        if pcm.size == 0 or not self.enabled or self._reference_embedding is None:
            return pcm.copy()

        original_shape = pcm.shape
        flat = pcm.ravel()

        self._buffer = np.concatenate((self._buffer, flat))
        if self._buffer.size > self._window_samples:
            self._buffer = self._buffer[-self._window_samples :]

        chunk_float = flat.astype(np.float64) / 32768.0
        chunk_rms = float(np.sqrt(np.mean(chunk_float * chunk_float)))

        if chunk_rms >= self._speech_rms_threshold and self._buffer.size >= self._min_eval_samples:
            emb = self._extractor.extract_from_samples(self._buffer)
            if emb is not None:
                sim = float(np.dot(emb, self._reference_embedding))
                self.last_similarity = sim
                if sim >= self.similarity_threshold:
                    self._hangover_samples = int(
                        (self.hangover_ms / 1000.0) * float(self.sample_rate)
                    )
                    self.accepted_frames += 1
                    return pcm.copy()

                self._hangover_samples = 0
                self.rejected_frames += 1
                return np.zeros(original_shape, dtype=np.int16)

        if self._hangover_samples > 0:
            self._hangover_samples = max(0, self._hangover_samples - flat.size)
            self.accepted_frames += 1
            return pcm.copy()

        return pcm.copy()
