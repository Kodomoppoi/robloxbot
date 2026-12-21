"""Motor de voz local: STT (faster-whisper) + TTS (piper-tts) + áudio Push-to-Talk."""

from robloxbot.engines.voice.base import (
    STTProvider,
    SynthesisResult,
    TranscriptionResult,
    TTSProvider,
)

__all__ = [
    "STTProvider",
    "SynthesisResult",
    "TTSProvider",
    "TranscriptionResult",
]
