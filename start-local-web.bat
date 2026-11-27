@echo off
setlocal
cd /d "%~dp0"
echo Shortlist - local processing for your public website
echo Keep this window open while visitors generate videos.
if not exist .venv\Scripts\python.exe (
  python -m venv .venv
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -c "import fastapi, uvicorn, sqlalchemy, sherpa_onnx, httpx, multipart, yt_dlp, yt_dlp_ejs, imageio_ffmpeg, requests, faster_whisper" >nul 2>&1
if errorlevel 1 (
  echo Installing local processing dependencies. Internet access is required.
  .venv\Scripts\python.exe -m pip install -r requirements-local.txt
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe scripts\setup_media.py
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m service.local run
if errorlevel 1 goto failed
exit /b 0
:failed
echo.
echo Setup or startup failed. See the error above.
echo If a dependency does not support your Python version, use Python 3.12.
pause
exit /b 1
