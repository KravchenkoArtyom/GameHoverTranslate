@echo off
cd /d "%~dp0"
if not exist "dist\GameHoverTranslate\GameHoverTranslate.exe" (
  echo EXE not built yet. Run build_exe.bat first.
  pause
  exit /b 1
)
start "" "%~dp0dist\GameHoverTranslate\GameHoverTranslate.exe"
