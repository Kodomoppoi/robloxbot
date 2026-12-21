"""Adaptador TTS 100% local via Piper (CPU, 0 VRAM, zero serviços de terceiros)."""

from __future__ import annotations

import inspect
import time
import urllib.request
import wave
from pathlib import Path
from typing import Any

from robloxbot.core.config import resolve_project_root
from robloxbot.core.contracts import new_id
from robloxbot.engines.voice.audio_io import wav_duration_sec
from robloxbot.engines.voice.base import StreamResult, SynthesisResult

PIPER_VOICES_BASE_URL = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/pt/pt_BR"
)

KNOWN_PTBR_VOICES: dict[str, tuple[str, str]] = {
    "pt_BR-faber-medium": (
        f"{PIPER_VOICES_BASE_URL}/faber/medium/pt_BR-faber-medium.onnx",
        f"{PIPER_VOICES_BASE_URL}/faber/medium/pt_BR-faber-medium.onnx.json",
    ),
    "pt_BR-edresson-low": (
        f"{PIPER_VOICES_BASE_URL}/edresson/low/pt_BR-edresson-low.onnx",
        f"{PIPER_VOICES_BASE_URL}/edresson/low/pt_BR-edresson-low.onnx.json",
    ),
}


def default_piper_dir(root: Path | None = None) -> Path:
    return (root or resolve_project_root()) / "models" / "piper"


def download_piper_voice(
    voice_name: str = "pt_BR-faber-medium",
    *,
    models_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Baixa voz oficial PT-BR (.onnx + .onnx.json) para models/piper/ (ignorado pelo Git)."""
    if voice_name not in KNOWN_PTBR_VOICES:
        available = ", ".join(sorted(KNOWN_PTBR_VOICES))
        raise ValueError(f"Voz '{voice_name}' desconhecida. Opções: {available}")

    onnx_url, json_url = KNOWN_PTBR_VOICES[voice_name]
    target_dir = models_dir or default_piper_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    onnx_path = target_dir / f"{voice_name}.onnx"
    json_path = target_dir / f"{voice_name}.onnx.json"

    for url, dest in ((onnx_url, onnx_path), (json_url, json_path)):
        if dest.is_file() and dest.stat().st_size > 0:
            continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(dest)

    return onnx_path, json_path


class PiperTTSProvider:
    """Síntese TTS local em CPU usando ``piper-tts`` (lazy-load do modelo ONNX)."""

    def __init__(
        self,
        voice_name: str = "pt_BR-faber-medium",
        *,
        models_dir: Path | None = None,
        output_dir: Path | None = None,
    ) -> None:
        self.voice_name = voice_name
        self.models_dir = models_dir or default_piper_dir()
        self.output_dir = output_dir or (resolve_project_root() / "tmp_audio")
        self._voice: Any = None
        self._load_ms: float = 0.0

    @property
    def model_path(self) -> Path:
        return self.models_dir / f"{self.voice_name}.onnx"

    @property
    def config_path(self) -> Path:
        return self.models_dir / f"{self.voice_name}.onnx.json"

    def _ensure_loaded(self) -> Any:
        if self._voice is not None:
            return self._voice

        if not self.model_path.is_file() or not self.config_path.is_file():
            raise FileNotFoundError(
                f"Voz Piper '{self.voice_name}' não encontrada em {self.models_dir}. "
                f"Execute: robloxbot-voice download --voice {self.voice_name}"
            )

        from piper import PiperVoice

        t0 = time.perf_counter()
        self._voice = PiperVoice.load(
            str(self.model_path),
            config_path=str(self.config_path),
            use_cuda=False,
        )
        self._load_ms = (time.perf_counter() - t0) * 1000.0
        return self._voice

    def synthesize(self, text: str, output_path: Path | None = None) -> SynthesisResult:
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Texto vazio não pode ser sintetizado.")

        voice = self._ensure_loaded()
        dest = output_path or (self.output_dir / f"{new_id('tts')}.wav")
        dest.parent.mkdir(parents=True, exist_ok=True)

        t0 = time.perf_counter()
        with wave.open(str(dest), "wb") as wf:
            if hasattr(voice, "synthesize_wav"):
                voice.synthesize_wav(cleaned, wf)
            elif hasattr(voice, "synthesize") and "wav_file" in inspect.signature(
                voice.synthesize
            ).parameters:
                voice.synthesize(cleaned, wf)
            else:
                # Compatibilidade com API Piper >=1.3 que retorna chunks AudioChunk
                sample_rate = int(getattr(voice.config, "sample_rate", 22050))
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                for chunk in voice.synthesize(cleaned):
                    wf.writeframes(chunk.audio_int16_bytes)
        latency_ms = (time.perf_counter() - t0) * 1000.0

        with wave.open(str(dest), "rb") as wf:
            sample_rate = wf.getframerate()
        duration = wav_duration_sec(dest)

        return SynthesisResult(
            audio_path=dest,
            voice=self.voice_name,
            engine="piper",
            device="cpu",
            latency_ms=round(latency_ms, 2),
            audio_duration_sec=round(duration, 3),
            sample_rate=sample_rate,
            load_ms=round(self._load_ms, 2),
        )

    def stream_play(
        self,
        text: str,
        *,
        device: int | str | None = None,
    ) -> StreamResult:
        """Sintetiza e reproduz chunk-a-chunk em memória, medindo TTFA real."""
        import numpy as np
        import sounddevice as sd

        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Texto vazio não pode ser sintetizado.")

        voice = self._ensure_loaded()
        sample_rate = int(getattr(voice.config, "sample_rate", 22050))
        t0 = time.perf_counter()
        ttfa_ms: float | None = None
        chunks = 0
        total_samples = 0

        with sd.OutputStream(
            samplerate=sample_rate,
            channels=1,
            dtype="int16",
            device=device,
        ) as stream:
            for chunk in voice.synthesize(cleaned):
                raw = getattr(chunk, "audio_int16_bytes", b"")
                if not raw:
                    continue
                samples = np.frombuffer(raw, dtype=np.int16).reshape(-1, 1)
                if ttfa_ms is None:
                    ttfa_ms = (time.perf_counter() - t0) * 1000.0
                stream.write(samples)
                chunks += 1
                total_samples += samples.shape[0]

        total_ms = (time.perf_counter() - t0) * 1000.0
        duration = total_samples / float(sample_rate) if sample_rate > 0 else 0.0
        return StreamResult(
            voice=self.voice_name,
            engine="piper",
            device="cpu",
            ttfa_ms=round(ttfa_ms if ttfa_ms is not None else total_ms, 2),
            total_ms=round(total_ms, 2),
            audio_duration_sec=round(duration, 3),
            chunks=chunks,
            sample_rate=sample_rate,
            load_ms=round(self._load_ms, 2),
        )


class StubTTSProvider:
    """TTS fake para testes unitários offline sem modelo ONNX."""

    def __init__(self, voice_name: str = "stub-ptbr") -> None:
        self.voice_name = voice_name

    def synthesize(self, text: str, output_path: Path | None = None) -> SynthesisResult:
        if not text.strip():
            raise ValueError("Texto vazio não pode ser sintetizado.")
        dest = output_path or Path("stub.wav")
        dest.parent.mkdir(parents=True, exist_ok=True)
        sample_rate = 16000
        frames = int(sample_rate * 0.25)
        with wave.open(str(dest), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(b"\x00\x00" * frames)
        return SynthesisResult(
            audio_path=dest,
            voice=self.voice_name,
            engine="stub",
            device="cpu",
            latency_ms=1.0,
            audio_duration_sec=0.25,
            sample_rate=sample_rate,
            load_ms=0.0,
        )

    def stream_play(self, text: str, *, device: int | str | None = None) -> StreamResult:
        del device
        if not text.strip():
            raise ValueError("Texto vazio não pode ser sintetizado.")
        return StreamResult(
            voice=self.voice_name,
            engine="stub",
            device="cpu",
            ttfa_ms=1.0,
            total_ms=2.0,
            audio_duration_sec=0.25,
            chunks=1,
            sample_rate=16000,
            load_ms=0.0,
        )
