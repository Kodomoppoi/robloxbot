"""Adaptador STT 100% local via faster-whisper (auto CUDA -> fallback CPU int8)."""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from robloxbot.core.config import resolve_project_root
from robloxbot.engines.voice.audio_io import DEFAULT_SAMPLE_RATE, wav_duration_sec
from robloxbot.engines.voice.base import TranscriptionResult

logger = logging.getLogger(__name__)
_CUDA_DLL_HANDLES: list[Any] = []
_CUDA_DLLS_REGISTERED = False


def _register_nvidia_dlls() -> list[str]:
    """Registra pastas bin/ de nvidia-cublas-cu12 / nvidia-cudnn-cu12 no Windows."""
    global _CUDA_DLLS_REGISTERED
    if _CUDA_DLLS_REGISTERED:
        return []
    _CUDA_DLLS_REGISTERED = True

    if os.name != "nt":
        return []

    nvidia_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    if not nvidia_root.is_dir():
        return []

    added: list[str] = []
    for sub in sorted(nvidia_root.iterdir()):
        bin_dir = sub / "bin"
        if not bin_dir.is_dir():
            continue
        path_str = str(bin_dir)
        added.append(path_str)
        if hasattr(os, "add_dll_directory"):
            try:
                _CUDA_DLL_HANDLES.append(os.add_dll_directory(path_str))
            except OSError:
                pass
        cur_path = os.environ.get("PATH", "")
        if path_str.lower() not in cur_path.lower():
            os.environ["PATH"] = f"{path_str};{cur_path}" if cur_path else path_str
    return added


def _load_wav_16k_mono(audio_path: Path) -> Any:
    """Lê WAV com soundfile e converte para float32 mono 16 kHz (evita bugs do PyAV)."""
    import numpy as np
    import soundfile as sf

    data, sample_rate = sf.read(str(audio_path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    if sample_rate != DEFAULT_SAMPLE_RATE and mono.size > 0:
        new_len = max(1, int(round(mono.shape[0] * DEFAULT_SAMPLE_RATE / sample_rate)))
        old_idx = np.linspace(0.0, 1.0, num=mono.shape[0], dtype=np.float64)
        new_idx = np.linspace(0.0, 1.0, num=new_len, dtype=np.float64)
        mono = np.interp(new_idx, old_idx, mono).astype(np.float32)
    return np.ascontiguousarray(mono, dtype=np.float32)


def _is_cuda_runtime_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("cuda", "cudnn", "cublas", "library", "dll", "device"))


def default_whisper_dir(root: Path | None = None) -> Path:
    return (root or resolve_project_root()) / "models" / "whisper"


class FasterWhisperSTTProvider:
    """Transcrição local com lazy-load e fallback transparente de GPU CUDA para CPU int8."""

    def __init__(
        self,
        model_size: str = "small",
        *,
        device: str = "auto",
        compute_type: str | None = None,
        models_dir: Path | None = None,
    ) -> None:
        self.model_size = model_size
        self.requested_device = device
        self.compute_type = compute_type
        self.models_dir = models_dir or default_whisper_dir()
        self._model: Any = None
        self._active_device: str = "cpu"
        self._load_ms: float = 0.0

    @property
    def active_device(self) -> str:
        return self._active_device

    def _build_candidates(self) -> list[tuple[str, str]]:
        if self.requested_device == "cpu":
            return [("cpu", self.compute_type or "int8")]
        if self.requested_device == "cuda":
            return [("cuda", self.compute_type or "float16")]
        # auto: tenta GPU primeiro; se bibliotecas CUDA/cuDNN não estiverem no PATH, cai para CPU.
        return [("cuda", self.compute_type or "float16"), ("cpu", "int8")]

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model

        from faster_whisper import WhisperModel

        _register_nvidia_dlls()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        last_error: Exception | None = None

        for dev, ctype in self._build_candidates():
            try:
                t0 = time.perf_counter()
                model = WhisperModel(
                    self.model_size,
                    device=dev,
                    compute_type=ctype,
                    download_root=str(self.models_dir),
                )
                self._load_ms = (time.perf_counter() - t0) * 1000.0
                self._model = model
                self._active_device = dev
                return model
            except Exception as exc:
                logger.warning("Falha ao carregar Whisper em %s (%s): %s", dev, ctype, exc)
                last_error = exc

        raise RuntimeError(
            f"Não foi possível inicializar faster-whisper ({self.model_size}): {last_error}"
        ) from last_error

    def transcribe(self, audio_path: Path, *, language: str = "pt") -> TranscriptionResult:
        if not audio_path.is_file():
            raise FileNotFoundError(f"Arquivo de áudio não encontrado: {audio_path}")

        model = self._ensure_loaded()
        duration = wav_duration_sec(audio_path)
        audio_16k = _load_wav_16k_mono(audio_path)

        t0 = time.perf_counter()
        try:
            segments, info = model.transcribe(
                audio_16k,
                language=language,
                beam_size=1,
                vad_filter=False,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as exc:
            # Em Windows sem cuDNN instalado, o erro às vezes só aparece na primeira inferência.
            if (
                self._active_device == "cuda"
                and self.requested_device == "auto"
                and _is_cuda_runtime_error(exc)
            ):
                logger.warning("Fallback runtime CUDA -> CPU int8 após erro: %s", exc)
                self._model = None
                self.requested_device = "cpu"
                model = self._ensure_loaded()
                t0 = time.perf_counter()
                segments, info = model.transcribe(
                    audio_16k,
                    language=language,
                    beam_size=1,
                    vad_filter=False,
                )
                text = " ".join(seg.text.strip() for seg in segments).strip()
            else:
                raise
        latency_ms = (time.perf_counter() - t0) * 1000.0

        detected_lang = getattr(info, "language", language) or language
        return TranscriptionResult(
            text=text,
            language="pt-BR" if detected_lang.startswith("pt") else detected_lang,
            engine="faster_whisper",
            model=self.model_size,
            device=self._active_device,
            latency_ms=round(latency_ms, 2),
            audio_duration_sec=round(duration, 3),
            load_ms=round(self._load_ms, 2),
        )


class StubSTTProvider:
    """STT fake para testes unitários offline sem modelo Whisper."""

    def __init__(self, fixed_text: str = "oi bot tudo bem") -> None:
        self.fixed_text = fixed_text

    def transcribe(self, audio_path: Path, *, language: str = "pt") -> TranscriptionResult:
        duration = wav_duration_sec(audio_path) if audio_path.is_file() else 0.0
        return TranscriptionResult(
            text=self.fixed_text,
            language="pt-BR" if language.startswith("pt") else language,
            engine="stub",
            model="stub",
            device="cpu",
            latency_ms=0.5,
            audio_duration_sec=round(duration, 3),
            load_ms=0.0,
        )
