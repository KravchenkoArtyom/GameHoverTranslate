@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo  Game Hover Translate
echo ============================================
echo Working dir: %CD%
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [1/2] Creating virtual environment...
  where py >nul 2>&1
  if errorlevel 1 (
    echo [ERROR] Python not found. Install from https://www.python.org/downloads/
    echo Enable "Add python.exe to PATH" during install.
    pause
    exit /b 1
  )
  py -3 -m venv .venv
  if errorlevel 1 (
    echo [ERROR] venv failed
    pause
    exit /b 1
  )
  echo [2/2] Installing packages...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [ERROR] pip install failed
    pause
    exit /b 1
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv\Scripts\python.exe missing
  pause
  exit /b 1
)

echo Python:
".venv\Scripts\python.exe" -c "import sys; print(sys.executable); print(sys.version)"
echo.

echo Checking imports...
".venv\Scripts\python.exe" -c "import mss,PIL,pynput,deep_translator,requests,pystray,winocr; print('deps OK')"
if errorlevel 1 (
  echo [ERROR] Dependencies missing. Reinstalling...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [ERROR] Still broken. See messages above.
    pause
    exit /b 1
  )
)

echo.
echo ============================================
echo  STARTING APP
echo  - Window "Game Hover Translate" must open
echo  - Keep this black window OPEN while using app
echo  - Press Ctrl+C here only to force-stop
echo  - Logs: app.log  crash.log
echo ============================================
echo.

REM IMPORTANT: run in THIS console (not pythonw / not start)
REM so errors are visible and process does not die silently.
".venv\Scripts\python.exe" -u main.py
set ERR=%ERRORLEVEL%

echo.
echo ============================================
if %ERR% NEQ 0 (
  echo App exited with error code %ERR%
  if exist crash.log (
    echo.
    echo --- crash.log ---
    type crash.log
  )
  if exist app.log (
    echo.
    echo --- app.log tail ---
    powershell -NoProfile -Command "Get-Content app.log -Tail 20"
  )
) else (
  echo App closed normally.
)
echo ============================================
pause
exit /b %ERR%
