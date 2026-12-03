"""Thread-safe domain glossary for technical and engineering terminology."""

from __future__ import annotations

from threading import RLock
from typing import Optional


_DEFAULT_TERMS: dict[str, str] = {
    "latency": "Time delay between a request or audio frame being sent and its processing or playback.",
    "jitter buffer": "Temporary buffer that smooths out packet arrival timing variations in real-time audio/video streams.",
    "failover": "Automatic switching to a redundant or standby system upon failure of the primary component.",
    "microservices": "Architectural style structuring an application as a collection of small, independently deployable services.",
    "SLO": "Service Level Objective: a target reliability or performance threshold measured by an SLI over a time window.",
    "SLA": "Service Level Agreement: a formal commitment defining expected service availability, latency, or support remedies.",
}


class DomainGlossary:
    """Thread-safe, case-insensitive lookup store for engineering domain terms."""

    def __init__(self, initial_terms: Optional[dict[str, str]] = None) -> None:
        """Initialize the glossary with default engineering terms and optional overrides."""
        self._lock: RLock = RLock()
        self._terms: dict[str, tuple[str, str]] = {}

        for term, definition in _DEFAULT_TERMS.items():
            self.add_term(term, definition)

        if initial_terms:
            for term, definition in initial_terms.items():
                self.add_term(term, definition)

    def lookup(self, term: str) -> Optional[str]:
        """Return the definition for a term (case-insensitive), or None if absent."""
        key = term.strip().lower()
        if not key:
            return None
        with self._lock:
            entry = self._terms.get(key)
            return entry[1] if entry is not None else None

    def add_term(self, term: str, definition: str) -> None:
        """Insert or update a domain term and its definition."""
        clean_term = term.strip()
        clean_def = definition.strip()
        if not clean_term or not clean_def:
            return
        with self._lock:
            self._terms[clean_term.lower()] = (clean_term, clean_def)

    def all_terms(self) -> dict[str, str]:
        """Return a snapshot mapping of all canonical terms to their definitions."""
        with self._lock:
            return {canonical: definition for canonical, definition in self._terms.values()}
