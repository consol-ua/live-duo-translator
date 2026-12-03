"""Pydantic request schemas for the translation backend API."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from config import DEFAULT_JITTER_BUFFER_MS, MAX_JITTER_BUFFER_MS, MIN_JITTER_BUFFER_MS


class CallStartRequest(BaseModel):
    my_mic_index: Optional[int] = None
    call_virtual_mic_index: Optional[int] = None
    call_input_index: Optional[int] = None
    headphones_index: Optional[int] = None
    partner_lang: str = "en"
    outgoing_voice: str = "Puck"
    incoming_voice: str = "Aoede"
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(
        default=DEFAULT_JITTER_BUFFER_MS,
        ge=MIN_JITTER_BUFFER_MS,
        le=MAX_JITTER_BUFFER_MS,
    )
    api_key: Optional[str] = None


class SampleStartRequest(BaseModel):
    sample_id: str
    headphones_index: Optional[int] = None
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(
        default=DEFAULT_JITTER_BUFFER_MS,
        ge=MIN_JITTER_BUFFER_MS,
        le=MAX_JITTER_BUFFER_MS,
    )
    partner_lang: str = "en"
    voice_name: str = "Aoede"
    api_key: Optional[str] = None


class DubbingStartRequest(BaseModel):
    input_device_index: Optional[int] = None
    headphones_index: Optional[int] = None
    source_lang: str = "en"
    voice_name: str = "Aoede"
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(
        default=DEFAULT_JITTER_BUFFER_MS,
        ge=MIN_JITTER_BUFFER_MS,
        le=MAX_JITTER_BUFFER_MS,
    )
    api_key: Optional[str] = None


class MicTestStartRequest(BaseModel):
    mic_index: Optional[int] = None
    partner_lang: str = "en"
    voice_name: str = "Puck"
    api_key: Optional[str] = None


class DuckingRequest(BaseModel):
    ducking_factor: float


class JitterBufferRequest(BaseModel):
    jitter_buffer_ms: int = Field(ge=MIN_JITTER_BUFFER_MS, le=MAX_JITTER_BUFFER_MS)
