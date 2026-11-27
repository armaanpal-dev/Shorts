@echo off
setlocal
cd /d "%~dp0"
echo Restarting Shortlist with the latest code...
powershell.exe -NoProfile -Command "$pythonPath = Join-Path (Get-Location).Path '.venv\Scripts\python.exe'; $workers = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq $pythonPath -and $_.CommandLine -match '-m\s+service\.local\s+worker(?:\s|$)' }; foreach ($worker in $workers) { Stop-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue }; Start-Sleep -Seconds 8"
call start-local-web.bat
