"""Audio domain buffers and sidechain ducking DSP."""

from .buffers import AudioStreamBuffer
from .ducking import SmartDuckingDSP

__all__ = ["AudioStreamBuffer", "SmartDuckingDSP"]
