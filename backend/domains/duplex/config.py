"""Configuration and metrics for full-duplex barge-in handling."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from google.genai import types


class DuplexMode(str, Enum):
    """Supported duplex interruption modes for Gemini Live sessions."""

    STRICT_INTERPRETER = "strict_interpreter"
    NATURAL_FULL_DUPLEX = "natural_full_duplex"


_ACTIVITY_HANDLING_BY_MODE: dict[DuplexMode, types.ActivityHandling] = {
    DuplexMode.STRICT_INTERPRETER: types.ActivityHandling.NO_INTERRUPTION,
    DuplexMode.NATURAL_FULL_DUPLEX: types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
}


def build_realtime_input_config(mode: DuplexMode) -> types.RealtimeInputConfig:
    """Build a Gemini Live RealtimeInputConfig for the given duplex mode."""
    if mode not in _ACTIVITY_HANDLING_BY_MODE:
        raise ValueError(f"Unsupported duplex mode: {mode!r}")

    return types.RealtimeInputConfig(
        activity_handling=_ACTIVITY_HANDLING_BY_MODE[mode],
    )


@dataclass
class DuplexMetrics:
    """Tracks barge-in interruption counts and recovery latency."""

    mode: DuplexMode = DuplexMode.STRICT_INTERPRETER
    interruption_count: int = 0
    last_barge_in_recovery_ms: Optional[float] = None

    def record_interruption(self, recovery_ms: Optional[float] = None) -> None:
        """Record a barge-in interruption and optional recovery latency in ms."""
        self.interruption_count += 1
        if recovery_ms is not None:
            self.last_barge_in_recovery_ms = float(recovery_ms)

    def reset(self, mode: Optional[DuplexMode] = None) -> None:
        """Reset interruption metrics and optionally switch the active mode."""
        self.interruption_count = 0
        self.last_barge_in_recovery_ms = None
        if mode is not None:
            self.mode = mode

    def snapshot(self) -> dict[str, str | int | float | None]:
        """Return a serializable snapshot of the current duplex metrics."""
        return {
            "mode": self.mode.value,
            "interruption_count": self.interruption_count,
            "last_barge_in_recovery_ms": self.last_barge_in_recovery_ms,
        }
