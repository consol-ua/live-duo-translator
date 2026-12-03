"""Unit tests for OnlineSpeakerTracker, DomainGlossary, and AsyncToolRunner."""

from __future__ import annotations

import asyncio
import unittest

import numpy as np
from google.genai import types

from domains.diarization import OnlineSpeakerTracker
from domains.tools import ActionItem, AsyncToolRunner, DomainGlossary


def _make_harmonic_pcm16(
    freqs_hz: list[float],
    duration_s: float = 0.32,
    sample_rate: int = 16000,
    amplitude: float = 0.35,
) -> np.ndarray:
    """Synthesize a PCM16 mono signal with distinct harmonic content."""
    n_samples = int(duration_s * sample_rate)
    t = np.arange(n_samples, dtype=np.float64) / float(sample_rate)
    wave = np.zeros(n_samples, dtype=np.float64)
    for idx, freq in enumerate(freqs_hz):
        weight = 1.0 / float(idx + 1)
        wave += weight * np.sin(2.0 * np.pi * freq * t)
    peak = float(np.max(np.abs(wave))) or 1.0
    scaled = (wave / peak) * amplitude * 32767.0
    return np.clip(np.round(scaled), -32768, 32767).astype(np.int16)


class TestOnlineSpeakerTracker(unittest.TestCase):
    """Tests for OnlineSpeakerTracker."""

    def test_consistent_and_distinct_speakers_with_chunk_accumulation(self) -> None:
        tracker = OnlineSpeakerTracker(
            sample_rate=16000, similarity_threshold=0.78, max_speakers=6
        )

        # Silence should not enroll a speaker
        silence = np.zeros(5120, dtype=np.int16)
        self.assertEqual(tracker.process(silence), (None, None))
        self.assertEqual(
            tracker.snapshot(),
            {
                "active_speaker_id": None,
                "active_speaker_label": None,
                "speakers_detected": 0,
            },
        )

        # Sub-window chunk (< 320 ms) buffers without assigning until window completes
        speaker_a = _make_harmonic_pcm16([160.0, 320.0, 480.0], duration_s=0.32)
        half = speaker_a.size // 2
        self.assertEqual(tracker.process(speaker_a[:half]), (None, None))
        self.assertEqual(tracker.process(speaker_a[half:]), ("speaker_1", "Спікер 1"))

        # Repeated consistent speaker keeps Спікер 1
        speaker_a_repeat = _make_harmonic_pcm16([165.0, 330.0, 495.0], duration_s=0.32)
        self.assertEqual(tracker.process(speaker_a_repeat), ("speaker_1", "Спікер 1"))
        self.assertEqual(tracker.snapshot()["speakers_detected"], 1)

        # Distinct high-frequency profile creates Спікер 2
        speaker_b = _make_harmonic_pcm16([2200.0, 3100.0, 4200.0], duration_s=0.32)
        self.assertEqual(tracker.process(speaker_b), ("speaker_2", "Спікер 2"))
        self.assertEqual(
            tracker.snapshot(),
            {
                "active_speaker_id": "speaker_2",
                "active_speaker_label": "Спікер 2",
                "speakers_detected": 2,
            },
        )

        # Switching back to speaker A re-identifies Спікер 1
        self.assertEqual(tracker.process(speaker_a), ("speaker_1", "Спікер 1"))
        self.assertEqual(tracker.snapshot()["speakers_detected"], 2)

    def test_max_speakers_and_reset(self) -> None:
        tracker = OnlineSpeakerTracker(
            sample_rate=16000, similarity_threshold=0.78, max_speakers=2
        )

        s1 = _make_harmonic_pcm16([150.0, 300.0], duration_s=0.32)
        s2 = _make_harmonic_pcm16([1800.0, 2700.0], duration_s=0.32)
        s3 = _make_harmonic_pcm16([5000.0, 6200.0], duration_s=0.32)

        self.assertEqual(tracker.process(s1), ("speaker_1", "Спікер 1"))
        self.assertEqual(tracker.process(s2), ("speaker_2", "Спікер 2"))

        # Third distinct speaker must not exceed max_speakers=2
        tracker.process(s3)
        self.assertEqual(tracker.snapshot()["speakers_detected"], 2)

        tracker.reset()
        self.assertEqual(
            tracker.snapshot(),
            {
                "active_speaker_id": None,
                "active_speaker_label": None,
                "speakers_detected": 0,
            },
        )
        self.assertEqual(tracker.process(s2), ("speaker_1", "Спікер 1"))


class TestDomainGlossary(unittest.TestCase):
    """Tests for DomainGlossary."""

    def test_preseeded_case_insensitive_lookup_and_add_term(self) -> None:
        glossary = DomainGlossary()

        for expected_term in (
            "latency",
            "jitter buffer",
            "failover",
            "microservices",
            "SLO",
            "SLA",
        ):
            self.assertIsNotNone(glossary.lookup(expected_term))

        self.assertEqual(glossary.lookup("slo"), glossary.lookup("  SLO  "))
        self.assertIsNone(glossary.lookup("nonexistent_term_xyz"))
        self.assertIsNone(glossary.lookup("   "))

        glossary.add_term("Circuit Breaker", "Stops cascading failures by tripping on errors.")
        self.assertEqual(
            glossary.lookup("circuit breaker"),
            "Stops cascading failures by tripping on errors.",
        )
        terms = glossary.all_terms()
        self.assertIn("Circuit Breaker", terms)


class TestAsyncToolRunner(unittest.TestCase):
    """Tests for AsyncToolRunner."""

    def test_build_tools_declarations(self) -> None:
        runner = AsyncToolRunner()
        tools = runner.build_tools()

        self.assertEqual(len(tools), 1)
        self.assertIsInstance(tools[0], types.Tool)
        declarations = tools[0].function_declarations or []
        names = [decl.name for decl in declarations]
        self.assertEqual(names, ["lookup_domain_glossary", "capture_action_item"])

        for decl in declarations:
            self.assertIsInstance(decl, types.FunctionDeclaration)
            self.assertIsInstance(decl.parameters, types.Schema)
            self.assertEqual(decl.parameters.type, types.Type.OBJECT)

    def test_execute_lookup_and_capture_action_items(self) -> None:
        glossary = DomainGlossary()
        runner = AsyncToolRunner(glossary=glossary)

        async def _run() -> None:
            lookup_hit = await runner.execute_call(
                types.FunctionCall(
                    id="call-1",
                    name="lookup_domain_glossary",
                    args={"term": "latency"},
                )
            )
            self.assertIsInstance(lookup_hit, types.FunctionResponse)
            self.assertEqual(lookup_hit.id, "call-1")
            self.assertEqual(lookup_hit.name, "lookup_domain_glossary")
            self.assertTrue(lookup_hit.response["found"])
            self.assertIsInstance(lookup_hit.response["definition"], str)

            lookup_miss = await runner.execute_call(
                types.FunctionCall(
                    id="call-2",
                    name="lookup_domain_glossary",
                    args={"term": "unknown_xyz"},
                )
            )
            self.assertFalse(lookup_miss.response["found"])
            self.assertIsNone(lookup_miss.response["definition"])

            capture_res = await runner.execute_call(
                types.FunctionCall(
                    id="call-3",
                    name="capture_action_item",
                    args={"text": "Prepare failover runbook", "owner": "Olena"},
                )
            )
            self.assertEqual(capture_res.id, "call-3")
            self.assertEqual(capture_res.name, "capture_action_item")
            self.assertTrue(capture_res.response["captured"])
            self.assertEqual(capture_res.response["owner"], "Olena")
            self.assertEqual(capture_res.response["total_action_items"], 1)

            unknown_res = await runner.execute_call(
                types.FunctionCall(id="call-4", name="unknown_tool", args={})
            )
            self.assertIn("error", unknown_res.response)

        asyncio.run(_run())

        self.assertEqual(len(runner.action_items), 1)
        self.assertIsInstance(runner.action_items[0], ActionItem)
        snap = runner.snapshot_action_items()
        self.assertEqual(len(snap), 1)
        self.assertEqual(snap[0]["text"], "Prepare failover runbook")
        self.assertEqual(snap[0]["owner"], "Olena")

        runner.reset()
        self.assertEqual(runner.snapshot_action_items(), [])

    def test_action_items_capped_at_50(self) -> None:
        runner = AsyncToolRunner()

        async def _run_many() -> None:
            for idx in range(55):
                await runner.execute_call(
                    types.FunctionCall(
                        id=f"c-{idx}",
                        name="capture_action_item",
                        args={"text": f"Task {idx}"},
                    )
                )

        asyncio.run(_run_many())
        self.assertEqual(len(runner.action_items), 50)
        self.assertEqual(runner.action_items[0].text, "Task 5")
        self.assertEqual(runner.action_items[-1].text, "Task 54")


if __name__ == "__main__":
    unittest.main()
