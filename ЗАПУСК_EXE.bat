@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "dist\GameHoverTranslate\GameHoverTranslate.exe" (
  echo EXE ещё не собран. Сначала запустите build_exe.bat
  pause
  exit /b 1
)
start "" "%~dp0dist\GameHoverTranslate\GameHoverTranslate.exe"
