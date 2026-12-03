"""Isolated backend acoustics domain for noise suppression and primary speaker lock."""

from domains.acoustics.noise_suppressor import NoiseSuppressor
from domains.acoustics.pipeline import AcousticFrontendFilter
from domains.acoustics.speaker_gate import PrimarySpeakerGate, VoiceFeatureExtractor

__all__ = [
    "AcousticFrontendFilter",
    "NoiseSuppressor",
    "PrimarySpeakerGate",
    "VoiceFeatureExtractor",
]
