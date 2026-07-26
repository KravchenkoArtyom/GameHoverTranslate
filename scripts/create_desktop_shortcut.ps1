# Creates a Desktop shortcut to GameHoverTranslate.exe with multi-size icon.
param(
    [string]$AppDir = ""
)

$ErrorActionPreference = "Stop"

if (-not $AppDir) {
    $here = Split-Path -Parent $MyInvocation.MyCommand.Path
    if (Test-Path (Join-Path $here "GameHoverTranslate.exe")) {
        $AppDir = $here
    } elseif (Test-Path (Join-Path (Split-Path $here) "dist\GameHoverTranslate\GameHoverTranslate.exe")) {
        $AppDir = Join-Path (Split-Path $here) "dist\GameHoverTranslate"
    } else {
        $AppDir = $here
    }
}

$exe = Join-Path $AppDir "GameHoverTranslate.exe"
$ico = Join-Path $AppDir "assets\icon.ico"
if (-not (Test-Path $exe)) {
    Write-Host "[ERROR] Not found: $exe"
    exit 1
}
if (-not (Test-Path $ico)) {
    $ico = $exe
}

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "Game Hover Translate.lnk"

$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath = $exe
$sc.WorkingDirectory = $AppDir
$sc.WindowStyle = 1
$sc.Description = "Game Hover Translate - OCR translator for games"
$sc.IconLocation = "$ico,0"
$sc.Save()

Write-Host "Shortcut created:"
Write-Host "  $lnkPath"
Write-Host "  Target: $exe"
Write-Host "  Icon:   $ico"
