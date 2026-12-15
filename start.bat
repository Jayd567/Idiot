@echo off
REM Starts (or restarts) Redis, the Python bot and the Node.js voice bridge.
REM Closing this window stops nothing; close the bot windows to stop them.

set BASE_DIR=%~dp0

REM Two copies running at once would send every reply twice.
echo Stopping any old copies...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*bot.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'node.exe' -and $_.CommandLine -like '*idiot-voice*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

echo Starting Redis (WSL)...
wsl -u root service redis-server start
wsl redis-cli ping
REM WSL shuts down when idle and takes Redis with it. This window keeps it awake.
start "Idiot - WSL keepalive (Redis)" /min wsl -e sleep infinity

echo Starting the bot...
start "Idiot - bot.py" cmd /k "cd /d "%BASE_DIR%" && python bot.py"

echo Starting the voice bridge...
start "Idiot - idiot-voice" cmd /k "cd /d "%BASE_DIR%idiot-voice" && npm run dev"

echo Done. You can close this window.
