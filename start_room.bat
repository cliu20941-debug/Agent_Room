@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM Pure ASCII batch file to avoid encoding issues on Windows.
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

echo ============================================
echo   Agent_Room Launcher
echo ============================================

REM 1. Check dependencies; auto-install if missing
"%PY%" -c "import fastapi, uvicorn" >nul 2>&1
if errorlevel 1 (
    echo [1/4] Installing Python dependencies...
    "%PY%" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo Failed to install dependencies. Please run: python -m pip install -r requirements.txt
        pause
        exit /b 1
    )
) else (
    echo [1/4] Dependencies OK.
)

REM 2. Check whether server is already running on 8765
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8765/api/health; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
    echo [2/4] Server is already running on http://127.0.0.1:8765
) else (
    echo [2/4] Starting server.py in a new window...
    start "Agent_Room Server (port 8765)" "%PY%" "%~dp0server.py"
    REM Wait until health check passes (up to 20s)
    powershell -NoProfile -Command "$ok=$false; for ($i=0; $i -lt 40; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:8765/api/health; if ($r.StatusCode -eq 200) { $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 500 }; if ($ok) { exit 0 } else { exit 1 }"
    if errorlevel 1 (
        echo Server failed to start within 20 seconds. Check the Agent_Room Server window for errors.
        pause
        exit /b 1
    )
)

REM 2.5 Auto-start Web Tool Bridge on 8766 if present
if exist "%~dp0web_tool_bridge.py" (
    powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:8766/api/bridge/status; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
    if errorlevel 1 (
        echo [2.5/4] Starting web_tool_bridge.py on port 8766...
        start "Agent_Room Web Tool Bridge (port 8766)" /min "%PY%" "%~dp0web_tool_bridge.py"
    ) else (
        echo [2.5/4] Web Tool Bridge is already running on http://127.0.0.1:8766
    )
)

REM 3. Resolve real Desktop folder (supports OneDrive redirected Desktop) and copy HTML
set "DESKTOP_DIR="
for /f "delims=" %%i in ('powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"') do set "DESKTOP_DIR=%%i"
if "%DESKTOP_DIR%"=="" set "DESKTOP_DIR=%USERPROFILE%\Desktop"
if not exist "%DESKTOP_DIR%" mkdir "%DESKTOP_DIR%" >nul 2>&1

copy /y "%~dp0Agent_Room.html" "%DESKTOP_DIR%\Agent_Room.html" >nul
if errorlevel 1 (
    echo [3/4] Failed to copy HTML to Desktop: %DESKTOP_DIR%
    pause
    exit /b 1
)
echo [3/4] Synced to Desktop: %DESKTOP_DIR%\Agent_Room.html

REM 4. Open in default browser
echo [4/4] Opening Agent_Room.html in default browser...
start "" "%DESKTOP_DIR%\Agent_Room.html"

echo Done. Server keeps running in the "Agent_Room Server" window.
echo To stop the server, close that window or press Ctrl+C in it.
endlocal
exit /b 0
