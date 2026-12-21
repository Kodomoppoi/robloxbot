"""Entrada/saída de áudio local (Push-to-Talk via sounddevice + WAV via soundfile)."""

from __future__ import annotations

import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHANNELS = 1


@dataclass(frozen=True)
class AudioDeviceInfo:
    """Descrição resumida de um dispositivo de áudio local."""

    index: int
    name: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: float


def list_audio_devices() -> list[AudioDeviceInfo]:
    """Lista dispositivos de áudio disponíveis via sounddevice."""
    import sounddevice as sd

    devices: list[AudioDeviceInfo] = []
    for idx, info in enumerate(sd.query_devices()):
        devices.append(
            AudioDeviceInfo(
                index=idx,
                name=str(info["name"]),
                max_input_channels=int(info["max_input_channels"]),
                max_output_channels=int(info["max_output_channels"]),
                default_samplerate=float(info["default_samplerate"]),
            )
        )
    return devices


def wav_duration_sec(audio_path: Path) -> float:
    """Calcula a duração real (em segundos) de um arquivo WAV."""
    with wave.open(str(audio_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return frames / float(rate) if rate > 0 else 0.0


def play_wav(audio_path: Path) -> None:
    """Reproduz um arquivo WAV localmente nos alto-falantes do PC."""
    import sounddevice as sd
    import soundfile as sf

    data, sample_rate = sf.read(str(audio_path), dtype="float32")
    sd.play(data, sample_rate)
    sd.wait()


class PushToTalkRecorder:
    """Gravador Push-to-Talk simples (start/stop controlados por botão, hotkey ou ENTER)."""

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
        device: int | str | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.device = device
        self._chunks: list[Any] = []
        self._lock = threading.Lock()
        self._stream: Any = None

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        import sounddevice as sd

        if self._stream is not None:
            raise RuntimeError("Gravação já está em andamento.")

        self._chunks = []

        def _callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            del frames, time_info, status
            with self._lock:
                self._chunks.append(indata.copy())

        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            device=self.device,
            callback=_callback,
        )
        stream.start()
        self._stream = stream

    def stop(self, output_path: Path) -> tuple[Path, float]:
        import numpy as np
        import soundfile as sf

        stream = self._stream
        if stream is None:
            raise RuntimeError("Nenhuma gravação em andamento.")

        self._stream = None
        stream.stop()
        stream.close()

        with self._lock:
            chunks = list(self._chunks)
            self._chunks.clear()

        if not chunks:
            raise RuntimeError("Nenhum frame de áudio foi capturado do microfone.")

        audio = np.concatenate(chunks, axis=0)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(output_path), audio, self.sample_rate, subtype="PCM_16")
        duration = float(audio.shape[0]) / float(self.sample_rate)
        return output_path, duration
