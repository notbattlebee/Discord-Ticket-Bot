@echo off
cd /d "%~dp0"

echo Loading environment...
if exist .env (
    for /f "usebackq delims=" %%a in (".env") do set "%%a"
)

echo Starting Flask panel...
python web/app.py
pause
