# Configuração Rápida no Roblox Studio (Fase 6)

Como o bot controla o NPC de forma **100% oficial e segura (ToS-safe)**:
- Python roda a ponte local `FastAPI` em `http://127.0.0.1:8787`.
- O script Luau `NpcBridge.server.luau` consulta essa ponte a cada `0.3s` via `HttpService:GetAsync`.
- O NPC exibe o **balão de fala** (`BillboardGui` em tema *Freijó*) sincronizado com o áudio **Piper TTS** no PC e, **opcionalmente**, faz apenas movimentos simples via `Humanoid:MoveTo` (sem gestos ou expressões complexas).

> **Observação:** `HttpService` funciona somente em uma experiência **sua** no Roblox Studio (modo Play), nunca em jogos públicos de terceiros.

## Passo a passo (2 minutos)
1. Abra o **Roblox Studio** em um **Baseplate** próprio (salve o `.rbxl` fora do Git se quiser).
2. Ative **`Home → Game Settings → Security → Allow HTTP Requests = ON`**.
3. Crie um Rig R15 (**`Avatar → Rig Builder → R15 → Block Avatar`**) e renomeie no Explorer para **`BotNPC`**.
   - Garanta que `HumanoidRootPart` **não** está `Anchored` (se quiser que ele ande).
4. Em **`ServerScriptService`**, adicione um **`Script`** chamado `NpcBridge` e cole o conteúdo de [`src/NpcBridge.server.luau`](src/NpcBridge.server.luau).
5. Abra **`abrir_testador.bat`** → aba **`Roblox Studio (Fase 6)`** → clique em **`Iniciar Ponte (8787)`**.
6. Aperte **Play** no Roblox Studio. O status no testador visual muda para **`Studio: CONECTADO`**.
