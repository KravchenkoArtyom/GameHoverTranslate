@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo  Build GameHoverTranslate (release package)
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Run run.bat first to create .venv
  pause
  exit /b 1
)

echo [1/5] Ensure multi-size icon...
".venv\Scripts\python.exe" scripts\generate_icon.py assets\icon_master_src.jpg 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" scripts\generate_icon.py
)
if errorlevel 1 (
  echo [ERROR] Icon generation failed
  pause
  exit /b 1
)

echo [2/5] Install PyInstaller...
".venv\Scripts\python.exe" -m pip install -q pyinstaller
if errorlevel 1 (
  echo [ERROR] pip install pyinstaller failed
  pause
  exit /b 1
)

echo [3/5] Clean old build...
if exist build rmdir /s /q build
if exist dist\GameHoverTranslate rmdir /s /q dist\GameHoverTranslate

echo [4/5] PyInstaller build (may take a few minutes)...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean GameHoverTranslate.spec
if errorlevel 1 (
  echo [ERROR] Build failed
  pause
  exit /b 1
)

echo [5/5] Arrange release layout...
".venv\Scripts\python.exe" scripts\package_release.py
if errorlevel 1 (
  echo [ERROR] package_release failed
  pause
  exit /b 1
)

echo.
echo ============================================
echo  DONE
echo  Folder: dist\GameHoverTranslate\
echo  EXE:    dist\GameHoverTranslate\GameHoverTranslate.exe
echo  Shortcut helper is inside the folder.
echo ============================================
echo.
explorer "dist\GameHoverTranslate"
pause
