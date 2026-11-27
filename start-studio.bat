@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -c "import fastapi, uvicorn, sqlalchemy, httpx, multipart, sherpa_onnx, soundfile, faster_whisper" >nul 2>&1
if errorlevel 1 .venv\Scripts\python.exe -m pip install -r requirements-local.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe scripts\setup_media.py
if errorlevel 1 goto failed
echo Open http://127.0.0.1:8080/studio/app
echo Keep this window open while the studio is running.
.venv\Scripts\python.exe -m service.local api
if errorlevel 1 goto failed
exit /b 0
:failed
echo Studio setup failed. See the error above.
pause
exit /b 1
