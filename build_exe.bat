@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo  Build GameHoverTranslate.exe
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Run run.bat first to create .venv
  pause
  exit /b 1
)

echo Installing PyInstaller...
".venv\Scripts\python.exe" -m pip install -q pyinstaller
if errorlevel 1 (
  echo [ERROR] pip install pyinstaller failed
  pause
  exit /b 1
)

echo Cleaning old build...
if exist build rmdir /s /q build
if exist dist\GameHoverTranslate rmdir /s /q dist\GameHoverTranslate

echo Building (this may take a few minutes)...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean GameHoverTranslate.spec
if errorlevel 1 (
  echo [ERROR] Build failed
  pause
  exit /b 1
)

echo.
echo Copy default config next to exe if missing...
if not exist "dist\GameHoverTranslate\config.json" (
  copy /y config.json "dist\GameHoverTranslate\config.json" >nul
)

echo.
echo ============================================
echo  DONE
echo  EXE: dist\GameHoverTranslate\GameHoverTranslate.exe
echo ============================================
echo.
explorer "dist\GameHoverTranslate"
pause
