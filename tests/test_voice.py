"""Testes offline do motor de voz (contratos, stubs, RTF e similaridade PT-BR)."""

from __future__ import annotations

from pathlib import Path

import pytest

from robloxbot.engines.voice.base import SynthesisResult, TranscriptionResult
from robloxbot.engines.voice.cli import build_parser, text_similarity
from robloxbot.engines.voice.stt_whisper import (
    StubSTTProvider,
    _is_cuda_runtime_error,
    _load_wav_16k_mono,
)
from robloxbot.engines.voice.tts_piper import (
    PiperTTSProvider,
    StubTTSProvider,
    download_piper_voice,
)


def test_stub_tts_and_stt_roundtrip(tmp_path: Path) -> None:
    tts = StubTTSProvider()
    stt = StubSTTProvider(fixed_text="Olá, tudo bem por aí?")

    wav_path = tmp_path / "echo.wav"
    synth = tts.synthesize("Olá, tudo bem por aí?", output_path=wav_path)
    assert synth.audio_path.is_file()
    assert synth.audio_duration_sec > 0
    assert synth.rtf == pytest.approx(0.004)

    trans = stt.transcribe(synth.audio_path, language="pt")
    voice_in = trans.to_voice_input(source="mic")
    assert voice_in.source == "mic"
    assert voice_in.language == "pt-BR"
    assert voice_in.text == "Olá, tudo bem por aí?"


def test_empty_transcription_and_tts_rejected() -> None:
    empty = TranscriptionResult(
        text="   ",
        language="pt-BR",
        engine="stub",
        model="stub",
        device="cpu",
        latency_ms=1.0,
        audio_duration_sec=0.5,
    )
    with pytest.raises(ValueError, match="vazia"):
        empty.to_voice_input()

    with pytest.raises(ValueError, match="vazio"):
        StubTTSProvider().synthesize("   ")


def test_synthesis_rtf_handles_zero_duration() -> None:
    res = SynthesisResult(
        audio_path=Path("x.wav"),
        voice="stub",
        engine="stub",
        device="cpu",
        latency_ms=12.0,
        audio_duration_sec=0.0,
        sample_rate=16000,
    )
    assert res.rtf == 0.0


def test_text_similarity_normalizes_accents_and_punctuation() -> None:
    assert text_similarity("Olá, tudo bem!", "ola tudo bem") == 1.0
    assert text_similarity("Caderno acordou cedo", "caderno acordou cedo.") == 1.0
    assert text_similarity("abc", "xyz") == 0.0


def test_piper_missing_voice_gives_actionable_error(tmp_path: Path) -> None:
    tts = PiperTTSProvider(voice_name="pt_BR-faber-medium", models_dir=tmp_path)
    with pytest.raises(FileNotFoundError, match="robloxbot-voice download"):
        tts.synthesize("teste")


def test_download_rejects_unknown_voice() -> None:
    with pytest.raises(ValueError, match="desconhecida"):
        download_piper_voice("pt_BR-nao-existe")


def test_voice_cli_parser_commands() -> None:
    parser = build_parser()
    args = parser.parse_args(["roundtrip", "Olá mundo", "--device", "cpu", "--json"])
    assert args.command == "roundtrip"
    assert args.device == "cpu"
    assert args.json is True


def test_load_wav_16k_mono_resamples_without_pyav(tmp_path: Path) -> None:
    import wave

    wav_path = tmp_path / "tone_22k.wav"
    sample_rate = 22050
    frames = int(sample_rate * 0.5)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)

    arr = _load_wav_16k_mono(wav_path)
    assert arr.dtype.name == "float32"
    assert arr.ndim == 1
    assert 7900 <= arr.shape[0] <= 8100


def test_cuda_runtime_error_classifier() -> None:
    assert _is_cuda_runtime_error(RuntimeError("Library cublas64_12.dll is not found")) is True
    assert (
        _is_cuda_runtime_error(TypeError("unexpected keyword argument 'metadata_errors'")) is False
    )


def test_stub_stream_play_and_cli_stream_flag() -> None:
    sr = StubTTSProvider().stream_play("Olá stream!")
    assert sr.ttfa_ms <= sr.total_ms
    assert sr.chunks == 1

    with pytest.raises(ValueError, match="vazio"):
        StubTTSProvider().stream_play("   ")

    args = build_parser().parse_args(["tts", "Oi", "--stream"])
    assert args.command == "tts"
    assert args.stream is True


def test_wav_peak_rms_detects_silence(tmp_path: Path) -> None:
    import wave

    from robloxbot.engines.voice.audio_io import wav_peak_rms

    silent_wav = tmp_path / "silent.wav"
    with wave.open(str(silent_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)

    peak, rms = wav_peak_rms(silent_wav)
    assert peak == 0
    assert rms == 0.0
