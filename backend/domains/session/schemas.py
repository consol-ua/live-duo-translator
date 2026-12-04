"""Pydantic request schemas for session and audio endpoints."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from domains.translation import AUTO_VOICE_ID


class CallStartRequest(BaseModel):
    my_mic_index: Optional[int] = None
    call_virtual_mic_index: Optional[int] = None
    call_input_index: Optional[int] = None
    headphones_index: Optional[int] = None
    partner_lang: str = "en"
    outgoing_voice: str = AUTO_VOICE_ID
    incoming_voice: str = AUTO_VOICE_ID
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(default=20, ge=20, le=300)
    api_key: Optional[str] = None


class SampleStartRequest(BaseModel):
    sample_id: str
    headphones_index: Optional[int] = None
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(default=20, ge=20, le=300)
    partner_lang: str = "en"
    voice_name: str = AUTO_VOICE_ID
    api_key: Optional[str] = None


class DubbingStartRequest(BaseModel):
    input_device_index: Optional[int] = None
    headphones_index: Optional[int] = None
    source_lang: str = "en"
    voice_name: str = AUTO_VOICE_ID
    ducking_factor: float = 0.2
    jitter_buffer_ms: int = Field(default=20, ge=20, le=300)
    api_key: Optional[str] = None


class MicTestStartRequest(BaseModel):
    mic_index: Optional[int] = None
    partner_lang: str = "en"
    voice_name: str = AUTO_VOICE_ID
    api_key: Optional[str] = None


class DuckingRequest(BaseModel):
    ducking_factor: float = Field(ge=0.0, le=1.0)


class JitterBufferRequest(BaseModel):
    jitter_buffer_ms: int = Field(ge=20, le=300)
