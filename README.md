# Roblox Autonomous Bot

Bot autônomo modular para Roblox (NPC em experiência própria no **Roblox Studio**), construído passo a passo com checkpoints testáveis, **custo extra \$0,00** e **zero serviços de terceiros desnecessários** — usando apenas execução local, modelos open-weight e o ecossistema Google.

> **Documentação viva (humanos + I.A. + futuro portfólio):** abra [`index.html`](index.html) diretamente no navegador. É um arquivo único, 100% offline, em tema amadeirado leve, contendo arquitetura, roadmap interativo, ADRs, painel de custos/hardware e manifesto JSON estruturado para I.A.

## Princípios do Projeto

- **Custo extra \$0,00:** local-first + free tier / créditos já inclusos na assinatura Google.
- **Zero terceiros desnecessários:** sem Jev pago, sem OpenAI, sem ElevenLabs e sem `edge-tts` no fluxo padrão.
- **Decisão rápida (`System 1`) local:** `RuleEngine` (< 1 ms) + benchmark PT-BR comparando `Laya` vs `GLiNER2.5-Decide` em CPU (preservando VRAM para o Roblox Studio).
- **Voz 100% local:** STT `faster-whisper` (Push-to-Talk) + TTS `piper-tts` em CPU (0 VRAM; `kokoro` como experimento futuro).
- **Interface desktop executável:** painel leve em `tkinter` com Push-to-Talk e hotkey global (empacotado em `.exe` via `PyInstaller` na Fase 8).
- **Evolução por checkpoints:** cada fase tem critério de teste, commit semântico e tag Git.

## Roadmap

| Fase | Tag | Escopo Principal | Status |
| :--- | :--- | :--- | :--- |
| 0 | `v0.0.1-docs` | Documentação viva (`index.html`), `.gitignore`, `.env.example`, Git local | Concluída |
| 1 | `v0.1.0-core` | `.venv`, contratos `Pydantic`, `EventBus`, `budget_guard` (`\$0.00`), `pytest` | Próxima |
| 2 | `v0.2.0-voice` | STT `faster-whisper` (Push-to-Talk) + TTS `piper-tts` (CPU) | Planejada |
| 3 | `v0.3.0-response` | `LLMProvider` plugável (`Gemini` + fallback `Ollama`/stub) + memória curta | Planejada |
| 4 | `v0.4.0-decision` | `DecisionEngine` (`RuleEngine` + benchmark `Laya` vs `GLiNER` em PT-BR) | Planejada |
| 5 | `v0.5.0-behavior` | Personalidade (`persona.yaml`) + máquina de estados emocional e cooldowns | Planejada |
| 6 | `v0.6.0-roblox` | `FastAPI` local + scripts Luau (Baseplate + NPC R15) + GUI desktop | Planejada |
| 7 | `v0.7.0-cloud` | Worker opcional Google Colab para abater VRAM (OFF por padrão) | Planejada |
| 8 | `v1.0.0` | Executável `.exe` (`PyInstaller`) + métricas finais + portfólio | Planejada |

## Segurança (Repositório Público)

Nunca versione:
- `.env`, chaves de API ou arquivos `*credentials*.json`;
- gravações de microfone (`tmp_audio/`, `*.wav`, `*.mp3`, `*.ogg`);
- logs de conversa/uso (`logs/`, `*.jsonl`);
- pesos de modelos (`models/`, `*.onnx`, `*.gguf`, `*.bin`, `*.pt`);
- ambiente virtual (`.venv/`) e builds/executáveis (`build/`, `dist/`, `*.exe`).

Verifique sempre com `git status` antes de cada commit.
