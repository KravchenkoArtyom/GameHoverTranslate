# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Game Hover Translate."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

block_cipher = None
root = Path(SPECPATH)
packaging = root / "packaging"
version_info = packaging / "version_info.txt"

datas = [
    (str(root / "config.json"), "."),
    (str(root / "assets" / "icon.ico"), "assets"),
    (str(root / "assets" / "icon_256.png"), "assets"),
    (str(root / "assets" / "icon_preview.png"), "assets"),
]
if (root / "data").exists():
    # Bundle seed dictionaries (user copies live next to exe after packaging)
    datas.append((str(root / "data"), "data"))

# Collect winrt / winocr / pystray fully
hiddenimports = [
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "pystray._win32",
    "deep_translator",
    "deep_translator.google",
    "deep_translator.mymemory",
    "certifi",
    "winocr",
    "mss",
    "PIL",
    "PIL._tkinter_finder",
]

for pkg in (
    "winocr",
    "winrt",
    "winrt.runtime",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.media.ocr",
    "winrt.windows.storage.streams",
    "pystray",
):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

binaries = []
tmp_ret = collect_all("winrt")
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]

try:
    tmp_ret = collect_all("winocr")
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]
except Exception:
    pass

# de-dupe
hiddenimports = sorted(set(hiddenimports))

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "scipy", "pandas", "pytest", "tkinter.test"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GameHoverTranslate",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # GUI, no black console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(root / "assets" / "icon.ico"),
    version=str(version_info) if version_info.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GameHoverTranslate",
)
