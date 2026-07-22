# Auto commit + push to GitHub when local files change.
# Usage:
#   1. Once: create GitHub repo and set remote (see README section below)
#   2. Run:  powershell -ExecutionPolicy Bypass -File .\auto_sync.ps1
# Stop: Ctrl+C

param(
    [int]$IntervalSeconds = 30,
    [string]$Branch = "main",
    [switch]$NoPush
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Get-RepoDirty {
    $status = git status --porcelain
    return -not [string]::IsNullOrWhiteSpace($status)
}

function Ensure-Branch {
    $current = (git rev-parse --abbrev-ref HEAD 2>$null)
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($current)) {
        git checkout -B $Branch | Out-Null
        return
    }
    if ($current -ne $Branch) {
        Write-Host "[auto_sync] Current branch is '$current' (expected '$Branch'). Continuing on current branch."
    }
}

function Do-Sync {
    if (-not (Get-RepoDirty)) {
        return
    }

    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $summary = (git status --porcelain | Select-Object -First 8) -join "; "
    if ($summary.Length -gt 120) {
        $summary = $summary.Substring(0, 117) + "..."
    }

    Write-Host "[auto_sync] Changes detected at $stamp"
    git add -A
    if (-not (Get-RepoDirty)) {
        return
    }

    $msg = "auto: $stamp — $summary"
    git commit -m $msg
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[auto_sync] Commit failed (maybe nothing to commit)."
        return
    }

    if ($NoPush) {
        Write-Host "[auto_sync] Committed (push disabled)."
        return
    }

    $remote = git remote
    if ([string]::IsNullOrWhiteSpace($remote)) {
        Write-Host "[auto_sync] No git remote. Commit saved locally only."
        Write-Host "           Add remote: git remote add origin https://github.com/YOU/REPO.git"
        return
    }

    git push -u origin HEAD
    if ($LASTEXITCODE -eq 0) {
        Write-Host "[auto_sync] Pushed to origin."
    }
    else {
        Write-Host "[auto_sync] Push failed. Check auth / remote URL."
    }
}

Ensure-Branch
Write-Host "[auto_sync] Watching $PSScriptRoot every ${IntervalSeconds}s. Ctrl+C to stop."
if ($NoPush) {
    Write-Host "[auto_sync] Mode: commit only (no push)."
}

while ($true) {
    try {
        Do-Sync
    }
    catch {
        Write-Host "[auto_sync] Error: $_"
    }
    Start-Sleep -Seconds $IntervalSeconds
}
