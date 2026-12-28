@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo Starting BaiMao Companion (HTTPS :8443 for iPhone Safari Mic)...
.venv\Scripts\python.exe -m app.main --https
pause
