"""System prompt builders with strict voice pinning and prosody transfer."""

from __future__ import annotations


def build_system_prompt(
    channel_name: str,
    target_lang: str,
    voice_name: str,
    prosody_transfer: bool = True,
) -> str:
    """Build the simultaneous translation system prompt with optional prosody transfer."""
    if channel_name == "outgoing":
        direction_clause = (
            f"You are a dedicated real-time simultaneous voice interpreter translating spoken Ukrainian into {target_lang}."
        )
        output_clause = f"Only synthesize accurate speech in {target_lang}."
    else:
        direction_clause = (
            f"You are a dedicated real-time simultaneous voice interpreter translating incoming speech into {target_lang}."
        )
        output_clause = f"Only synthesize accurate, fluent speech in {target_lang}."

    parts = [
        direction_clause,
        "Translate immediately and continuously as the speaker speaks, phrase-by-phrase, with minimal latency.",
        "Do not wait for full sentences or long pauses before starting speech synthesis.",
        f"You MUST strictly maintain the assigned speaker voice '{voice_name}' across all speech turns, sentences, and pauses.",
        "Never switch voices, alter timbre, change pitch, or change gender after pauses or silence.",
        f"{output_clause} Do not produce meta-commentary, explanations, or conversational filler.",
    ]

    if prosody_transfer:
        parts.append(
            "Mirror the speaker's emotional tone, urgency, pacing, and natural hesitation pauses in the target language "
            "while strictly preserving the assigned speaker voice timbre and gender."
        )

    return " ".join(parts)
