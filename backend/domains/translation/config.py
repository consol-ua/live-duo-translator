"""Configuration builder for Gemini 4 Live Translate LiveConnectConfig."""

from __future__ import annotations

from typing import Optional

from google.genai import types


DEFAULT_MODEL = "gemini-4-live-translate"
GEMINI_LIVE_API_VERSION = "v1beta"
AUTO_VOICE_ID = "auto"

AVAILABLE_VOICES = [
    {
        "id": AUTO_VOICE_ID,
        "label": "Авто (Реплікація голосу мовця — найшвидше)",
        "gender": "auto",
    },
    {"id": "Puck", "label": "Puck (Чоловічий / Енергійний, природний)", "gender": "male"},
    {"id": "Charon", "label": "Charon (Чоловічий / Впевнений, спокійний)", "gender": "male"},
    {"id": "Fenrir", "label": "Fenrir (Чоловічий / Низький тембр)", "gender": "male"},
    {"id": "Aoede", "label": "Aoede (Жіночий / Виразний, глибокий)", "gender": "female"},
    {"id": "Kore", "label": "Kore (Жіночий / Спокійний, м'який)", "gender": "female"},
]

PREBUILT_VOICE_NAMES = {"Puck", "Charon", "Fenrir", "Aoede", "Kore"}
VALID_VOICE_NAMES = {AUTO_VOICE_ID, *PREBUILT_VOICE_NAMES}


def build_live_connect_config(
    target_lang: str,
    voice_name: str = AUTO_VOICE_ID,
    echo_target_language: bool = False,
    enable_transcriptions: bool = True,
    resume_handle: Optional[str] = None,
) -> types.LiveConnectConfig:
    """Build a minimal, low-latency LiveConnectConfig for gemini-4-live-translate."""
    speech_config: Optional[types.SpeechConfig] = None
    if voice_name in PREBUILT_VOICE_NAMES:
        speech_config = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
            )
        )

    return types.LiveConnectConfig(
        http_options=types.HttpOptions(api_version=GEMINI_LIVE_API_VERSION),
        response_modalities=[types.Modality.AUDIO],
        speech_config=speech_config,
        translation_config=types.TranslationConfig(
            target_language_code=target_lang,
            echo_target_language=echo_target_language,
        ),
        input_audio_transcription=types.AudioTranscriptionConfig() if enable_transcriptions else None,
        output_audio_transcription=types.AudioTranscriptionConfig() if enable_transcriptions else None,
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.NO_INTERRUPTION,
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            trigger_tokens=24000,
            sliding_window=types.SlidingWindow(target_tokens=12000),
        ),
        session_resumption=types.SessionResumptionConfig(handle=resume_handle),
    )
