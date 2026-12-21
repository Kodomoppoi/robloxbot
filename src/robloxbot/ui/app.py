"""Painel visual executável (tkinter) em tema amadeirado leve para testes das fases."""

from __future__ import annotations

import argparse
import json
import queue
import threading
import tkinter as tk
import webbrowser
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk
from typing import Any

from robloxbot import __version__
from robloxbot.bridge.server import BackgroundBridgeServer
from robloxbot.bridge.state import MoveAction, NpcBridgeState
from robloxbot.core.benchmark import run_full_benchmark, save_report
from robloxbot.core.config import load_settings, resolve_project_root
from robloxbot.core.contracts import DecisionResult
from robloxbot.core.diagnostics import collect_diagnostics
from robloxbot.engines.behavior.persona import (
    PersonaEntry,
    export_persona_to_markdown,
    list_available_personas,
    validate_and_sanitize_reply,
)
from robloxbot.engines.decision.adapters import build_decision_engine
from robloxbot.engines.decision.benchmark import (
    run_decision_benchmark,
    simulate_fast_path_savings,
)
from robloxbot.engines.response.router import ResponseEngine
from robloxbot.engines.voice.audio_io import (
    AudioDeviceInfo,
    PushToTalkRecorder,
    default_audio_indices,
    list_audio_devices,
    play_wav,
    wav_peak_rms,
)
from robloxbot.engines.voice.cli import text_similarity
from robloxbot.engines.voice.stt_whisper import FasterWhisperSTTProvider
from robloxbot.engines.voice.tts_piper import PiperTTSProvider

# Paleta amadeirada Freijó (combinando com index.html)
PALETTE = {
    "bg": "#f6f0e7",
    "surface": "#fbf7f1",
    "surface_alt": "#efe6d8",
    "border": "#d7c3aa",
    "text": "#2b1e14",
    "muted": "#674e3a",
    "accent": "#8a532a",
    "accent_hover": "#6e3f1d",
    "accent_fg": "#fbf7f1",
    "moss": "#4d6340",
    "moss_bg": "#e2e9dc",
    "clay": "#9e4736",
    "clay_bg": "#f2dfd9",
}


class RobloxBotTesterApp:
    """Janela desktop leve que agrega testadores visuais de cada fase concluída."""

    def __init__(self, root: tk.Tk, *, autoload_devices: bool = True) -> None:
        self.root = root
        self.root.title(f"Roblox Autonomous Bot — Testador Visual v{__version__}")
        self.root.geometry("920x660")
        self.root.minsize(780, 560)
        self.root.configure(bg=PALETTE["bg"])

        self.project_root = resolve_project_root()
        self.settings = load_settings()
        self.tmp_dir = self.project_root / "tmp_audio"
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._busy = False
        self._recorder = PushToTalkRecorder()
        self._tts = PiperTTSProvider(voice_name=self.settings.voice.tts.voice)
        self._stt = FasterWhisperSTTProvider(
            model_size=self.settings.voice.stt.model_size,
            device=self.settings.voice.stt.device,
        )
        self._response = ResponseEngine(self.settings)
        self._bridge_state = NpcBridgeState()
        self._bridge_server = BackgroundBridgeServer(
            host=self.settings.bridge.host,
            port=self.settings.bridge.port,
            state=self._bridge_state,
            response_engine=self._response,
        )
        # Se Colab estiver ligado no .env e não houver chave Gemini, pré-seleciona Colab!
        if (
            self.settings.cloud.enabled
            and self.settings.cloud.worker_url
            and not self.settings.has_gemini_api_key()
        ):
            self._response.set_provider("colab")
        self._chat_ptt_active = False
        self._input_devices: list[AudioDeviceInfo] = []
        self._output_devices: list[AudioDeviceInfo] = []
        self._last_wav: Path | None = None
        self._last_diag: dict[str, Any] | None = None
        self._persona_entries: list[PersonaEntry] = []
        self._obs_personas_dir: Path | None = (
            Path(self.settings.app.obsidian_personas_dir.strip())
            if self.settings.app.obsidian_personas_dir.strip()
            else None
        )

        self._configure_styles()
        self._build_layout()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if autoload_devices:
            self.refresh_devices()
        self._poll_events()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure("TFrame", background=PALETTE["bg"])
        style.configure("Card.TFrame", background=PALETTE["surface"], relief="solid", borderwidth=1)
        style.configure("Alt.TFrame", background=PALETTE["surface_alt"])
        style.configure(
            "TLabel",
            background=PALETTE["bg"],
            foreground=PALETTE["text"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Card.TLabel",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Muted.TLabel",
            background=PALETTE["surface"],
            foreground=PALETTE["muted"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "Title.TLabel",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            font=("Georgia", 15, "bold"),
        )
        style.configure(
            "Section.TLabel",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            font=("Georgia", 11, "bold"),
        )
        style.configure(
            "Primary.TButton",
            background=PALETTE["accent"],
            foreground=PALETTE["accent_fg"],
            font=("Segoe UI", 10, "bold"),
            padding=(14, 8),
            borderwidth=0,
        )
        style.map(
            "Primary.TButton",
            background=[("active", PALETTE["accent_hover"]), ("disabled", PALETTE["border"])],
        )
        style.configure(
            "Record.TButton",
            background=PALETTE["clay"],
            foreground=PALETTE["accent_fg"],
            font=("Segoe UI", 11, "bold"),
            padding=(18, 12),
            borderwidth=0,
        )
        style.map(
            "Record.TButton",
            background=[("active", "#803628"), ("disabled", PALETTE["border"])],
        )
        style.configure(
            "Soft.TButton",
            background=PALETTE["surface_alt"],
            foreground=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            padding=(10, 6),
        )
        style.map("Soft.TButton", background=[("active", PALETTE["border"])])
        style.configure(
            "TNotebook",
            background=PALETTE["bg"],
            borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            background=PALETTE["surface_alt"],
            foreground=PALETTE["muted"],
            font=("Segoe UI", 10, "bold"),
            padding=(14, 7),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", PALETTE["accent"])],
            foreground=[("selected", PALETTE["accent_fg"])],
        )
        style.configure(
            "Card.TCheckbutton",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            font=("Segoe UI", 9),
        )

    def _build_layout(self) -> None:
        container = ttk.Frame(self.root, padding=14)
        container.pack(fill="both", expand=True)

        # ---- Cabeçalho ----
        header = ttk.Frame(container, style="Card.TFrame", padding=14)
        header.pack(fill="x", pady=(0, 10))

        left = ttk.Frame(header, style="Card.TFrame")
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="Roblox Autonomous Bot — Testador Visual", style="Title.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            left,
            text=(
                f"v{__version__} · Custo Extra: ${self.settings.budget.daily_usd_cap:.2f} "
                f"· STT: {self.settings.voice.stt.model_size} "
                f"· TTS: {self.settings.voice.tts.voice}"
            ),
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        self.status_var = tk.StringVar(value="Pronto")
        self.status_badge = tk.Label(
            header,
            textvariable=self.status_var,
            bg=PALETTE["moss_bg"],
            fg=PALETTE["moss"],
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=5,
            relief="flat",
        )
        self.status_badge.pack(side="right", padx=(10, 0))

        # ---- Barra global de Áudio (Entrada + Saída visível em todas as abas) ----
        audio_bar = ttk.Frame(container, style="Card.TFrame", padding=(12, 8))
        audio_bar.pack(fill="x", pady=(0, 8))
        ttk.Label(audio_bar, text="Mic:", style="Card.TLabel").pack(side="left")
        self.mic_var = tk.StringVar()
        self.mic_combo = ttk.Combobox(
            audio_bar, textvariable=self.mic_var, state="readonly", width=34
        )
        self.mic_combo.pack(side="left", padx=(6, 12), fill="x", expand=True)

        ttk.Label(audio_bar, text="Saída:", style="Card.TLabel").pack(side="left")
        self.out_var = tk.StringVar()
        self.out_combo = ttk.Combobox(
            audio_bar, textvariable=self.out_var, state="readonly", width=34
        )
        self.out_combo.pack(side="left", padx=(6, 8), fill="x", expand=True)
        ttk.Button(
            audio_bar, text="↻", style="Soft.TButton", width=3, command=self.refresh_devices
        ).pack(side="left")

        # ---- Abas ----
        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill="both", expand=True)

        self.chat_tab = ttk.Frame(self.notebook, padding=6)
        self.decision_tab = ttk.Frame(self.notebook, padding=6)
        self.behavior_tab = ttk.Frame(self.notebook, padding=6)
        self.roblox_tab = ttk.Frame(self.notebook, padding=6)
        self.voice_tab = ttk.Frame(self.notebook, padding=6)
        self.diag_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.chat_tab, text="Conversa Dinâmica (Fase 3)")
        self.notebook.add(self.decision_tab, text="Decisão Rápida (Fase 4)")
        self.notebook.add(self.behavior_tab, text="Personalidade (Fase 5)")
        self.notebook.add(self.roblox_tab, text="Roblox Studio (Fase 6)")
        self.notebook.add(self.voice_tab, text="Voz Local (Fase 2)")
        self.notebook.add(self.diag_tab, text="Diagnóstico & Segurança (Fase 1)")

        self._build_chat_tab()
        self._build_decision_tab()
        self._build_behavior_tab()
        self._build_roblox_tab()
        self._build_voice_tab()
        self._build_diag_tab()

        # ---- Rodapé ----
        footer = ttk.Frame(container, padding=(2, 8, 2, 0))
        footer.pack(fill="x")
        ttk.Button(
            footer,
            text="Abrir index.html (Documentação)",
            style="Soft.TButton",
            command=self._open_docs,
        ).pack(side="left")
        ttk.Button(
            footer,
            text="Abrir pasta tmp_audio",
            style="Soft.TButton",
            command=self._open_tmp_audio,
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            footer,
            text="100% local · zero terceiros · modelos fora do Git",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        ).pack(side="right")

    def _build_chat_tab(self) -> None:
        cfg_card = ttk.Frame(self.chat_tab, style="Card.TFrame", padding=12)
        cfg_card.pack(fill="x", pady=(4, 8))
        ttk.Label(
            cfg_card,
            text="Provedor LLM (Streaming frase-a-frase -> Piper TTFA)",
            style="Section.TLabel",
        ).pack(anchor="w")

        row = ttk.Frame(cfg_card, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 4))
        ttk.Label(row, text="Provedor:", style="Card.TLabel").pack(side="left")
        self.chat_provider_var = tk.StringVar(value=self._response.provider.provider_name)
        prov_combo = ttk.Combobox(
            row,
            textvariable=self.chat_provider_var,
            values=["gemini", "colab", "local_stub"],
            state="readonly",
            width=12,
        )
        prov_combo.pack(side="left", padx=(6, 12))
        prov_combo.bind("<<ComboboxSelected>>", self._on_chat_provider_changed)

        self.chat_tts_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row,
            text="Falar (Piper)",
            variable=self.chat_tts_var,
            style="Card.TCheckbutton",
        ).pack(side="left")

        self.chat_fast_path_var = tk.BooleanVar(value=bool(self._response.enable_fast_path))
        ttk.Checkbutton(
            row,
            text="Fast-path System 1 (<1 ms)",
            variable=self.chat_fast_path_var,
            command=self._on_fast_path_toggled,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(10, 0))

        self.chat_turns_var = tk.StringVar(
            value=f"Memória: 0 / {self.settings.response.short_memory_turns} turnos"
        )
        ttk.Label(row, textvariable=self.chat_turns_var, style="Muted.TLabel").pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(
            row, text="Limpar Memória", style="Soft.TButton", command=self._clear_chat_memory
        ).pack(side="right")

        key_status = "presente" if self.settings.has_gemini_api_key() else "ausente (.env)"
        cloud_status = "ON" if self.settings.cloud.enabled else "OFF"
        ttk.Label(
            cfg_card,
            text=(
                f"GEMINI_KEY: {key_status} · Modelo: {self.settings.response.model} "
                f"· Colab (Llama 3.2 3B): {cloud_status} · Fallback automático: local_stub"
            ),
            style="Muted.TLabel",
        ).pack(anchor="w")

        # Área da conversa
        conv_card = ttk.Frame(self.chat_tab, style="Card.TFrame", padding=12)
        conv_card.pack(fill="both", expand=True, pady=(0, 8))
        self.chat_box = scrolledtext.ScrolledText(
            conv_card,
            height=13,
            bg="#231912",
            fg="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.chat_box.pack(fill="both", expand=True)
        self.chat_box.insert(
            "end",
            "Pronto! Digite abaixo ou use 'Falar (PTT)' para conversar em streaming.\n"
            "Sem GEMINI_API_KEY ou Colab ligado, ocorre fallback seguro para local_stub.\n\n",
        )

        # Barra de envio
        in_card = ttk.Frame(self.chat_tab, style="Card.TFrame", padding=10)
        in_card.pack(fill="x")
        self.chat_input_var = tk.StringVar()
        self.chat_entry = ttk.Entry(
            in_card, textvariable=self.chat_input_var, font=("Segoe UI", 10)
        )
        self.chat_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.chat_entry.bind("<Return>", lambda _e: self._send_chat_text())

        self.btn_chat_send = ttk.Button(
            in_card,
            text="Enviar",
            style="Primary.TButton",
            command=self._send_chat_text,
        )
        self.btn_chat_send.pack(side="left", padx=(0, 6))
        self.btn_chat_ptt = ttk.Button(
            in_card,
            text="● Falar (PTT)",
            style="Record.TButton",
            command=self._toggle_chat_ptt,
        )
        self.btn_chat_ptt.pack(side="left")

        self.chat_metrics_var = tk.StringVar(
            value="Métricas: aguardando primeira mensagem..."
        )
        ttk.Label(
            self.chat_tab,
            textvariable=self.chat_metrics_var,
            style="TLabel",
            font=("Consolas", 9),
        ).pack(anchor="w", pady=(6, 0))

    def _on_chat_provider_changed(self, _event: Any = None) -> None:
        prov = self.chat_provider_var.get()
        self._response.set_provider(prov)
        self.chat_box.insert("end", f"[sistema] Provedor alterado para: {prov}\n")
        self.chat_box.see("end")

    def _on_fast_path_toggled(self) -> None:
        enabled = bool(self.chat_fast_path_var.get())
        self._response.enable_fast_path = enabled
        state = "ON (atalho < 1 ms ativo)" if enabled else "OFF (tudo vai ao LLM)"
        self.chat_box.insert("end", f"[sistema] Fast-path System 1: {state}\n")
        self.chat_box.see("end")

    def _clear_chat_memory(self) -> None:
        self._response.memory.clear()
        self.chat_turns_var.set(
            f"Memória: 0 / {self.settings.response.short_memory_turns} turnos"
        )
        self.chat_box.insert("end", "[sistema] Memória curta limpa.\n")
        self.chat_box.see("end")

    def _send_chat_text(self) -> None:
        if self._busy or self._recorder.is_recording:
            return
        text = self.chat_input_var.get().strip()
        if not text:
            return
        self.chat_input_var.set("")
        self._run_chat_pipeline(text, stt_ms=0.0)

    def _toggle_chat_ptt(self) -> None:
        if self._recorder.is_recording and self._chat_ptt_active:
            wav_in = self.tmp_dir / "gui_chat_ptt.wav"
            try:
                self._recorder.stop(wav_in)
            except Exception as exc:
                self._chat_ptt_active = False
                self.btn_chat_ptt.configure(text="● Falar (PTT)")
                self._set_busy(False)
                self._set_status("Erro de áudio", "err")
                self._events.put(("chat_line", f"[erro] {exc}\n"))
                return

            self._chat_ptt_active = False
            self.btn_chat_ptt.configure(text="● Falar (PTT)")
            self._set_busy(True)
            self._set_status("Transcrevendo...", "busy")

            def worker() -> None:
                try:
                    peak, rms = wav_peak_rms(wav_in)
                    if peak < 50:
                        self._events.put(
                            (
                                "chat_line",
                                f"[aviso mic] Áudio silencioso (peak={peak}, rms={rms}). "
                                "Troque o seletor 'Mic' no topo da janela!\n",
                            )
                        )
                        self._events.put(("done", "Mic mudo"))
                        return
                    trans = self._stt.transcribe(wav_in, language="pt")
                    if not trans.text.strip():
                        self._events.put(("chat_line", "[sistema] Nenhuma fala detectada.\n"))
                        self._events.put(("done", "Pronto"))
                        return
                    self._events.put(("chat_run", (trans.text, trans.latency_ms)))
                except Exception as exc:
                    self._events.put(("error", f"Falha STT no chat: {exc}"))

            threading.Thread(target=worker, daemon=True).start()
            return

        if self._busy or self._recorder.is_recording:
            return
        try:
            self._recorder = PushToTalkRecorder(device=self._selected_mic_index())
            self._recorder.start()
            self._chat_ptt_active = True
            self.btn_chat_ptt.configure(text="■ Parar")
            self.btn_chat_send.configure(state="disabled")
            self._set_status("Gravando (Chat)...", "rec")
        except Exception as exc:
            self._set_status("Erro de mic", "err")
            self.chat_box.insert("end", f"[erro mic] {exc}\n")

    def _run_chat_pipeline(self, user_text: str, *, stt_ms: float) -> None:
        self._set_busy(True)
        self._set_status("Respondendo...", "busy")
        self.chat_box.insert("end", f"Você: {user_text}\nBot: ")
        self.chat_box.see("end")
        speak = self.chat_tts_var.get()

        def worker() -> None:
            tts_q: queue.Queue[str | None] = queue.Queue()
            first_ttfa: list[float] = []
            tts_errors: list[str] = []
            out_dev = self._selected_output_index()

            def tts_worker() -> None:
                while True:
                    sent = tts_q.get()
                    if sent is None:
                        return
                    if not speak:
                        continue
                    try:
                        sr = self._tts.stream_play(sent, device=out_dev)
                        if not first_ttfa:
                            first_ttfa.append(sr.ttfa_ms)
                    except Exception as exc:
                        tts_errors.append(str(exc))
                        self._events.put(("chat_line", f"\n[erro TTS] {exc}\n"))

            speaker_thread = threading.Thread(target=tts_worker, daemon=True)
            speaker_thread.start()

            def on_delta(chunk: str) -> None:
                self._events.put(("chat_delta", chunk))

            def on_sentence(sentence: str) -> None:
                if speak:
                    tts_q.put(sentence)

            def on_decision(dec: Any) -> None:
                self._events.put(
                    (
                        "chat_line",
                        f"[decisão: {dec.intent} | {dec.emotion} | rota={dec.route} "
                        f"| {dec.latency_ms:.2f} ms] ",
                    )
                )

            try:
                res = self._response.respond_stream(
                    user_text,
                    on_delta=on_delta,
                    on_sentence=on_sentence,
                    on_decision=on_decision,
                )
                tts_q.put(None)
                speaker_thread.join(timeout=60)
                if res.route == "ignore" and not res.text:
                    self._events.put(("chat_line", "(ignorado pelo System 1)\n\n"))
                else:
                    self._events.put(("chat_line", "\n"))
                if res.used_fallback:
                    self._events.put(
                        ("chat_line", f"  ↳ fallback ativo ({res.fallback_reason})\n")
                    )
                self._events.put(("chat_line", "\n"))
                if first_ttfa:
                    ttfa_str = f"{first_ttfa[0]:.0f} ms"
                elif tts_errors:
                    ttfa_str = "erro"
                else:
                    ttfa_str = "off"
                self._events.put(
                    (
                        "chat_metrics",
                        f"Métricas [{self._response.persona.name} | {res.provider}/{res.model} "
                        f"| rota={res.route}]: "
                        f"STT={stt_ms:.0f} ms | Dec={res.decision_ms:.2f} ms | "
                        f"TTFT={res.ttft_ms:.0f} ms | TTS TTFA={ttfa_str} | "
                        f"Total={res.latency_ms:.0f} ms | tok={res.tokens_in}->{res.tokens_out} | "
                        f"${res.estimated_usd:.4f}",
                    )
                )
                if res.guardrail_violations:
                    self._events.put(
                        (
                            "chat_line",
                            f"  ↳ guardrail corrigiu: {', '.join(res.guardrail_violations)}\n",
                        )
                    )
                if self.bridge_sync_var.get() and res.text.strip():
                    mood = res.reaction_state.mood if res.reaction_state else "idle"
                    self._bridge_state.enqueue_speech(res.text, emotion=mood)
                self._events.put(("behavior_refresh", None))
                self._events.put(
                    (
                        "chat_turns",
                        f"Memória: {self._response.memory.turns} / "
                        f"{self.settings.response.short_memory_turns} turnos",
                    )
                )
                self._events.put(("done", "Pronto"))
            except Exception as exc:
                tts_q.put(None)
                self._events.put(("chat_line", f"\n[erro] {exc}\n"))
                self._events.put(("error", f"Falha no chat: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _build_decision_tab(self) -> None:
        ctrl = ttk.Frame(self.decision_tab, style="Card.TFrame", padding=12)
        ctrl.pack(fill="x", pady=(4, 8))
        ttk.Label(
            ctrl,
            text="Classificador System 1 (CPU, 0 VRAM) & Cache de Respostas Rápidas",
            style="Section.TLabel",
        ).pack(anchor="w")

        row = ttk.Frame(ctrl, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 6))
        ttk.Label(row, text="Motor:", style="Card.TLabel").pack(side="left")
        self.dec_engine_var = tk.StringVar(value=self.settings.decision.provider)
        eng_combo = ttk.Combobox(
            row,
            textvariable=self.dec_engine_var,
            values=["rule", "laya", "gliner", "gemini_decision"],
            state="readonly",
            width=16,
        )
        eng_combo.pack(side="left", padx=(6, 12))

        ttk.Button(
            row,
            text="Rodar Benchmark PT-BR (36 frases)",
            style="Soft.TButton",
            command=self._run_decision_bench,
        ).pack(side="left")
        ttk.Button(
            row,
            text="Limpar Cache Dinâmico",
            style="Soft.TButton",
            command=self._clear_dynamic_cache,
        ).pack(side="right")

        in_row = ttk.Frame(ctrl, style="Card.TFrame")
        in_row.pack(fill="x", pady=(4, 0))
        self.dec_input_var = tk.StringVar(value="Oi, me explica como funciona um script em Luau?")
        dec_entry = ttk.Entry(in_row, textvariable=self.dec_input_var, font=("Segoe UI", 10))
        dec_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        dec_entry.bind("<Return>", lambda _e: self._classify_decision_phrase())
        ttk.Button(
            in_row,
            text="Classificar Frase",
            style="Primary.TButton",
            command=self._classify_decision_phrase,
        ).pack(side="left")

        result_card = ttk.Frame(self.decision_tab, style="Card.TFrame", padding=12)
        result_card.pack(fill="x", pady=(0, 8))
        self.dec_summary_var = tk.StringVar(
            value="Intenção: — | Emoção: — | Gesto: — | Rota: — | Confiança: — | Latência: —"
        )
        ttk.Label(
            result_card,
            textvariable=self.dec_summary_var,
            style="Card.TLabel",
            font=("Consolas", 10, "bold"),
        ).pack(anchor="w")
        self.dec_reply_var = tk.StringVar(value="Resposta rápida: —")
        ttk.Label(
            result_card,
            textvariable=self.dec_reply_var,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        log_card = ttk.Frame(self.decision_tab, style="Card.TFrame", padding=12)
        log_card.pack(fill="both", expand=True)
        ttk.Label(
            log_card, text="Histórico & Resultados do Benchmark PT-BR", style="Section.TLabel"
        ).pack(anchor="w")
        self.dec_box = scrolledtext.ScrolledText(
            log_card,
            bg="#231912",
            fg="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.dec_box.pack(fill="both", expand=True, pady=(8, 0))
        self.dec_box.insert(
            "end",
            "Teste frases curtas ('Oi!', 'Valeu demais!') vs armadilhas "
            "('Oi, me explica como funciona um script em Luau?') para ver o roteamento.\n"
            "Motores 'laya'/'gliner'/'gemini_decision' são adaptadores opcionais "
            "(nenhum peso é baixado sem sua ordem).\n\n",
        )

    def _classify_decision_phrase(self) -> None:
        text = self.dec_input_var.get().strip()
        if not text:
            return
        eng_name = self.dec_engine_var.get()
        try:
            engine = build_decision_engine(eng_name, self.settings)
            dec = engine.classify(text)
            qr = self._response.quick_reply_cache.lookup_quick_reply(
                dec
            ) or self._response.quick_reply_cache.lookup_dynamic(text)
            self.dec_summary_var.set(
                f"Intenção: {dec.intent} | Emoção: {dec.emotion} | Gesto: {dec.gesture} | "
                f"Rota: {dec.route} | Conf: {dec.confidence:.2f} | {dec.latency_ms:.3f} ms"
            )
            if qr:
                self.dec_reply_var.set(f"Resposta rápida ({qr.source}): {qr.text}")
            elif dec.route == "ignore":
                self.dec_reply_var.set("Resposta rápida: (silêncio / ruído ignorado)")
            else:
                self.dec_reply_var.set(
                    "Resposta rápida: nenhuma — será enviado ao LLM (emoção já antecipada!)."
                )
            self.dec_box.insert(
                "end",
                f"[{dec.engine}] '{text}' -> {dec.intent} ({dec.emotion}/{dec.gesture}) "
                f"rota={dec.route} conf={dec.confidence:.2f} {dec.latency_ms:.3f} ms\n",
            )
            self.dec_box.see("end")
        except Exception as exc:
            self.dec_summary_var.set(f"Indisponível: {eng_name}")
            self.dec_reply_var.set(str(exc))
            self.dec_box.insert("end", f"[aviso {eng_name}] {exc}\n")
            self.dec_box.see("end")

    def _run_decision_bench(self) -> None:
        eng_name = self.dec_engine_var.get()
        try:
            engine = build_decision_engine(eng_name, self.settings)
            bench = run_decision_benchmark(engine, iterations=5)
            savings = simulate_fast_path_savings(
                llm_ttft_ms=308.85,
                llm_total_ms=789.64,
                stt_ms=191.39,
                tts_ttfa_ms=46.8,
            )
            self.dec_box.insert(
                "end",
                f"\n=== BENCHMARK PT-BR ({bench['engine']} / {bench['device']}) ===\n"
                f"Amostras: {bench['samples']} | Intent Acc: {bench['intent_accuracy_pct']}% | "
                f"Rota Acc: {bench['route_accuracy_pct']}% | "
                f"Emoção Acc: {bench['emotion_accuracy_pct']}% | "
                f"Armadilhas: {bench['trap_route_accuracy_pct']}%\n"
                f"Latência p50={bench['p50_ms']:.4f} ms | p95={bench['p95_ms']:.4f} ms | "
                f"RAM delta={bench['ram_delta_kb']:.1f} KB\n"
                f"Economia sessão 12 turnos (ref Colab T4): LLM "
                f"{savings['llm_calls_before']}->{savings['llm_calls_after']} "
                f"(-{savings['llm_bypass_pct']}%) | média "
                f"{savings['before_mean_total_ms']:.0f}->{savings['after_mean_total_ms']:.0f} ms "
                f"({savings['speedup_x']}x)\n\n",
            )
            self.dec_box.see("end")
        except Exception as exc:
            self.dec_box.insert("end", f"[aviso benchmark {eng_name}] {exc}\n")
            self.dec_box.see("end")

    def _clear_dynamic_cache(self) -> None:
        count = self._response.quick_reply_cache.dynamic_size
        self._response.quick_reply_cache.clear_dynamic()
        self.dec_box.insert("end", f"[cache] {count} entrada(s) dinâmica(s) limpa(s).\n")
        self.dec_box.see("end")

    def _build_behavior_tab(self) -> None:
        p_card = ttk.Frame(self.behavior_tab, style="Card.TFrame", padding=12)
        p_card.pack(fill="x", pady=(4, 8))
        ttk.Label(
            p_card,
            text="Persona Consistente (YAML do Repo ou Notas .md do Obsidian)",
            style="Section.TLabel",
        ).pack(anchor="w")

        row = ttk.Frame(p_card, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 6))
        ttk.Label(row, text="Persona:", style="Card.TLabel").pack(side="left")
        self.persona_var = tk.StringVar()
        self.persona_combo = ttk.Combobox(
            row, textvariable=self.persona_var, state="readonly", width=36
        )
        self.persona_combo.pack(side="left", padx=(6, 8), fill="x", expand=True)
        ttk.Button(
            row, text="Aplicar Persona", style="Primary.TButton", command=self._apply_persona
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            row, text="Recarregar", style="Soft.TButton", command=self._refresh_personas
        ).pack(side="left")

        btn_row = ttk.Frame(p_card, style="Card.TFrame")
        btn_row.pack(fill="x", pady=(2, 4))
        ttk.Button(
            btn_row,
            text="Abrir Arquivo da Persona",
            style="Soft.TButton",
            command=self._open_selected_persona_file,
        ).pack(side="left")
        ttk.Button(
            btn_row,
            text="Abrir Pasta Obsidian",
            style="Soft.TButton",
            command=self._open_obsidian_folder,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            btn_row,
            text="Copiar para Obsidian (.md)",
            style="Soft.TButton",
            command=self._export_persona_to_obsidian,
        ).pack(side="left", padx=(6, 0))

        self.persona_info_var = tk.StringVar(value="")
        ttk.Label(p_card, textvariable=self.persona_info_var, style="Muted.TLabel").pack(
            anchor="w", pady=(4, 0)
        )

        # Estado emocional (consistência de tom em texto, sem gestos/rigs complexos)
        r_card = ttk.Frame(self.behavior_tab, style="Card.TFrame", padding=12)
        r_card.pack(fill="x", pady=(0, 8))
        ttk.Label(
            r_card,
            text="Estado Emocional & Cooldown (tom em texto — NPC no máximo anda)",
            style="Section.TLabel",
        ).pack(anchor="w")
        self.react_state_var = tk.StringVar(value="Humor: idle | Intensidade: 0.00 | Cooldown: 0s")
        ttk.Label(
            r_card,
            textvariable=self.react_state_var,
            style="Card.TLabel",
            font=("Consolas", 10, "bold"),
        ).pack(anchor="w", pady=(6, 6))

        trig_row = ttk.Frame(r_card, style="Card.TFrame")
        trig_row.pack(fill="x")
        for label, mood, intent in [
            ("Elogio (happy)", "happy", "compliment"),
            ("Provocação (annoyed)", "annoyed", "insult_tease"),
            ("Susto (surprised)", "surprised", "surprise_react"),
            ("Pergunta (thinking)", "thinking", "question_open"),
        ]:
            ttk.Button(
                trig_row,
                text=label,
                style="Soft.TButton",
                command=lambda m=mood, i=intent: self._trigger_mood(m, i),
            ).pack(side="left", padx=(0, 6))
        ttk.Button(
            trig_row,
            text="Avançar +20s (Decay)",
            style="Soft.TButton",
            command=self._simulate_decay,
        ).pack(side="right")

        # Guardrail de consistência pré-TTS
        g_card = ttk.Frame(self.behavior_tab, style="Card.TFrame", padding=12)
        g_card.pack(fill="both", expand=True)
        ttk.Label(
            g_card,
            text="Testador do Guardrail de Consistência (pré-TTS / anti-quebra)",
            style="Section.TLabel",
        ).pack(anchor="w")
        g_in = ttk.Frame(g_card, style="Card.TFrame")
        g_in.pack(fill="x", pady=(6, 6))
        self.guard_input_var = tk.StringVar(
            value="**Como uma IA**, acho ótimo! Veja [link](https://x.com) 😄"
        )
        ttk.Entry(g_in, textvariable=self.guard_input_var, font=("Segoe UI", 9)).pack(
            side="left", fill="x", expand=True, padx=(0, 8)
        )
        ttk.Button(
            g_in,
            text="Validar / Corrigir",
            style="Primary.TButton",
            command=self._test_guardrail,
        ).pack(side="left")

        self.behavior_box = scrolledtext.ScrolledText(
            g_card,
            height=8,
            bg="#231912",
            fg="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.behavior_box.pack(fill="both", expand=True)

        self._refresh_personas()
        self._refresh_behavior_state()

    def _refresh_personas(self) -> None:
        repo_dir = self.project_root / "config" / "personas"
        self._persona_entries = list_available_personas(repo_dir, self._obs_personas_dir)
        labels = [e.label for e in self._persona_entries]
        self.persona_combo["values"] = labels
        if labels:
            current_id = self._response.persona.id
            match_idx = next(
                (i for i, e in enumerate(self._persona_entries) if e.id == current_id),
                0,
            )
            self.persona_combo.current(match_idx)
        p = self._response.persona
        obs_txt = (
            str(self._obs_personas_dir) if self._obs_personas_dir else "não configurado (.env)"
        )
        self.persona_info_var.set(
            f"Ativa: {p.name} ({p.id}) | temp={p.temperature} | max={p.max_sentences} frases / "
            f"{p.max_chars} chars | exemplos={len(p.examples)} | "
            f"proibidas={len(p.forbidden_phrases)} | Obsidian: {obs_txt}"
        )

    def _selected_persona_entry(self) -> PersonaEntry | None:
        idx = self.persona_combo.current()
        if 0 <= idx < len(self._persona_entries):
            return self._persona_entries[idx]
        return None

    def _apply_persona(self) -> None:
        entry = self._selected_persona_entry()
        if entry is None:
            return
        try:
            profile = self._response.set_persona(entry.path, clear_memory=True)
            self._refresh_personas()
            self._refresh_behavior_state()
            self.behavior_box.insert(
                "end",
                f"[persona] Aplicada: {profile.name} ({entry.source}) | "
                f"temp={profile.temperature} | exemplos={len(profile.examples)} | "
                "cache dinâmico e memória curta limpos.\n",
            )
            self.behavior_box.see("end")
            self.chat_box.insert(
                "end", f"[sistema] Persona alterada para: {profile.name} ({entry.source})\n"
            )
            self.chat_box.see("end")
        except Exception as exc:
            messagebox.showerror("Erro ao carregar persona", str(exc))

    def _open_selected_persona_file(self) -> None:
        entry = self._selected_persona_entry()
        target = entry.path if entry else self._response.persona_path
        if target and target.is_file():
            webbrowser.open(target.as_uri())

    def _open_obsidian_folder(self) -> None:
        if self._obs_personas_dir and self._obs_personas_dir.is_dir():
            webbrowser.open(self._obs_personas_dir.as_uri())
        else:
            messagebox.showinfo(
                "Obsidian",
                "Defina OBSIDIAN_PERSONAS_DIR no .env apontando para a pasta de personas do cofre.",
            )

    def _export_persona_to_obsidian(self) -> None:
        if not self._obs_personas_dir:
            messagebox.showinfo("Obsidian", "Defina OBSIDIAN_PERSONAS_DIR no .env primeiro.")
            return
        self._obs_personas_dir.mkdir(parents=True, exist_ok=True)
        p = self._response.persona
        out = self._obs_personas_dir / f"{p.name}.md"
        if out.exists():
            out = self._obs_personas_dir / f"{p.name}_copia.md"
        out.write_text(export_persona_to_markdown(p), encoding="utf-8")
        self._refresh_personas()
        self.behavior_box.insert("end", f"[obsidian] Exportado: {out}\n")
        self.behavior_box.see("end")

    def _refresh_behavior_state(self) -> None:
        st = self._response.reaction_engine.state
        cd = self._response.reaction_engine.cooldown_remaining_sec()
        self.react_state_var.set(
            f"Humor: {st.mood} | Intensidade: {st.intensity:.2f} | Cooldown: {cd:.1f}s"
        )

    def _trigger_mood(self, mood: str, intent: str) -> None:
        dec = DecisionResult(
            input_id="gui_sim",
            engine="manual",
            intent=intent,
            emotion=mood,  # type: ignore[arg-type]
            route="cache",
            confidence=0.92,
        )
        prev = self._response.reaction_engine.state.mood
        st = self._response.reaction_engine.update(dec)
        self._refresh_behavior_state()
        note = "bloqueado por cooldown" if st.mood == prev and mood != prev else "aplicado"
        self.behavior_box.insert("end", f"[humor] {prev} -> {st.mood} ({intent}, {note})\n")
        self.behavior_box.see("end")

    def _simulate_decay(self) -> None:
        re_eng = self._response.reaction_engine
        re_eng._state = re_eng._state.model_copy(
            update={
                "changed_at": datetime.now(UTC) - timedelta(seconds=re_eng.decay_after_sec + 1),
                "cooldown_until": None,
            }
        )
        self._refresh_behavior_state()
        self.behavior_box.insert(
            "end", f"[decay] Tempo avançado -> humor: {re_eng.state.mood}\n"
        )
        self.behavior_box.see("end")

    def _test_guardrail(self) -> None:
        raw = self.guard_input_var.get()
        rep = validate_and_sanitize_reply(raw, self._response.persona)
        self.behavior_box.insert(
            "end",
            f"[guardrail ok={rep.ok} reparado={rep.repaired}] violações={rep.violations}\n"
            f"  ANTES:  {raw}\n"
            f"  DEPOIS: {rep.text}\n\n",
        )
        self.behavior_box.see("end")

    def _build_roblox_tab(self) -> None:
        srv_card = ttk.Frame(self.roblox_tab, style="Card.TFrame", padding=12)
        srv_card.pack(fill="x", pady=(4, 8))
        ttk.Label(
            srv_card,
            text=(
                f"Ponte Local FastAPI ({self._bridge_server.base_url}) "
                "-> Roblox Studio (HttpService)"
            ),
            style="Section.TLabel",
        ).pack(anchor="w")

        row = ttk.Frame(srv_card, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 4))
        self.btn_bridge_toggle = ttk.Button(
            row,
            text="Iniciar Ponte (8787)",
            style="Primary.TButton",
            command=self._toggle_bridge,
        )
        self.btn_bridge_toggle.pack(side="left")

        self.bridge_sync_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row,
            text="Enviar falas do Chat p/ balão do NPC",
            variable=self.bridge_sync_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(12, 0))

        ttk.Button(
            row,
            text="Abrir pasta roblox/",
            style="Soft.TButton",
            command=self._open_roblox_folder,
        ).pack(side="right")

        self.bridge_status_var = tk.StringVar(
            value="Servidor: OFF | Studio: AGUARDANDO | Último seq: 0"
        )
        ttk.Label(
            srv_card,
            textvariable=self.bridge_status_var,
            style="Card.TLabel",
            font=("Consolas", 9, "bold"),
        ).pack(anchor="w", pady=(6, 0))

        # Balão de teste manual
        spk_card = ttk.Frame(self.roblox_tab, style="Card.TFrame", padding=12)
        spk_card.pack(fill="x", pady=(0, 8))
        ttk.Label(
            spk_card,
            text="Enviar Balão de Fala Manual (sem LLM)",
            style="Section.TLabel",
        ).pack(anchor="w")
        spk_row = ttk.Frame(spk_card, style="Card.TFrame")
        spk_row.pack(fill="x", pady=(6, 0))
        self.npc_bubble_var = tk.StringVar(value="E aí! Estou conectado direto do Python!")
        ttk.Entry(spk_row, textvariable=self.npc_bubble_var, font=("Segoe UI", 10)).pack(
            side="left", fill="x", expand=True, padx=(0, 8)
        )
        ttk.Button(
            spk_row,
            text="Enviar Balão",
            style="Primary.TButton",
            command=self._send_npc_bubble,
        ).pack(side="left")

        # Movimento simples opcional (no máximo andar)
        mv_card = ttk.Frame(self.roblox_tab, style="Card.TFrame", padding=12)
        mv_card.pack(fill="x", pady=(0, 8))
        ttk.Label(
            mv_card,
            text="Movimento Simples Opcional (no máximo andar via Humanoid:MoveTo)",
            style="Section.TLabel",
        ).pack(anchor="w")
        mv_row = ttk.Frame(mv_card, style="Card.TFrame")
        mv_row.pack(fill="x", pady=(8, 0))
        for label, action in [
            ("↑ Frente", "walk_front"),
            ("↓ Trás", "walk_back"),
            ("← Esquerda", "walk_left"),
            ("→ Direita", "walk_right"),
            ("■ Parar", "stop"),
            ("Passeio ON", "wander_on"),
            ("Passeio OFF", "wander_off"),
        ]:
            ttk.Button(
                mv_row,
                text=label,
                style="Soft.TButton",
                command=lambda a=action: self._send_npc_move(a),  # type: ignore[arg-type]
            ).pack(side="left", padx=(0, 6))

        guide_card = ttk.Frame(self.roblox_tab, style="Card.TFrame", padding=12)
        guide_card.pack(fill="both", expand=True)
        ttk.Label(
            guide_card, text="Guia Rápido & Log da Ponte", style="Section.TLabel"
        ).pack(anchor="w")
        self.roblox_box = scrolledtext.ScrolledText(
            guide_card,
            height=8,
            bg="#231912",
            fg="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.roblox_box.pack(fill="both", expand=True, pady=(6, 0))
        self.roblox_box.insert(
            "end",
            "Como conectar no Roblox Studio (100% oficial via HttpService):\n"
            "  1. Baseplate -> Game Settings -> Security -> Allow HTTP Requests=ON\n"
            "  2. Insira um Rig R15 (Avatar -> Rig Builder) e renomeie para 'BotNPC'\n"
            "  3. Cole roblox/src/NpcBridge.server.luau em ServerScriptService\n"
            "  4. Clique 'Iniciar Ponte (8787)' acima e aperte Play no Studio!\n\n",
        )

    def _on_close(self) -> None:
        self._bridge_server.stop()
        self.root.destroy()

    def _toggle_bridge(self) -> None:
        if self._bridge_server.is_running:
            self._bridge_server.stop()
            self.btn_bridge_toggle.configure(text="Iniciar Ponte (8787)")
            self.roblox_box.insert("end", "[ponte] Servidor parado.\n")
            self.roblox_box.see("end")
            self._refresh_bridge_status()
            return
        try:
            self._bridge_server.start()
            self.btn_bridge_toggle.configure(text="Parar Ponte (8787)")
            self.roblox_box.insert(
                "end", f"[ponte] Ativa em {self._bridge_server.base_url} (127.0.0.1)\n"
            )
            self.roblox_box.see("end")
            self._refresh_bridge_status()
        except Exception as exc:
            messagebox.showerror("Erro ao iniciar ponte", str(exc))

    def _send_npc_bubble(self) -> None:
        text = self.npc_bubble_var.get().strip()
        if not text:
            return
        pkt = self._bridge_state.enqueue_speech(
            text, emotion=self._response.reaction_engine.state.mood
        )
        self.roblox_box.insert(
            "end", f"[balão seq={pkt.seq}] '{pkt.speech_text}' ({pkt.duration_sec:.1f}s)\n"
        )
        self.roblox_box.see("end")
        self._refresh_bridge_status()

    def _send_npc_move(self, action: MoveAction) -> None:
        pkt = self._bridge_state.enqueue_move(action)
        self.roblox_box.insert("end", f"[andar seq={pkt.seq}] ação={action}\n")
        self.roblox_box.see("end")
        self._refresh_bridge_status()

    def _open_roblox_folder(self) -> None:
        folder = self.project_root / "roblox"
        if folder.is_dir():
            webbrowser.open(folder.as_uri())

    def _refresh_bridge_status(self) -> None:
        st = self._bridge_state.status()
        srv = "ON" if self._bridge_server.is_running else "OFF"
        studio = (
            f"CONECTADO (poll há {st['last_poll_age_sec']}s)"
            if st["studio_connected"]
            else "AGUARDANDO"
        )
        self.bridge_status_var.set(
            f"Servidor: {srv} | Studio: {studio} | "
            f"Último seq: {st['latest_seq']} | Fila: {st['queue_size']}"
        )

    def _build_voice_tab(self) -> None:
        # Card 1: Push-to-Talk (microfone real)
        ptt_card = ttk.Frame(self.voice_tab, style="Card.TFrame", padding=14)
        ptt_card.pack(fill="x", pady=(4, 10))
        ttk.Label(
            ptt_card,
            text="1. Push-to-Talk (Mic do topo -> Whisper STT -> Piper TTS na Saída do topo)",
            style="Section.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        row_btn = ttk.Frame(ptt_card, style="Card.TFrame")
        row_btn.pack(fill="x")
        self.ptt_btn = ttk.Button(
            row_btn,
            text="●  Começar Gravação (Push-to-Talk)",
            style="Record.TButton",
            command=self._toggle_ptt,
        )
        self.ptt_btn.pack(side="left")

        self.echo_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row_btn,
            text="Ecoar transcrição em voz (Piper TTS)",
            variable=self.echo_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(14, 0))

        row_perf = ttk.Frame(ptt_card, style="Card.TFrame")
        row_perf.pack(fill="x", pady=(10, 0))
        ttk.Label(row_perf, text="Modelo STT:", style="Card.TLabel").pack(side="left")
        self.model_var = tk.StringVar(value=self.settings.voice.stt.model_size)
        self.model_combo = ttk.Combobox(
            row_perf,
            textvariable=self.model_var,
            values=["tiny", "base", "small"],
            state="readonly",
            width=8,
        )
        self.model_combo.pack(side="left", padx=(6, 12))
        self.model_combo.bind("<<ComboboxSelected>>", self._on_stt_config_changed)

        ttk.Label(row_perf, text="Dispositivo:", style="Card.TLabel").pack(side="left")
        self.device_var = tk.StringVar(value=self.settings.voice.stt.device)
        self.device_combo = ttk.Combobox(
            row_perf,
            textvariable=self.device_var,
            values=["auto", "cuda", "cpu"],
            state="readonly",
            width=7,
        )
        self.device_combo.pack(side="left", padx=(6, 12))
        self.device_combo.bind("<<ComboboxSelected>>", self._on_stt_config_changed)

        self.stream_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row_perf,
            text="Streaming TTS em memória (menor TTFA)",
            variable=self.stream_var,
            style="Card.TCheckbutton",
        ).pack(side="left")

        self.btn_warmup = ttk.Button(
            row_perf,
            text="Aquecer Modelos",
            style="Soft.TButton",
            command=self._warmup_models,
        )
        self.btn_warmup.pack(side="right")

        # Card 2: TTS direto & Roundtrip
        tts_card = ttk.Frame(self.voice_tab, style="Card.TFrame", padding=14)
        tts_card.pack(fill="x", pady=(0, 10))
        ttk.Label(
            tts_card,
            text="2. Testar Voz Piper (TTS) ou Roundtrip Automático (TTS -> STT)",
            style="Section.TLabel",
        ).pack(anchor="w")

        self.text_var = tk.StringVar(value="Olá, tudo bem por aí? Eu sou o bot do Roblox!")
        entry = ttk.Entry(tts_card, textvariable=self.text_var, font=("Segoe UI", 10))
        entry.pack(fill="x", pady=(8, 10))

        actions = ttk.Frame(tts_card, style="Card.TFrame")
        actions.pack(fill="x")
        self.btn_speak = ttk.Button(
            actions,
            text="Falar Texto (Piper TTS)",
            style="Primary.TButton",
            command=self._run_tts_only,
        )
        self.btn_speak.pack(side="left")
        self.btn_roundtrip = ttk.Button(
            actions,
            text="Rodar Roundtrip (TTS -> STT)",
            style="Soft.TButton",
            command=self._run_roundtrip,
        )
        self.btn_roundtrip.pack(side="left", padx=(8, 0))
        self.btn_replay = ttk.Button(
            actions,
            text="Reproduzir Último Áudio",
            style="Soft.TButton",
            command=self._replay_last,
            state="disabled",
        )
        self.btn_replay.pack(side="left", padx=(8, 0))

        # Card 3: Log & Métricas ao vivo
        log_card = ttk.Frame(self.voice_tab, style="Card.TFrame", padding=12)
        log_card.pack(fill="both", expand=True)
        head = ttk.Frame(log_card, style="Card.TFrame")
        head.pack(fill="x")
        ttk.Label(head, text="Resultados & Métricas da Sessão", style="Section.TLabel").pack(
            side="left"
        )
        ttk.Button(head, text="Limpar", style="Soft.TButton", command=self._clear_log).pack(
            side="right"
        )
        self.log_box = scrolledtext.ScrolledText(
            log_card,
            height=9,
            bg="#231912",
            fg="#f0e4d4",
            insertbackground="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True, pady=(8, 0))
        self._append_log("Pronto! Use Push-to-Talk, Falar Texto ou Roundtrip para testar.")

    def _build_diag_tab(self) -> None:
        card = ttk.Frame(self.diag_tab, style="Card.TFrame", padding=14)
        card.pack(fill="both", expand=True, pady=4)

        top = ttk.Frame(card, style="Card.TFrame")
        top.pack(fill="x", pady=(0, 10))
        ttk.Label(
            top,
            text="Diagnóstico Local (Hardware, Git, Segurança & BudgetGuard)",
            style="Section.TLabel",
        ).pack(side="left")
        self.btn_diag = ttk.Button(
            top,
            text="Executar Diagnóstico",
            style="Primary.TButton",
            command=self._run_diagnostics,
        )
        self.btn_diag.pack(side="right")
        self.btn_copy_diag = ttk.Button(
            top,
            text="Copiar JSON",
            style="Soft.TButton",
            command=self._copy_diag_json,
            state="disabled",
        )
        self.btn_copy_diag.pack(side="right", padx=(0, 8))

        bench_bar = ttk.Frame(card, style="Card.TFrame")
        bench_bar.pack(fill="x", pady=(0, 10))
        self.bench_colab_var = tk.BooleanVar(value=bool(self.settings.cloud.enabled))
        ttk.Checkbutton(
            bench_bar,
            text="Incluir rede + Colab T4 ao vivo",
            variable=self.bench_colab_var,
            style="Card.TCheckbutton",
        ).pack(side="left")
        self.btn_bench = ttk.Button(
            bench_bar,
            text="Gerar Benchmark (HTML + JSON)",
            style="Primary.TButton",
            command=self._run_benchmark_report,
        )
        self.btn_bench.pack(side="right")
        self.btn_open_report = ttk.Button(
            bench_bar,
            text="Abrir Último Relatório",
            style="Soft.TButton",
            command=self._open_latest_report,
        )
        self.btn_open_report.pack(side="right", padx=(0, 8))

        self.diag_box = scrolledtext.ScrolledText(
            card,
            bg="#231912",
            fg="#f0e4d4",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
        )
        self.diag_box.pack(fill="both", expand=True)
        self.diag_box.insert(
            "end",
            "Clique em 'Executar Diagnóstico' para validar Python/.venv, GPU, disco, "
            "Roblox Studio, segurança do .gitignore e smoke test FinOps ($0.00).\n",
        )

    # ---------------- UTILITÁRIOS ----------------
    def _set_status(self, text: str, kind: str = "ok") -> None:
        self.status_var.set(text)
        if kind == "busy":
            self.status_badge.configure(bg="#ead9c5", fg=PALETTE["accent"])
        elif kind == "rec":
            self.status_badge.configure(bg=PALETTE["clay_bg"], fg=PALETTE["clay"])
        elif kind == "err":
            self.status_badge.configure(bg=PALETTE["clay_bg"], fg=PALETTE["clay"])
        else:
            self.status_badge.configure(bg=PALETTE["moss_bg"], fg=PALETTE["moss"])

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_speak.configure(state=state)
        self.btn_roundtrip.configure(state=state)
        self.btn_diag.configure(state=state)
        self.btn_bench.configure(state=state)
        self.btn_warmup.configure(state=state)
        self.btn_chat_send.configure(state=state)
        if not self._recorder.is_recording:
            self.ptt_btn.configure(state=state)
            self.btn_chat_ptt.configure(state=state)

    def _on_stt_config_changed(self, _event: Any = None) -> None:
        model = self.model_var.get()
        device = self.device_var.get()
        self._stt = FasterWhisperSTTProvider(model_size=model, device=device)
        self._append_log(f"Configuração STT alterada: model={model} | device={device}")

    def _warmup_models(self) -> None:
        self._set_busy(True)
        self._set_status("Aquecendo...", "busy")
        self._append_log(
            f"Pré-carregando Piper ({self.settings.voice.tts.voice}) e "
            f"Whisper ({self.model_var.get()}, {self.device_var.get()})..."
        )

        def worker() -> None:
            try:
                import numpy as np

                self._tts._ensure_loaded()
                model = self._stt._ensure_loaded()
                # Micro-inferência silenciosa aquece JIT do cuDNN antes da 1ª fala real.
                silent = np.zeros(16000 // 2, dtype=np.float32)
                segs, _ = model.transcribe(silent, language="pt", beam_size=1, vad_filter=False)
                list(segs)
                self._events.put(
                    (
                        "log",
                        f"Aquecido! Piper load={self._tts._load_ms:.0f} ms (cpu) | "
                        f"Whisper load={self._stt._load_ms:.0f} ms ({self._stt.active_device}, "
                        f"JIT pronto)",
                    )
                )
                self._events.put(("done", "Modelos prontos"))
            except Exception as exc:
                self._events.put(("error", f"Falha ao aquecer modelos: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _append_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_box.insert("end", f"[{ts}] {msg}\n")
        self.log_box.see("end")

    def _clear_log(self) -> None:
        self.log_box.delete("1.0", "end")

    def _open_docs(self) -> None:
        index_path = self.project_root / "index.html"
        if index_path.is_file():
            webbrowser.open(index_path.as_uri())
        else:
            messagebox.showwarning("Aviso", f"Arquivo não encontrado: {index_path}")

    def _open_tmp_audio(self) -> None:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        webbrowser.open(self.tmp_dir.as_uri())

    def refresh_devices(self) -> None:
        try:
            all_devs = list_audio_devices()
            def_in, def_out = default_audio_indices()

            self._input_devices = [d for d in all_devs if d.max_input_channels > 0]
            in_labels = [
                f"[{d.index}] {d.name} ({int(d.default_samplerate)} Hz)"
                for d in self._input_devices
            ]
            self.mic_combo["values"] = in_labels
            if in_labels and not self.mic_var.get():
                # Respeita o microfone padrão do Windows (corrige bug que travava em WO Mic).
                preferred_in = next(
                    (i for i, d in enumerate(self._input_devices) if d.index == def_in),
                    0,
                )
                self.mic_combo.current(preferred_in)

            self._output_devices = [d for d in all_devs if d.max_output_channels > 0]
            out_labels = [
                f"[{d.index}] {d.name} ({int(d.default_samplerate)} Hz)"
                for d in self._output_devices
            ]
            self.out_combo["values"] = out_labels
            if out_labels and not self.out_var.get():
                preferred_out = next(
                    (i for i, d in enumerate(self._output_devices) if d.index == def_out),
                    0,
                )
                self.out_combo.current(preferred_out)

            self._append_log(
                f"Áudio detectado: {len(self._input_devices)} mics "
                f"(padrão={def_in}), {len(self._output_devices)} saídas (padrão={def_out})."
            )
        except Exception as exc:
            self._append_log(f"Erro ao listar dispositivos de áudio: {exc}")

    def _selected_mic_index(self) -> int | None:
        idx = self.mic_combo.current()
        if 0 <= idx < len(self._input_devices):
            return self._input_devices[idx].index
        return None

    def _selected_output_index(self) -> int | None:
        idx = self.out_combo.current()
        if 0 <= idx < len(self._output_devices):
            return self._output_devices[idx].index
        return None

    # ---------------- AÇÕES DE VOZ ----------------
    def _toggle_ptt(self) -> None:
        if self._recorder.is_recording:
            self._stop_ptt_and_process()
            return
        if self._busy:
            return
        try:
            self._recorder = PushToTalkRecorder(device=self._selected_mic_index())
            self._recorder.start()
            self.ptt_btn.configure(text="■  Parar e Transcrever")
            self.btn_speak.configure(state="disabled")
            self.btn_roundtrip.configure(state="disabled")
            self._set_status("Gravando...", "rec")
            self._append_log("Gravação iniciada. Fale e clique em 'Parar e Transcrever'.")
        except Exception as exc:
            self._set_status("Erro de mic", "err")
            self._append_log(f"ERRO ao abrir microfone: {exc}")

    def _stop_ptt_and_process(self) -> None:
        wav_in = self.tmp_dir / "gui_ptt_input.wav"
        try:
            _, rec_dur = self._recorder.stop(wav_in)
        except Exception as exc:
            self.ptt_btn.configure(text="●  Começar Gravação (Push-to-Talk)")
            self._set_busy(False)
            self._set_status("Erro de áudio", "err")
            self._append_log(f"ERRO ao parar gravação: {exc}")
            return

        self.ptt_btn.configure(text="●  Começar Gravação (Push-to-Talk)")
        self._set_busy(True)
        self._set_status("Transcrevendo...", "busy")
        self._append_log(f"Áudio capturado ({rec_dur:.2f}s). Transcrevendo com Whisper...")
        echo = self.echo_var.get()
        wav_out = self.tmp_dir / "gui_ptt_echo.wav"
        out_dev = self._selected_output_index()

        def worker() -> None:
            try:
                peak, rms = wav_peak_rms(wav_in)
                if peak < 50:
                    self._events.put(
                        (
                            "log",
                            f"AVISO: Áudio silencioso (peak={peak}, rms={rms}). "
                            "Troque o seletor 'Mic' no topo da janela!",
                        )
                    )
                    self._events.put(("done", "Mic mudo"))
                    return
                trans = self._stt.transcribe(wav_in, language="pt")
                self._events.put(
                    (
                        "log",
                        f"Você disse ({trans.latency_ms:.0f} ms, {trans.device}, peak={peak}): "
                        f"{trans.text or '(silêncio)'}",
                    )
                )
                if echo and trans.text.strip():
                    reply = f"Você disse: {trans.text}"
                    if self.stream_var.get():
                        sr = self._tts.stream_play(reply, device=out_dev)
                        self._events.put(
                            (
                                "log",
                                f"Eco Stream TTS: TTFA={sr.ttfa_ms:.0f} ms | "
                                f"total={sr.total_ms:.0f} ms | chunks={sr.chunks}",
                            )
                        )
                    else:
                        synth = self._tts.synthesize(reply, output_path=wav_out)
                        self._events.put(("wav", synth.audio_path))
                        self._events.put(
                            (
                                "log",
                                f"Eco Piper TTS: {synth.latency_ms:.0f} ms | "
                                f"dur={synth.audio_duration_sec:.2f}s | RTF={synth.rtf:.3f}",
                            )
                        )
                        play_wav(synth.audio_path, device=out_dev)
                self._events.put(("done", "Pronto"))
            except Exception as exc:
                self._events.put(("error", f"Falha no PTT: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_tts_only(self) -> None:
        text = self.text_var.get().strip()
        if not text:
            messagebox.showinfo("Aviso", "Digite uma frase para o bot falar.")
            return
        self._set_busy(True)
        self._set_status("Sintetizando...", "busy")
        out = self.tmp_dir / "gui_tts.wav"
        out_dev = self._selected_output_index()

        def worker() -> None:
            try:
                if self.stream_var.get():
                    sr = self._tts.stream_play(text, device=out_dev)
                    self._events.put(
                        (
                            "log",
                            f"TTS STREAM ({sr.voice}, CPU): TTFA={sr.ttfa_ms:.1f} ms | "
                            f"total={sr.total_ms:.0f} ms | dur={sr.audio_duration_sec:.2f}s | "
                            f"chunks={sr.chunks} | load={sr.load_ms:.0f} ms",
                        )
                    )
                else:
                    synth = self._tts.synthesize(text, output_path=out)
                    self._events.put(("wav", synth.audio_path))
                    self._events.put(
                        (
                            "log",
                            f"TTS OK ({synth.voice}, CPU): synth={synth.latency_ms:.1f} ms | "
                            f"load={synth.load_ms:.0f} ms | dur={synth.audio_duration_sec:.2f}s | "
                            f"RTF={synth.rtf:.3f}",
                        )
                    )
                    play_wav(synth.audio_path, device=out_dev)
                self._events.put(("done", "Pronto"))
            except Exception as exc:
                self._events.put(("error", f"Falha no TTS: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_roundtrip(self) -> None:
        text = self.text_var.get().strip()
        if not text:
            messagebox.showinfo("Aviso", "Digite uma frase para o roundtrip TTS -> STT.")
            return
        self._set_busy(True)
        self._set_status("Roundtrip...", "busy")
        out = self.tmp_dir / "gui_roundtrip.wav"
        out_dev = self._selected_output_index()

        def worker() -> None:
            try:
                synth = self._tts.synthesize(text, output_path=out)
                self._events.put(("wav", synth.audio_path))
                trans = self._stt.transcribe(synth.audio_path, language="pt")
                sim = text_similarity(text, trans.text)
                self._events.put(
                    (
                        "log",
                        f"ROUNDTRIP {sim * 100:.1f}% | Original: '{text}' | "
                        f"Transcrito: '{trans.text}' | TTS={synth.latency_ms:.0f}ms "
                        f"(RTF {synth.rtf:.3f}) | STT={trans.latency_ms:.0f}ms ({trans.device})",
                    )
                )
                play_wav(synth.audio_path, device=out_dev)
                self._events.put(("done", "Pronto"))
            except Exception as exc:
                self._events.put(("error", f"Falha no Roundtrip: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _replay_last(self) -> None:
        if not self._last_wav or not self._last_wav.is_file():
            return
        wav = self._last_wav
        out_dev = self._selected_output_index()

        def worker() -> None:
            try:
                play_wav(wav, device=out_dev)
            except Exception as exc:
                self._events.put(("error", f"Erro ao reproduzir: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- AÇÕES DE DIAGNÓSTICO ----------------
    def _run_diagnostics(self) -> None:
        self._set_busy(True)
        self._set_status("Diagnosticando...", "busy")

        def worker() -> None:
            try:
                report = collect_diagnostics()
                self._events.put(("diag", report))
                self._events.put(("done", "Diagnóstico OK"))
            except Exception as exc:
                self._events.put(("error", f"Falha no diagnóstico: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_benchmark_report(self) -> None:
        self._set_busy(True)
        self._set_status("Benchmark...", "busy")
        inc_colab = self.bench_colab_var.get()

        def worker() -> None:
            try:
                report = run_full_benchmark(
                    include_voice=True,
                    include_colab=inc_colab,
                    include_gemini=self.settings.has_gemini_api_key(),
                    runs=3,
                )
                json_path, html_path = save_report(report)
                self._events.put(("diag", report))
                self._events.put(
                    (
                        "log",
                        f"Relatório gerado: {html_path.name} ({json_path.name})",
                    )
                )
                webbrowser.open(html_path.as_uri())
                self._events.put(("done", "Relatório pronto"))
            except Exception as exc:
                self._events.put(("error", f"Falha no benchmark: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _open_latest_report(self) -> None:
        latest = self.project_root / "reports" / "latest.html"
        if latest.is_file():
            webbrowser.open(latest.as_uri())
        else:
            messagebox.showinfo(
                "Aviso",
                "Nenhum relatório gerado ainda. Clique em 'Gerar Benchmark (HTML + JSON)'.",
            )

    def _copy_diag_json(self) -> None:
        if not self._last_diag:
            return
        raw = json.dumps(self._last_diag, indent=2, ensure_ascii=False)
        self.root.clipboard_clear()
        self.root.clipboard_append(raw)
        self._set_status("JSON copiado", "ok")

    # ---------------- LOOP DE EVENTOS ----------------
    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log(str(payload))
            elif kind == "chat_delta":
                self.chat_box.insert("end", str(payload))
                self.chat_box.see("end")
            elif kind == "chat_line":
                self.chat_box.insert("end", str(payload))
                self.chat_box.see("end")
            elif kind == "chat_metrics":
                self.chat_metrics_var.set(str(payload))
            elif kind == "chat_turns":
                self.chat_turns_var.set(str(payload))
            elif kind == "behavior_refresh":
                self._refresh_behavior_state()
            elif kind == "chat_run":
                txt, stt_ms = payload
                self._run_chat_pipeline(txt, stt_ms=stt_ms)
            elif kind == "wav":
                self._last_wav = Path(payload)
                self.btn_replay.configure(state="normal")
            elif kind == "diag":
                self._last_diag = payload
                self.btn_copy_diag.configure(state="normal")
                self.diag_box.delete("1.0", "end")
                self.diag_box.insert("end", json.dumps(payload, indent=2, ensure_ascii=False))
            elif kind == "error":
                self._append_log(f"ERRO: {payload}")
                self._set_busy(False)
                self._set_status("Erro", "err")
            elif kind == "done":
                self._set_busy(False)
                self._set_status(str(payload), "ok")
        self._refresh_bridge_status()
        self.root.after(80, self._poll_events)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Testador visual executável (tkinter).")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Inicializa a janela, valida widgets e fecha automaticamente.",
    )
    args = parser.parse_args(argv)

    root = tk.Tk()
    app = RobloxBotTesterApp(root, autoload_devices=not args.smoke_test)
    if args.smoke_test:
        root.update_idletasks()
        assert app.notebook.index("end") == 6
        root.destroy()
        print("GUI_SMOKE_OK")
        return 0
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
