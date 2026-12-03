"""Unit tests for the isolated backend evaluation domain."""

import unittest

import numpy as np

from domains.evaluation import EvaluationTracker, NoiseMixer, NoiseScenario


class NoiseMixerTests(unittest.TestCase):
    """Tests for NoiseScenario and NoiseMixer."""

    def _sine_signal(
        self,
        num_samples: int = 3200,
        freq_hz: float = 440.0,
        amplitude: float = 4000.0,
        sample_rate: int = 16000,
    ) -> np.ndarray:
        t = np.arange(num_samples, dtype=np.float64) / float(sample_rate)
        return np.rint(amplitude * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.int16)

    def test_none_scenario_leaves_samples_identical(self) -> None:
        signal = self._sine_signal()
        mixer = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.NONE, snr_db=5.0)

        output = mixer.mix(signal)

        self.assertEqual(output.dtype, np.int16)
        self.assertEqual(output.shape, signal.shape)
        np.testing.assert_array_equal(output, signal)
        self.assertIsNotNone(mixer.last_signal_rms_db)
        self.assertIsNone(mixer.last_noise_rms_db)

    def test_non_none_scenarios_produce_valid_int16_same_shape(self) -> None:
        signal = self._sine_signal(num_samples=4800)
        non_none = [
            NoiseScenario.TV_DIALOGUE,
            NoiseScenario.CAR_CABIN,
            NoiseScenario.OFFICE_CHATTER,
            NoiseScenario.HOSPITAL_PA,
        ]

        for scenario in non_none:
            with self.subTest(scenario=scenario.value):
                mixer = NoiseMixer(sample_rate=16000, scenario=scenario, snr_db=10.0)
                output = mixer.mix(signal)

                self.assertEqual(output.dtype, np.int16)
                self.assertEqual(output.shape, signal.shape)
                self.assertFalse(np.array_equal(output, signal))
                self.assertIsNotNone(mixer.last_signal_rms_db)
                self.assertIsNotNone(mixer.last_noise_rms_db)

    def test_deterministic_output_across_instances(self) -> None:
        signal = self._sine_signal(num_samples=3200)
        mixer_a = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.TV_DIALOGUE, snr_db=8.0)
        mixer_b = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.TV_DIALOGUE, snr_db=8.0)

        out_a = mixer_a.mix(signal)
        out_b = mixer_b.mix(signal)

        np.testing.assert_array_equal(out_a, out_b)

    def test_snr_clamping(self) -> None:
        low_mixer = NoiseMixer(scenario=NoiseScenario.CAR_CABIN, snr_db=-20.0)
        high_mixer = NoiseMixer(scenario=NoiseScenario.CAR_CABIN, snr_db=45.0)

        self.assertEqual(low_mixer.snr_db, -5.0)
        self.assertEqual(high_mixer.snr_db, 20.0)

        low_mixer.configure(snr_db=99.0)
        self.assertEqual(low_mixer.snr_db, 20.0)

    def test_snr_scaling_accuracy(self) -> None:
        signal = self._sine_signal(num_samples=16000, amplitude=6000.0)
        mixer_0db = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.CAR_CABIN, snr_db=0.0)
        mixer_20db = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.CAR_CABIN, snr_db=20.0)

        out_0db = mixer_0db.mix(signal)
        out_20db = mixer_20db.mix(signal)

        self.assertIsNotNone(mixer_0db.last_signal_rms_db)
        self.assertIsNotNone(mixer_0db.last_noise_rms_db)
        self.assertIsNotNone(mixer_20db.last_noise_rms_db)

        # Difference between 0 dB and 20 dB SNR noise levels should be ~20 dB
        noise_diff_db = mixer_0db.last_noise_rms_db - mixer_20db.last_noise_rms_db  # type: ignore[operator]
        self.assertAlmostEqual(noise_diff_db, 20.0, delta=0.2)

        # Signal-to-noise ratio measured in dBFS should match configured snr_db
        measured_snr_0db = mixer_0db.last_signal_rms_db - mixer_0db.last_noise_rms_db  # type: ignore[operator]
        measured_snr_20db = mixer_20db.last_signal_rms_db - mixer_20db.last_noise_rms_db  # type: ignore[operator]
        self.assertAlmostEqual(measured_snr_0db, 0.0, delta=0.2)
        self.assertAlmostEqual(measured_snr_20db, 20.0, delta=0.2)

        # Empirical residual noise RMS in the output should also be measurably larger at 0 dB than 20 dB
        residual_0 = out_0db.astype(np.float64) - signal.astype(np.float64)
        residual_20 = out_20db.astype(np.float64) - signal.astype(np.float64)
        rms_0 = float(np.sqrt(np.mean(residual_0**2)))
        rms_20 = float(np.sqrt(np.mean(residual_20**2)))
        self.assertGreater(rms_0, rms_20 * 5.0)

    def test_silent_signal_uses_fallback_reference_rms(self) -> None:
        silence = np.zeros(3200, dtype=np.int16)
        mixer = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.OFFICE_CHATTER, snr_db=0.0)

        output = mixer.mix(silence)

        expected_noise_db = 20.0 * np.log10(1500.0 / 32767.0)
        self.assertIsNotNone(mixer.last_noise_rms_db)
        self.assertAlmostEqual(mixer.last_noise_rms_db, expected_noise_db, delta=0.2)  # type: ignore[arg-type]
        self.assertGreater(float(np.sqrt(np.mean(output.astype(np.float64) ** 2))), 1000.0)

    def test_clipping_prevents_int16_overflow(self) -> None:
        loud_signal = np.full(1600, 32000, dtype=np.int16)
        mixer = NoiseMixer(sample_rate=16000, scenario=NoiseScenario.HOSPITAL_PA, snr_db=-5.0)

        output = mixer.mix(loud_signal)

        self.assertEqual(output.dtype, np.int16)
        self.assertTrue(np.all(output <= 32767))
        self.assertTrue(np.all(output >= -32768))

    def test_empty_signal_returns_empty_int16(self) -> None:
        empty = np.array([], dtype=np.int16)
        mixer = NoiseMixer(scenario=NoiseScenario.TV_DIALOGUE, snr_db=10.0)

        output = mixer.mix(empty)

        self.assertEqual(output.dtype, np.int16)
        self.assertEqual(output.size, 0)
        self.assertIsNone(mixer.last_signal_rms_db)
        self.assertIsNone(mixer.last_noise_rms_db)


class EvaluationTrackerTests(unittest.TestCase):
    """Tests for EvaluationTracker."""

    def test_snapshot_returns_expected_keys_and_values(self) -> None:
        tracker = EvaluationTracker(scenario=NoiseScenario.HOSPITAL_PA, snr_db=12.5)
        initial = tracker.snapshot()
        self.assertEqual(
            initial,
            {
                "noise_scenario": "hospital_pa",
                "snr_db": 12.5,
                "injected_noise_rms_db": None,
                "signal_rms_db": None,
                "frames_processed": 0,
            },
        )

        tracker.record_frame(signal_rms_db=-18.4, noise_rms_db=-30.9)
        tracker.record_frame(signal_rms_db=-17.2, noise_rms_db=-29.7)
        updated = tracker.snapshot()
        self.assertEqual(
            updated,
            {
                "noise_scenario": "hospital_pa",
                "snr_db": 12.5,
                "injected_noise_rms_db": -29.7,
                "signal_rms_db": -17.2,
                "frames_processed": 2,
            },
        )

        tracker.configure(scenario=NoiseScenario.CAR_CABIN, snr_db=30.0)
        tracker.reset()
        after_reset = tracker.snapshot()
        self.assertEqual(
            after_reset,
            {
                "noise_scenario": "car_cabin",
                "snr_db": 20.0,
                "injected_noise_rms_db": None,
                "signal_rms_db": None,
                "frames_processed": 0,
            },
        )


if __name__ == "__main__":
    unittest.main()
