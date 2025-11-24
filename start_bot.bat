@echo off
cd /d "%~dp0"

echo Loading environment...
if exist .env (
    for /f "usebackq delims=" %%a in (".env") do set "%%a"
)

echo Starting Discord bot...
python -m bot.bot
pause
