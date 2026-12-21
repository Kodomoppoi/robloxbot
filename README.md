# Roblox Autonomous Bot

Bot autônomo modular para Roblox (NPC em experiência própria no **Roblox Studio**), construído passo a passo com checkpoints testáveis, **custo extra \$0,00** e **zero serviços de terceiros desnecessários** — usando apenas execução local, modelos open-weight e o ecossistema Google.

- **Repositório público:** https://github.com/Kodomoppoi/robloxbot
- **Documentação viva (humanos + I.A. + futuro portfólio):** abra [`index.html`](index.html) diretamente no navegador. Arquivo único, 100% offline, em tema amadeirado leve, contendo arquitetura, roadmap interativo, ADRs, painel de custos/hardware, checkpoints e manifesto JSON estruturado para I.A.

## Princípios do Projeto

- **Custo extra \$0,00:** local-first + free tier / créditos já inclusos na assinatura Google.
- **Zero terceiros desnecessários:** sem Jev pago, sem OpenAI, sem ElevenLabs e sem `edge-tts` no fluxo padrão.
- **Decisão rápida (`System 1`) local:** `RuleEngine` (< 1 ms) + benchmark PT-BR comparando `Laya` vs `GLiNER2.5-Decide` em CPU (preservando VRAM para o Roblox Studio).
- **Voz 100% local:** STT `faster-whisper` (Push-to-Talk) + TTS `piper-tts` em CPU (0 VRAM; `kokoro` como experimento futuro).
- **Interface desktop executável:** painel leve em `tkinter` com Push-to-Talk e hotkey global (empacotado em `.exe` via `PyInstaller` na Fase 8).
- **Evolução por checkpoints:** cada fase tem critério de teste, diagnóstico reproduzível, commit semântico e tag Git.

## Como Testar os Checkpoints (`v0.2.1-voice-gui`)

### Jeito visual (recomendado — duplo clique!)
Dê duplo clique em **`abrir_testador.bat`** na raiz do projeto (ou execute `.venv\Scripts\robloxbot-gui.exe`).
Abre a janela amadeirada com abas:
- **Voz Local (Fase 2):** seletor de microfone, Push-to-Talk, falar texto com Piper TTS, Roundtrip automático (`TTS -> STT`) e replay.
- **Diagnóstico & Segurança (Fase 1):** hardware, disco, Roblox Studio, segurança `.gitignore`, trava `$0.00` e botão **Copiar JSON**.

### Jeito CLI
```powershell
# 1. Instalar dependências (core + dev + voice)
.venv\Scripts\python.exe -m pip install -e ".[dev,voice]"

# 2. Lint, testes unitários e diagnóstico geral
.venv\Scripts\python.exe -m ruff check src tests
.venv\Scripts\python.exe -m pytest
.venv\Scripts\robloxbot-diag.exe
.venv\Scripts\robloxbot-gui.exe --smoke-test

# 3. Voz local: dispositivos, download da voz PT-BR e roundtrip TTS -> STT
.venv\Scripts\robloxbot-voice.exe devices
.venv\Scripts\robloxbot-voice.exe download --voice pt_BR-faber-medium
.venv\Scripts\robloxbot-voice.exe roundtrip "Olá, tudo bem por aí? Eu sou o bot do Roblox!" --play
```

### Métricas reais verificadas (`2026-12-20` — `v0.2.2-voice-fast`)
- `ruff check src tests` → **All checks passed**
- `pytest` → **29 passed**
- **Comparativo real PT-BR (`piper-tts` + `faster-whisper small`):**

| Métrica | Antes (CPU `int8` + WAV) | Depois (CUDA aquecido + Streaming) | Ganho |
| :--- | :--- | :--- | :--- |
| **STT (`small`)** | `2.020–2.064 ms` | **`164.3 ms`** *(após warmup JIT)* | **12,5× mais rápido** |
| **TTS 1º som (`TTFA`)** | `170–219 ms` (arquivo WAV) | **`46.8 ms`** (stream em memória) | **~4× mais rápido** |
| **Total local (`STT + TTFA`)** | `~2.230 ms` | **`~211 ms`** *(sem LLM)* | **~10,5× mais rápido** |
| **Similaridade PT-BR** | `100.0%` | **`100.0%`** (2/2) | Sem perda |
| **VRAM extra real (`nvidia-smi`)** | `0 MiB` | **`+680 MiB`** (`3489 → 4169 / 12288 MiB`) | `7.9 GB` livres |

- **Disco:** `pt_BR-faber-medium` (`60.3 MB`) + `whisper-small` (`463.7 MB`) + libs CUDA no `.venv` (`1.91 GB`); `E:` com **`65.5 GB`** livres.
- **Dica:** clique em **Aquecer Modelos** no `abrir_testador.bat` antes de testar para eliminar o JIT do cuDNN (`2088 ms` só na 1ª inferência) e já cair direto para **`~164 ms`**.

## Roadmap

| Fase | Tag | Escopo Principal | Status |
| :--- | :--- | :--- | :--- |
| 0 | `v0.0.1-docs` | Documentação viva (`index.html`), `.gitignore`, `.env.example`, GitHub público | Concluída |
| 1 | `v0.1.0-core` | `.venv`, `LICENSE` MIT, contratos `Pydantic`, `EventBus`, `BudgetGuard`, `robloxbot-diag`, `pytest` | Concluída |
| 2 | `v0.2.0-voice` | STT `faster-whisper` (Push-to-Talk) + TTS `piper-tts` (CPU) + `robloxbot-voice` | Concluída |
| 3 | `v0.3.0-response` | `LLMProvider` plugável (`Gemini` + fallback `Ollama`/stub) + memória curta | Próxima |
| 4 | `v0.4.0-decision` | `DecisionEngine` (`RuleEngine` + benchmark `Laya` vs `GLiNER` em PT-BR) | Planejada |
| 5 | `v0.5.0-behavior` | Personalidade (`persona.yaml`) + máquina de estados emocional e cooldowns | Planejada |
| 6 | `v0.6.0-roblox` | `FastAPI` local + scripts Luau (Baseplate + NPC R15) + GUI desktop | Planejada |
| 7 | `v0.7.0-cloud` | Worker opcional Google Colab para abater VRAM (OFF por padrão) | Planejada |
| 8 | `v1.0.0` | Executável `.exe` (`PyInstaller`) + métricas finais + portfólio | Planejada |

## Segurança (Repositório Público)

Nunca versione: `.env`, chaves de API, `*credentials*.json`, áudios (`tmp_audio/`, `*.wav`, `*.mp3`, `*.ogg`), logs (`logs/`, `*.jsonl`), pesos de modelos (`models/`, `*.onnx`, `*.gguf`, `*.bin`, `*.pt`), `.venv/` e builds/executáveis (`build/`, `dist/`, `*.exe`).

## Licença

[MIT](LICENSE) — Copyright (c) 2026 Kodomoppoi.
