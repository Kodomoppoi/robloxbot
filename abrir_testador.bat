@echo off
REM ==========================================================
REM Roblox Autonomous Bot — Testador Visual (duplo clique)
REM ==========================================================
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m robloxbot.ui.app
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m robloxbot.ui.app
) else (
    echo Ambiente virtual .venv nao encontrado em %~dp0
    pause
    exit /b 1
)
