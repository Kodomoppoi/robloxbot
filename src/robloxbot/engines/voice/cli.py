"""CLI / checkpoint interativo do motor de voz (robloxbot-voice)."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from robloxbot.core.config import load_settings, resolve_project_root
from robloxbot.engines.voice.audio_io import PushToTalkRecorder, list_audio_devices, play_wav
from robloxbot.engines.voice.stt_whisper import FasterWhisperSTTProvider
from robloxbot.engines.voice.tts_piper import PiperTTSProvider, download_piper_voice


def _normalize_pt(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    no_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", no_accents)
    return " ".join(cleaned.split())


def text_similarity(expected: str, actual: str) -> float:
    """Similaridade normalizada (0..1) útil para validar roundtrip TTS -> STT."""
    a = _normalize_pt(expected)
    b = _normalize_pt(actual)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return round(SequenceMatcher(None, a, b).ratio(), 4)


def _cmd_devices(_: argparse.Namespace) -> int:
    devices = list_audio_devices()
    print(f"=== Dispositivos de áudio ({len(devices)}) ===")
    for d in devices:
        role = []
        if d.max_input_channels > 0:
            role.append(f"IN:{d.max_input_channels}ch")
        if d.max_output_channels > 0:
            role.append(f"OUT:{d.max_output_channels}ch")
        print(f"  [{d.index:2d}] {d.name} ({', '.join(role)}, {int(d.default_samplerate)} Hz)")
    return 0


def _cmd_download(args: argparse.Namespace) -> int:
    onnx_path, json_path = download_piper_voice(args.voice)
    size_mb = round(onnx_path.stat().st_size / (1024 * 1024), 1)
    print(f"Voz pronta: {onnx_path} ({size_mb} MB) | config: {json_path.name}")
    return 0


def _cmd_tts(args: argparse.Namespace) -> int:
    settings = load_settings()
    voice_name = args.voice or settings.voice.tts.voice
    tts = PiperTTSProvider(voice_name=voice_name)
    if args.stream:
        sr = tts.stream_play(args.text)
        print(
            f"TTS STREAM OK | voice={sr.voice} | device={sr.device} "
            f"| load={sr.load_ms:.0f}ms | TTFA={sr.ttfa_ms:.1f}ms "
            f"| total={sr.total_ms:.1f}ms | dur={sr.audio_duration_sec:.2f}s "
            f"| chunks={sr.chunks}"
        )
        return 0
    out = Path(args.output) if args.output else None
    result = tts.synthesize(args.text, output_path=out)
    print(
        f"TTS OK | voice={result.voice} | device={result.device} "
        f"| load={result.load_ms:.0f}ms | synth={result.latency_ms:.1f}ms "
        f"| dur={result.audio_duration_sec:.2f}s | RTF={result.rtf:.3f} "
        f"| file={result.audio_path}"
    )
    if args.play:
        play_wav(result.audio_path)
    return 0


def _cmd_roundtrip(args: argparse.Namespace) -> int:
    settings = load_settings()
    root = resolve_project_root()
    tts = PiperTTSProvider(voice_name=args.voice or settings.voice.tts.voice)
    stt = FasterWhisperSTTProvider(
        model_size=args.model or settings.voice.stt.model_size,
        device=args.device or settings.voice.stt.device,
    )

    tmp_wav = root / "tmp_audio" / "roundtrip_checkpoint.wav"
    synth = tts.synthesize(args.text, output_path=tmp_wav)
    trans = stt.transcribe(synth.audio_path, language="pt")
    sim = text_similarity(args.text, trans.text)

    payload = {
        "input_text": args.text,
        "transcribed_text": trans.text,
        "similarity": sim,
        "tts": {
            "engine": synth.engine,
            "voice": synth.voice,
            "device": synth.device,
            "load_ms": synth.load_ms,
            "latency_ms": synth.latency_ms,
            "duration_sec": synth.audio_duration_sec,
            "rtf": synth.rtf,
        },
        "stt": {
            "engine": trans.engine,
            "model": trans.model,
            "device": trans.device,
            "load_ms": trans.load_ms,
            "latency_ms": trans.latency_ms,
            "duration_sec": trans.audio_duration_sec,
        },
    }
    if args.play:
        play_wav(synth.audio_path)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print("=== Checkpoint Roundtrip TTS -> STT (PT-BR) ===")
        print(f"Original:    {args.text}")
        print(f"Transcrito:  {trans.text}")
        print(f"Similaridade: {sim * 100:.1f}%")
        print(
            f"TTS (piper): load={synth.load_ms:.0f}ms | synth={synth.latency_ms:.1f}ms "
            f"| dur={synth.audio_duration_sec:.2f}s | RTF={synth.rtf:.3f} | dev={synth.device}"
        )
        print(
            f"STT (whisp): load={trans.load_ms:.0f}ms | infer={trans.latency_ms:.1f}ms "
            f"| model={trans.model} | dev={trans.device}"
        )
    return 0 if sim >= 0.70 else 1


def _cmd_ptt(args: argparse.Namespace) -> int:
    settings = load_settings()
    root = resolve_project_root()
    tts = PiperTTSProvider(voice_name=args.voice or settings.voice.tts.voice)
    stt = FasterWhisperSTTProvider(
        model_size=args.model or settings.voice.stt.model_size,
        device=args.device or settings.voice.stt.device,
    )
    recorder = PushToTalkRecorder(device=args.mic_index)
    wav_in = root / "tmp_audio" / "ptt_input.wav"
    wav_out = root / "tmp_audio" / "ptt_echo.wav"

    print("=== Checkpoint Push-to-Talk (PT-BR, 100% Local) ===")
    input("Pressione ENTER para COMEÇAR a gravar...")
    recorder.start()
    input("Gravando... Fale sua frase e pressione ENTER para PARAR...")
    _, rec_dur = recorder.stop(wav_in)
    print(f"Áudio capturado: {rec_dur:.2f}s. Transcrevendo...")

    trans = stt.transcribe(wav_in, language="pt")
    print(f"Você disse ({trans.latency_ms:.0f}ms, {trans.device}): {trans.text}")
    if not trans.text:
        print("Nenhuma fala detectada.")
        return 1

    reply_text = f"Você disse: {trans.text}"
    synth = tts.synthesize(reply_text, output_path=wav_out)
    print(
        f"Eco TTS ({synth.latency_ms:.0f}ms, RTF={synth.rtf:.3f}, "
        f"dur={synth.audio_duration_sec:.2f}s): reproduzindo..."
    )
    play_wav(synth.audio_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Checkpoint CLI do motor de voz local.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dev = sub.add_parser("devices", help="Lista dispositivos de áudio.")
    p_dev.set_defaults(func=_cmd_devices)

    p_dl = sub.add_parser("download", help="Baixa voz Piper PT-BR em models/piper/.")
    p_dl.add_argument("--voice", default="pt_BR-faber-medium")
    p_dl.set_defaults(func=_cmd_download)

    p_tts = sub.add_parser("tts", help="Sintetiza frase com Piper TTS (CPU).")
    p_tts.add_argument("text")
    p_tts.add_argument("--voice", default=None)
    p_tts.add_argument("--output", default=None)
    p_tts.add_argument("--play", action="store_true")
    p_tts.add_argument("--stream", action="store_true", help="Toca direto em memória e mede TTFA.")
    p_tts.set_defaults(func=_cmd_tts)

    p_rt = sub.add_parser("roundtrip", help="Testa TTS -> STT ponta a ponta em PT-BR.")
    p_rt.add_argument("text")
    p_rt.add_argument("--voice", default=None)
    p_rt.add_argument("--model", default=None)
    p_rt.add_argument("--device", default=None, choices=["auto", "cpu", "cuda"])
    p_rt.add_argument("--play", action="store_true")
    p_rt.add_argument("--json", action="store_true")
    p_rt.set_defaults(func=_cmd_roundtrip)

    p_ptt = sub.add_parser("ptt", help="Grava microfone (ENTER/ENTER), transcreve e ecoa.")
    p_ptt.add_argument("--voice", default=None)
    p_ptt.add_argument("--model", default=None)
    p_ptt.add_argument("--device", default=None, choices=["auto", "cpu", "cuda"])
    p_ptt.add_argument("--mic-index", type=int, default=None)
    p_ptt.set_defaults(func=_cmd_ptt)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
