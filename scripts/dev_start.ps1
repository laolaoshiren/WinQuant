<#
.SYNOPSIS
    One-command local development launcher for WinQuant on Windows.

.DESCRIPTION
    Starts FastAPI backend (default 127.0.0.1:28471) and Vite React frontend (default 127.0.0.1:28472)
    in zero-Docker local mode, waits for backend readiness, prints URLs, and tears down both
    process trees cleanly on Ctrl+C.
    Compatible with Windows PowerShell 5.1+ (no &&, uses pnpm.cmd).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\dev_start.ps1
    powershell -ExecutionPolicy Bypass -File scripts\dev_start.ps1 -AutoInstall
#>
[CmdletBinding()]
param(
    [int]$ApiPort = 28471,
    [int]$WebPort = 28472,
    [switch]$AutoInstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"
$FrontendDir = Join-Path $ProjectRoot "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$NodeModulesDir = Join-Path $FrontendDir "node_modules"

function Test-TcpPortInUse {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = $async.AsyncWaitHandle.WaitOne(250, $false)
        if ($connected -and $client.Connected) {
            $client.EndConnect($async)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Stop-ProcessTree {
    param([System.Diagnostics.Process]$Process, [string]$Label)
    if ($null -eq $Process) {
        return
    }
    try {
        if (-not $Process.HasExited) {
            Write-Host ("Stopping {0} (PID {1})..." -f $Label, $Process.Id) -ForegroundColor Yellow
            & taskkill.exe /PID $Process.Id /T /F 2>$null | Out-Null
        }
    } catch {
        # Best effort teardown
    }
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  WinQuant - Windows Local Dev Launcher" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if ($null -eq $uvCmd) {
    Write-Host "[FAIL] 'uv' not found in PATH. Install uv and retry." -ForegroundColor Red
    exit 1
}

$pnpmCmd = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if ($null -eq $pnpmCmd) {
    Write-Host "[FAIL] 'pnpm.cmd' not found in PATH. Enable corepack or install pnpm." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $VenvPython)) {
    if ($AutoInstall) {
        Write-Host "[INFO] Creating backend/.venv via 'uv sync'..." -ForegroundColor Yellow
        Push-Location $BackendDir
        try {
            & uv sync
            if ($LASTEXITCODE -ne 0) {
                Write-Host "[FAIL] uv sync failed with exit code $LASTEXITCODE." -ForegroundColor Red
                exit $LASTEXITCODE
            }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[FAIL] Missing backend/.venv." -ForegroundColor Red
        Write-Host "       Run: cd backend; uv sync" -ForegroundColor Yellow
        Write-Host "       Or rerun this script with -AutoInstall." -ForegroundColor Yellow
        exit 1
    }
}

if (-not (Test-Path $NodeModulesDir)) {
    if ($AutoInstall) {
        Write-Host "[INFO] Installing frontend dependencies via 'pnpm.cmd install'..." -ForegroundColor Yellow
        Push-Location $FrontendDir
        try {
            & pnpm.cmd install
            if ($LASTEXITCODE -ne 0) {
                Write-Host "[FAIL] pnpm.cmd install failed with exit code $LASTEXITCODE." -ForegroundColor Red
                exit $LASTEXITCODE
            }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[FAIL] Missing frontend/node_modules." -ForegroundColor Red
        Write-Host "       Run: cd frontend; pnpm.cmd install" -ForegroundColor Yellow
        Write-Host "       Or rerun this script with -AutoInstall." -ForegroundColor Yellow
        exit 1
    }
}

if (Test-TcpPortInUse -Port $ApiPort) {
    Write-Host ("[FAIL] Port {0} is already in use on 127.0.0.1. Free it or pass -ApiPort." -f $ApiPort) -ForegroundColor Red
    exit 1
}
if (Test-TcpPortInUse -Port $WebPort) {
    Write-Host ("[FAIL] Port {0} is already in use on 127.0.0.1. Free it or pass -WebPort." -f $WebPort) -ForegroundColor Red
    exit 1
}

$backendProc = $null
$frontendProc = $null

$prevMode = $env:STUDIO_MODE
$prevHost = $env:STUDIO_API_HOST
$prevPort = $env:STUDIO_API_PORT

try {
    if ([string]::IsNullOrWhiteSpace($env:STUDIO_MODE)) {
        $env:STUDIO_MODE = "local"
    }
    $env:STUDIO_API_HOST = "127.0.0.1"
    $env:STUDIO_API_PORT = [string]$ApiPort

    Write-Host ("[1/2] Starting FastAPI backend on http://127.0.0.1:{0} ..." -f $ApiPort) -ForegroundColor Green
    $backendProc = Start-Process -FilePath $VenvPython `
        -ArgumentList @("-m", "nt_studio.api.app") `
        -WorkingDirectory $BackendDir `
        -NoNewWindow `
        -PassThru

    Write-Host ("[2/2] Starting Vite dev server on http://127.0.0.1:{0} ..." -f $WebPort) -ForegroundColor Green
    $frontendProc = Start-Process -FilePath $pnpmCmd.Source `
        -ArgumentList @("exec", "vite", "--host", "127.0.0.1", "--port", [string]$WebPort, "--strictPort") `
        -WorkingDirectory $FrontendDir `
        -NoNewWindow `
        -PassThru

    $statusUrl = "http://127.0.0.1:{0}/api/v1/system/status" -f $ApiPort
    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
        if ($backendProc.HasExited) {
            Write-Host ("[FAIL] Backend exited unexpectedly with code {0}." -f $backendProc.ExitCode) -ForegroundColor Red
            exit 1
        }
        try {
            $resp = Invoke-WebRequest -Uri $statusUrl -Method Get -TimeoutSec 1 -UseBasicParsing -ErrorAction Stop
            if ($resp.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    if ($ready) {
        Write-Host "  WinQuant is RUNNING (Local Mode)" -ForegroundColor Green
    } else {
        Write-Host "  Services started (backend still warming up...)" -ForegroundColor Yellow
    }
    Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host ("  Web UI (Vite HMR) : http://127.0.0.1:{0}" -f $WebPort) -ForegroundColor Cyan
    Write-Host ("  FastAPI Backend   : http://127.0.0.1:{0}" -f $ApiPort) -ForegroundColor Cyan
    Write-Host ("  OpenAPI Docs      : http://127.0.0.1:{0}/docs" -f $ApiPort) -ForegroundColor Cyan
    Write-Host ("  Telemetry WS      : ws://127.0.0.1:{0}/ws/telemetry" -f $ApiPort) -ForegroundColor Cyan
    Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "  Press Ctrl+C to stop both backend and frontend cleanly." -ForegroundColor Yellow
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host ""

    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Milliseconds 500
    }

    if ($backendProc.HasExited) {
        Write-Host ("[WARN] FastAPI backend stopped (exit code {0}). Shutting down frontend..." -f $backendProc.ExitCode) -ForegroundColor Yellow
    }
    if ($frontendProc.HasExited) {
        Write-Host ("[WARN] Vite frontend stopped (exit code {0}). Shutting down backend..." -f $frontendProc.ExitCode) -ForegroundColor Yellow
    }
} finally {
    Stop-ProcessTree -Process $frontendProc -Label "Vite frontend"
    Stop-ProcessTree -Process $backendProc -Label "FastAPI backend"
    $env:STUDIO_MODE = $prevMode
    $env:STUDIO_API_HOST = $prevHost
    $env:STUDIO_API_PORT = $prevPort
    Write-Host "[OK] WinQuant stopped." -ForegroundColor Green
}
