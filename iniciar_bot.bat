@echo off
chcp 65001 >nul
title BotQobuz — Discord + Qobuz Connect + YouTube
cd /d "%~dp0"

if not exist ".env" (
    echo [!] No se encontro el archivo .env
    echo     Copiando .env.example a .env ...
    copy ".env.example" ".env" >nul
    echo     Abre el archivo .env, pega tu DISCORD_BOT_TOKEN y tu OWNER_DISCORD_ID, y vuelve a ejecutar este script.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m bot.main
if errorlevel 1 (
    echo.
    echo [!] El bot se detuvo con un error. Revisa los mensajes anteriores.
    pause
)
