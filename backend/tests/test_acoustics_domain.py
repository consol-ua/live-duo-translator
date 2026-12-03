"""Unit tests for the backend acoustics domain."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np

from domains.acoustics import (
    AcousticFrontendFilter,
    NoiseSuppressor,
    PrimarySpeakerGate,
    VoiceFeatureExtractor,
)


def _sine_pcm16(
    freq_hz: float,
    duration_s: float,
    sample_rate: int = 16000,
    amplitude: float = 0.4,
) -> np.ndarray:
    t = np.arange(int(duration_s * sample_rate), dtype=np.float64) / float(sample_rate)
    signal = amplitude * np.sin(2.0 * np.pi * freq_hz * t)
    return np.clip(np.round(signal * 32767.0), -32768, 32767).astype(np.int16)


def _multi_tone_pcm16(
    freqs_hz: list[float],
    duration_s: float,
    sample_rate: int = 16000,
    amplitude: float = 0.35,
) -> np.ndarray:
    t = np.arange(int(duration_s * sample_rate), dtype=np.float64) / float(sample_rate)
    signal = np.zeros_like(t)
    for freq in freqs_hz:
        signal += np.sin(2.0 * np.pi * freq * t)
    signal = (amplitude / max(1, len(freqs_hz))) * signal
    return np.clip(np.round(signal * 32767.0), -32768, 32767).astype(np.int16)


def _rms(samples: np.ndarray) -> float:
    x = samples.astype(np.float64) / 32768.0
    return float(np.sqrt(np.mean(x * x)))


class TestNoiseSuppressor(unittest.TestCase):
    """Tests for streaming high-pass filtering and adaptive noise gating."""

    def test_removes_low_frequency_rumble_and_preserves_speech_tone(self) -> None:
        suppressor = NoiseSuppressor(sample_rate=16000, enabled=True, highpass_hz=85.0)
        rumble = _sine_pcm16(40.0, duration_s=0.4, amplitude=0.4)
        speech = _sine_pcm16(400.0, duration_s=0.4, amplitude=0.4)

        chunk_size = 320  # 20 ms at 16 kHz
        rumble_out = np.concatenate(
            [suppressor.process(rumble[i : i + chunk_size]) for i in range(0, len(rumble), chunk_size)]
        )
        suppressor.reset()
        speech_out = np.concatenate(
            [suppressor.process(speech[i : i + chunk_size]) for i in range(0, len(speech), chunk_size)]
        )

        # Ignore the initial filter settle window (first 60 ms) when measuring steady-state attenuation.
        self.assertLess(_rms(rumble_out[960:]), _rms(rumble[960:]) * 0.25)
        self.assertGreater(_rms(speech_out[960:]), _rms(speech[960:]) * 0.85)
        self.assertEqual(rumble_out.dtype, np.int16)
        self.assertEqual(speech_out.shape, speech.shape)

    def test_maintains_filter_state_across_chunks_without_discontinuity(self) -> None:
        speech = _sine_pcm16(400.0, duration_s=0.2, amplitude=0.4)
        chunk_size = 320

        sup_chunked = NoiseSuppressor(sample_rate=16000, enabled=True)
        chunked = np.concatenate(
            [sup_chunked.process(speech[i : i + chunk_size]) for i in range(0, len(speech), chunk_size)]
        )

        sup_whole = NoiseSuppressor(sample_rate=16000, enabled=True)
        whole = sup_whole.process(speech)

        # Check chunk boundary continuity: max step at 20 ms boundaries should stay smooth.
        boundary_diffs = [
            abs(int(chunked[i]) - int(chunked[i - 1]))
            for i in range(chunk_size, len(chunked), chunk_size)
        ]
        max_expected_step = int(np.max(np.abs(np.diff(whole.astype(np.int32))))) + 200
        self.assertTrue(all(diff <= max_expected_step for diff in boundary_diffs))

    def test_attenuates_quiet_noise_below_floor(self) -> None:
        suppressor = NoiseSuppressor(sample_rate=16000, enabled=True, noise_floor_db=-45.0)
        quiet_noise = _sine_pcm16(500.0, duration_s=0.2, amplitude=0.001)  # ~ -60 dBFS
        chunk_size = 320
        out = np.concatenate(
            [suppressor.process(quiet_noise[i : i + chunk_size]) for i in range(0, len(quiet_noise), chunk_size)]
        )
        self.assertLess(_rms(out[640:]), _rms(quiet_noise[640:]) * 0.5)

    def test_bypass_when_disabled(self) -> None:
        suppressor = NoiseSuppressor(sample_rate=16000, enabled=False)
        rumble = _sine_pcm16(40.0, duration_s=0.04, amplitude=0.4)
        out = suppressor.process(rumble)
        np.testing.assert_array_equal(out, rumble)


class TestVoiceFeatureExtractor(unittest.TestCase):
    """Tests for spectral voice feature extraction."""

    def test_returns_none_for_silent_or_short_audio(self) -> None:
        extractor = VoiceFeatureExtractor(sample_rate=16000, n_bands=32)
        self.assertIsNone(extractor.extract_from_samples(np.zeros(1600, dtype=np.int16)))
        self.assertIsNone(extractor.extract_from_samples(_sine_pcm16(400.0, 0.005)))

    def test_matching_profile_has_higher_similarity_than_mismatched(self) -> None:
        extractor = VoiceFeatureExtractor(sample_rate=16000, n_bands=32)
        speaker_a_ref = _multi_tone_pcm16([220.0, 440.0, 660.0], duration_s=0.32)
        speaker_a_test = _multi_tone_pcm16([225.0, 445.0, 665.0], duration_s=0.32)
        speaker_b_test = _multi_tone_pcm16([1800.0, 2600.0, 3400.0], duration_s=0.32)

        emb_ref = extractor.extract_from_samples(speaker_a_ref)
        emb_same = extractor.extract_from_samples(speaker_a_test)
        emb_diff = extractor.extract_from_samples(speaker_b_test)

        self.assertIsNotNone(emb_ref)
        self.assertIsNotNone(emb_same)
        self.assertIsNotNone(emb_diff)
        assert emb_ref is not None and emb_same is not None and emb_diff is not None

        self.assertEqual(emb_ref.dtype, np.float32)
        self.assertEqual(emb_ref.shape, (32,))
        self.assertAlmostEqual(float(np.linalg.norm(emb_ref)), 1.0, places=5)

        sim_same = float(np.dot(emb_ref, emb_same))
        sim_diff = float(np.dot(emb_ref, emb_diff))
        self.assertGreater(sim_same, 0.85)
        self.assertLess(sim_diff, 0.35)
        self.assertGreater(sim_same, sim_diff)

    def test_extract_from_stereo_wav_and_sample_file(self) -> None:
        extractor = VoiceFeatureExtractor(sample_rate=16000, n_bands=32)
        mono = _multi_tone_pcm16([250.0, 500.0, 1000.0], duration_s=0.4)
        stereo = np.column_stack((mono, mono)).ravel()

        with tempfile.TemporaryDirectory() as tmp_dir:
            wav_path = Path(tmp_dir) / "stereo.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(stereo.tobytes())

            emb = extractor.extract_from_wav(wav_path)
            self.assertIsNotNone(emb)
            assert emb is not None
            self.assertEqual(emb.shape, (32,))

        sample_wav = Path(__file__).resolve().parents[1] / "data" / "samples" / "sample_мій_голос_3843.wav"
        if sample_wav.is_file():
            sample_emb = extractor.extract_from_wav(sample_wav)
            self.assertIsNotNone(sample_emb)
            assert sample_emb is not None
            self.assertEqual(sample_emb.shape, (32,))
            self.assertAlmostEqual(float(np.linalg.norm(sample_emb)), 1.0, places=5)


class TestPrimarySpeakerGate(unittest.TestCase):
    """Tests for PrimarySpeakerGate behavior."""

    def test_passes_matching_and_rejects_mismatched_speaker_when_enabled(self) -> None:
        extractor = VoiceFeatureExtractor(sample_rate=16000, n_bands=32)
        primary_audio = _multi_tone_pcm16([200.0, 400.0, 800.0], duration_s=0.32)
        other_audio = _multi_tone_pcm16([2200.0, 3100.0, 4200.0], duration_s=0.32)

        ref_emb = extractor.extract_from_samples(primary_audio)
        self.assertIsNotNone(ref_emb)
        assert ref_emb is not None

        gate = PrimarySpeakerGate(
            sample_rate=16000,
            enabled=True,
            similarity_threshold=0.72,
            hangover_ms=600.0,
        )
        gate.set_reference_embedding(ref_emb)
        self.assertTrue(gate.has_profile)

        # Feed matching speaker in 80 ms chunks.
        chunk_size = 1280
        for i in range(0, len(primary_audio), chunk_size):
            chunk = primary_audio[i : i + chunk_size]
            out = gate.process(chunk)
            np.testing.assert_array_equal(out, chunk)

        self.assertGreater(gate.accepted_frames, 0)
        self.assertEqual(gate.rejected_frames, 0)
        self.assertIsNotNone(gate.last_similarity)
        assert gate.last_similarity is not None
        self.assertGreaterEqual(gate.last_similarity, 0.72)

        # Brief silence gap should remain accepted via hangover.
        silence = np.zeros(1280, dtype=np.int16)
        _ = gate.process(silence)
        self.assertEqual(gate.rejected_frames, 0)

        # Now feed mismatched speaker audio; after buffer shifts, it must be rejected.
        gate.reset()
        rejected_outputs: list[np.ndarray] = []
        for i in range(0, len(other_audio), chunk_size):
            rejected_outputs.append(gate.process(other_audio[i : i + chunk_size]))

        self.assertGreater(gate.rejected_frames, 0)
        self.assertTrue(np.all(rejected_outputs[-1] == 0))
        self.assertIsNotNone(gate.last_similarity)
        assert gate.last_similarity is not None
        self.assertLess(gate.last_similarity, 0.72)

    def test_passes_all_audio_when_disabled(self) -> None:
        extractor = VoiceFeatureExtractor(sample_rate=16000, n_bands=32)
        primary_audio = _multi_tone_pcm16([200.0, 400.0, 800.0], duration_s=0.32)
        other_audio = _multi_tone_pcm16([2200.0, 3100.0, 4200.0], duration_s=0.32)

        ref_emb = extractor.extract_from_samples(primary_audio)
        assert ref_emb is not None

        gate = PrimarySpeakerGate(sample_rate=16000, enabled=False)
        gate.set_reference_embedding(ref_emb)

        out = gate.process(other_audio)
        np.testing.assert_array_equal(out, other_audio)
        self.assertEqual(gate.rejected_frames, 0)


class TestAcousticFrontendFilter(unittest.TestCase):
    """Tests for combined AcousticFrontendFilter pipeline."""

    def test_snapshot_and_configure(self) -> None:
        pipeline = AcousticFrontendFilter(
            sample_rate=16000,
            noise_suppression=True,
            speaker_lock=False,
        )
        snap = pipeline.snapshot()
        self.assertEqual(
            set(snap.keys()),
            {
                "noise_suppression_enabled",
                "speaker_lock_enabled",
                "has_enrolled_profile",
                "rejected_frames",
                "last_similarity",
            },
        )
        self.assertTrue(snap["noise_suppression_enabled"])
        self.assertFalse(snap["speaker_lock_enabled"])
        self.assertFalse(snap["has_enrolled_profile"])
        self.assertEqual(snap["rejected_frames"], 0)
        self.assertIsNone(snap["last_similarity"])

        pipeline.configure(noise_suppression=False, speaker_lock=True)
        audio = _sine_pcm16(400.0, duration_s=0.1)
        out = pipeline.process(audio)
        np.testing.assert_array_equal(out, audio)

        updated = pipeline.snapshot()
        self.assertFalse(updated["noise_suppression_enabled"])
        self.assertTrue(updated["speaker_lock_enabled"])

        pipeline.reset()
        self.assertEqual(pipeline.snapshot()["rejected_frames"], 0)


if __name__ == "__main__":
    unittest.main()
