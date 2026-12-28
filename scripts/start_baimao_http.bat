@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo Starting BaiMao Companion (HTTP :8686)...
.venv\Scripts\python.exe -m app.main
pause
