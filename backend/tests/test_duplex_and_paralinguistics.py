"""Unit tests for the duplex and paralinguistics backend domains."""

from __future__ import annotations

import unittest

import numpy as np
from google.genai import types

from domains.duplex import DuplexMetrics, DuplexMode, build_realtime_input_config
from domains.paralinguistics import ParalinguisticTag, ProsodyAnalyzer, build_system_prompt


def _sine_pcm16(
    amplitude: float,
    freq_hz: float = 220.0,
    duration_ms: int = 20,
    sample_rate: int = 16000,
) -> np.ndarray:
    """Generate a mono PCM16 sine wave chunk."""
    num_samples = int(sample_rate * duration_ms / 1000)
    t = np.arange(num_samples, dtype=np.float32) / float(sample_rate)
    wave = amplitude * np.sin(2.0 * np.pi * freq_hz * t)
    return np.clip(wave * 32767.0, -32768, 32767).astype(np.int16)


def _silence_pcm16(duration_ms: int = 20, sample_rate: int = 16000) -> np.ndarray:
    """Generate a mono PCM16 silence chunk."""
    num_samples = int(sample_rate * duration_ms / 1000)
    return np.zeros(num_samples, dtype=np.int16)


class TestDuplexDomain(unittest.TestCase):
    """Tests for duplex configuration and metrics."""

    def test_build_realtime_input_config_strict_interpreter(self) -> None:
        config = build_realtime_input_config(DuplexMode.STRICT_INTERPRETER)
        self.assertIsInstance(config, types.RealtimeInputConfig)
        self.assertEqual(config.activity_handling, types.ActivityHandling.NO_INTERRUPTION)

    def test_build_realtime_input_config_natural_full_duplex(self) -> None:
        config = build_realtime_input_config(DuplexMode.NATURAL_FULL_DUPLEX)
        self.assertIsInstance(config, types.RealtimeInputConfig)
        self.assertEqual(
            config.activity_handling,
            types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        )

    def test_duplex_metrics_tracks_and_resets(self) -> None:
        metrics = DuplexMetrics(mode=DuplexMode.NATURAL_FULL_DUPLEX)
        self.assertEqual(
            metrics.snapshot(),
            {
                "mode": "natural_full_duplex",
                "interruption_count": 0,
                "last_barge_in_recovery_ms": None,
            },
        )

        metrics.record_interruption(recovery_ms=142.5)
        metrics.record_interruption()
        self.assertEqual(
            metrics.snapshot(),
            {
                "mode": "natural_full_duplex",
                "interruption_count": 2,
                "last_barge_in_recovery_ms": 142.5,
            },
        )

        metrics.reset(mode=DuplexMode.STRICT_INTERPRETER)
        self.assertEqual(
            metrics.snapshot(),
            {
                "mode": "strict_interpreter",
                "interruption_count": 0,
                "last_barge_in_recovery_ms": None,
            },
        )


class TestParalinguisticsDomain(unittest.TestCase):
    """Tests for ProsodyAnalyzer and build_system_prompt."""

    def test_prosody_analyzer_returns_neutral_on_silence(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=10)
        self.assertEqual(analyzer.current_tag, ParalinguisticTag.NEUTRAL)

        for _ in range(5):
            tag = analyzer.process(_silence_pcm16())
            self.assertEqual(tag, ParalinguisticTag.NEUTRAL)

        self.assertEqual(analyzer.current_tag, ParalinguisticTag.NEUTRAL)

    def test_prosody_analyzer_classifies_calm_steady_speech(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=10)
        steady_chunk = _sine_pcm16(amplitude=0.08, freq_hz=180.0)

        tag = ParalinguisticTag.NEUTRAL
        for _ in range(10):
            tag = analyzer.process(steady_chunk)

        self.assertEqual(tag, ParalinguisticTag.CALM)

    def test_prosody_analyzer_classifies_urgent_high_energy_dynamics(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=12)
        loud_low = _sine_pcm16(amplitude=0.22, freq_hz=260.0)
        loud_high = _sine_pcm16(amplitude=0.55, freq_hz=320.0)

        tag = ParalinguisticTag.NEUTRAL
        for idx in range(12):
            chunk = loud_high if idx % 2 == 0 else loud_low
            tag = analyzer.process(chunk)

        self.assertIn(tag, (ParalinguisticTag.URGENT, ParalinguisticTag.EMPHATIC))

    def test_prosody_analyzer_classifies_emphatic_high_crest_speech(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=10)
        # Sparse sharp peaks give a high peak-to-RMS crest factor at moderate RMS.
        spiky_chunk = _sine_pcm16(amplitude=0.04, freq_hz=200.0)
        spiky_chunk[0] = 16000
        spiky_chunk[160] = -16000

        tag = ParalinguisticTag.NEUTRAL
        for _ in range(10):
            tag = analyzer.process(spiky_chunk)

        self.assertEqual(tag, ParalinguisticTag.EMPHATIC)

    def test_prosody_analyzer_classifies_hesitant_choppy_speech(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=12)
        voiced = _sine_pcm16(amplitude=0.10, freq_hz=200.0)
        silent = _silence_pcm16()

        tag = ParalinguisticTag.NEUTRAL
        for idx in range(12):
            chunk = voiced if idx % 2 == 0 else silent
            tag = analyzer.process(chunk)

        self.assertEqual(tag, ParalinguisticTag.HESITANT)

    def test_prosody_analyzer_reset(self) -> None:
        analyzer = ProsodyAnalyzer(sample_rate=16000, window_frames=8)
        for _ in range(8):
            analyzer.process(_sine_pcm16(amplitude=0.08))
        self.assertEqual(analyzer.current_tag, ParalinguisticTag.CALM)

        analyzer.reset()
        self.assertEqual(analyzer.current_tag, ParalinguisticTag.NEUTRAL)

    def test_build_system_prompt_with_and_without_prosody_transfer(self) -> None:
        prompt_with_prosody = build_system_prompt(
            channel_name="outgoing",
            target_lang="en",
            voice_name="Puck",
            prosody_transfer=True,
        )
        self.assertIn("Puck", prompt_with_prosody)
        self.assertIn("en", prompt_with_prosody)
        self.assertIn("emotional tone", prompt_with_prosody)
        self.assertIn("urgency", prompt_with_prosody)
        self.assertIn("hesitation", prompt_with_prosody)

        prompt_without_prosody = build_system_prompt(
            channel_name="incoming",
            target_lang="uk",
            voice_name="Aoede",
            prosody_transfer=False,
        )
        self.assertIn("Aoede", prompt_without_prosody)
        self.assertIn("uk", prompt_without_prosody)
        self.assertNotIn("emotional tone", prompt_without_prosody)


if __name__ == "__main__":
    unittest.main()
