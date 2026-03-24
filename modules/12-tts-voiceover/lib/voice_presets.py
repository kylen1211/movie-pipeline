from __future__ import annotations

# Author: Jimi

VOICE_PRESETS: dict[str, str] = {
    "en": "en-US-GuyNeural",
    "zh": "zh-CN-YunyangNeural",
}

VOICE_LANGUAGE_PREFIX: dict[str, str] = {
    "en": "en",
    "zh": "zh",
}

# Chinese CPM ÷ 1.67 ≈ equivalent English WPM for G-TTS unified [130, 180] range
ZH_CPM_TO_WPM_FACTOR: float = 1.67


def get_default_voice(language: str) -> str:
    return VOICE_PRESETS.get(language, VOICE_PRESETS["en"])


def voice_matches_language(voice: str, language: str) -> bool:
    prefix = VOICE_LANGUAGE_PREFIX.get(language, language)
    return voice.startswith(prefix)
