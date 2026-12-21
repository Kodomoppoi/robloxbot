"""Contratos e interfaces plugáveis para motores de voz (STT e TTS)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from robloxbot.core.contracts import VoiceInput


@dataclass(frozen=True)
class TranscriptionResult:
    """Resultado normalizado de uma transcrição STT."""

    text: str
    language: str
    engine: str
    model: str
    device: str
    latency_ms: float
    audio_duration_sec: float
    load_ms: float = 0.0

    def to_voice_input(self, *, source: str = "mic") -> VoiceInput:
        """Converte a transcrição no contrato canônico VoiceInput."""
        cleaned = self.text.strip()
        if not cleaned:
            raise ValueError("Transcrição vazia não pode gerar VoiceInput.")
        return VoiceInput(
            source="mic" if source == "mic" else "text",
            text=cleaned,
            language=self.language,
            stt_latency_ms=max(0.0, self.latency_ms),
        )


@dataclass(frozen=True)
class SynthesisResult:
    """Resultado normalizado de uma síntese TTS local."""

    audio_path: Path
    voice: str
    engine: str
    device: str
    latency_ms: float
    audio_duration_sec: float
    sample_rate: int
    load_ms: float = 0.0

    @property
    def rtf(self) -> float:
        """Real-Time Factor (< 1.0 significa mais rápido que tempo real)."""
        if self.audio_duration_sec <= 0:
            return 0.0
        return round((self.latency_ms / 1000.0) / self.audio_duration_sec, 4)


@dataclass(frozen=True)
class StreamResult:
    """Resultado de reprodução TTS em streaming direto em memória (sem arquivo WAV)."""

    voice: str
    engine: str
    device: str
    ttfa_ms: float
    total_ms: float
    audio_duration_sec: float
    chunks: int
    sample_rate: int
    load_ms: float = 0.0


class STTProvider(Protocol):
    """Interface plugável de Speech-to-Text."""

    def transcribe(self, audio_path: Path, *, language: str = "pt") -> TranscriptionResult: ...


class TTSProvider(Protocol):
    """Interface plugável de Text-to-Speech."""

    def synthesize(self, text: str, output_path: Path | None = None) -> SynthesisResult: ...
