<#
.SYNOPSIS
    Pre-flight Windows environment diagnostics for WinQuant (稳赢量化).

.DESCRIPTION
    Checks Windows toolchain (uv, Python inside backend/.venv, node, pnpm.cmd),
    project dependencies, local TCP ports 28471 and 28472, and repository cleanliness.
    Compatible with Windows PowerShell 5.1+.
#>
[CmdletBinding()]
param(
    [int]$ApiPort = 28471,
    [int]$WebPort = 28472
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"
$FrontendDir = Join-Path $ProjectRoot "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$NodeModulesDir = Join-Path $FrontendDir "node_modules"
$EnvFile = Join-Path $BackendDir ".env"

$script:FailCount = 0
$script:WarnCount = 0

function Write-Check {
    param(
        [ValidateSet("PASS", "WARN", "FAIL")]
        [string]$Status,
        [string]$Component,
        [string]$Detail
    )
    $color = "Green"
    if ($Status -eq "WARN") {
        $color = "Yellow"
        $script:WarnCount++
    } elseif ($Status -eq "FAIL") {
        $color = "Red"
        $script:FailCount++
    }
    $tag = ("[{0}]" -f $Status).PadRight(6)
    $name = $Component.PadRight(24)
    Write-Host ("{0} {1} {2}" -f $tag, $name, $Detail) -ForegroundColor $color
}

function Test-TcpPortInUse {
    param(
        [string]$HostName = "127.0.0.1",
        [int]$Port
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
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

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  WinQuant - Windows Environment Check" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ("Project Root : {0}" -f $ProjectRoot)
Write-Host ("PowerShell   : {0}" -f $PSVersionTable.PSVersion.ToString())
Write-Host ""

# 1. uv
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if ($null -ne $uvCmd) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $uvOut = @(& uv --version 2>&1)
    $ErrorActionPreference = $prevEap
    $uvVer = if ($uvOut.Count -gt 0) { [string]$uvOut[0] } else { "unknown" }
    Write-Check -Status "PASS" -Component "uv" -Detail ("{0} ({1})" -f $uvVer.Trim(), $uvCmd.Source)
} else {
    Write-Check -Status "FAIL" -Component "uv" -Detail "Not found. Install via: winget install astral-sh.uv"
}

# 2. Python (backend/.venv)
if (Test-Path $VenvPython) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $pyOut = @(& $VenvPython --version 2>&1)
    $pyExit = $LASTEXITCODE
    $ntOut = @(& $VenvPython -c "import nautilus_trader; print(nautilus_trader.__version__)" 2>&1)
    $ntExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap

    $pyVer = if ($pyOut.Count -gt 0) { ([string]$pyOut[0]).Trim() } else { "unknown" }
    if ($pyExit -eq 0) {
        Write-Check -Status "PASS" -Component "Backend .venv Python" -Detail ("{0} ({1})" -f $pyVer, $VenvPython)
    } else {
        Write-Check -Status "FAIL" -Component "Backend .venv Python" -Detail ("Failed to execute {0}: {1}" -f $VenvPython, ($pyOut -join " "))
    }

    $ntVer = if ($ntOut.Count -gt 0) { ([string]$ntOut[0]).Trim() } else { "no output" }
    if ($ntExit -eq 0 -and -not [string]::IsNullOrWhiteSpace($ntVer)) {
        Write-Check -Status "PASS" -Component "nautilus_trader wheel" -Detail ("v{0} importable" -f $ntVer)
    } else {
        Write-Check -Status "FAIL" -Component "nautilus_trader wheel" -Detail ("Import failed (exit {0}): {1}" -f $ntExit, ($ntOut -join " "))
    }
} else {
    Write-Check -Status "FAIL" -Component "Backend .venv Python" -Detail "backend/.venv missing. Run: cd backend; uv sync"
}

# 3. Node.js
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if ($null -ne $nodeCmd) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $nodeOut = @(& node --version 2>&1)
    $ErrorActionPreference = $prevEap
    $nodeVer = if ($nodeOut.Count -gt 0) { ([string]$nodeOut[0]).Trim() } else { "v0.0.0" }
    $majorStr = ($nodeVer -replace "^v", "").Split(".")[0]
    $major = 0
    [void][int]::TryParse($majorStr, [ref]$major)
    if ($major -ge 20) {
        Write-Check -Status "PASS" -Component "Node.js" -Detail ("{0} ({1})" -f $nodeVer, $nodeCmd.Source)
    } else {
        Write-Check -Status "WARN" -Component "Node.js" -Detail ("{0} detected; Node.js >= 20 is recommended" -f $nodeVer)
    }
} else {
    Write-Check -Status "FAIL" -Component "Node.js" -Detail "Not found. Install Node.js 22 LTS."
}

# 4. pnpm.cmd
$pnpmCmd = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if ($null -ne $pnpmCmd) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $pnpmOut = @(& pnpm.cmd --version 2>&1)
    $ErrorActionPreference = $prevEap
    $pnpmVer = if ($pnpmOut.Count -gt 0) { ([string]$pnpmOut[0]).Trim() } else { "unknown" }
    Write-Check -Status "PASS" -Component "pnpm.cmd" -Detail ("v{0} ({1})" -f $pnpmVer, $pnpmCmd.Source)
} else {
    Write-Check -Status "FAIL" -Component "pnpm.cmd" -Detail "Not found. Install via: corepack enable; corepack prepare pnpm@latest --activate"
}

# 5. Frontend node_modules
if (Test-Path $NodeModulesDir) {
    Write-Check -Status "PASS" -Component "Frontend node_modules" -Detail "Installed"
} else {
    Write-Check -Status "FAIL" -Component "Frontend node_modules" -Detail "Missing. Run: cd frontend; pnpm.cmd install"
}

# 6. Backend .env (optional in local mode)
if (Test-Path $EnvFile) {
    Write-Check -Status "PASS" -Component "Backend .env" -Detail "Present (backend/.env)"
} else {
    Write-Check -Status "WARN" -Component "Backend .env" -Detail "Not created yet (safe SANDBOX defaults apply). Copy backend\.env.example to customize."
}

# 7. Port availability
if (Test-TcpPortInUse -Port $ApiPort) {
    Write-Check -Status "WARN" -Component ("Port {0} (FastAPI)" -f $ApiPort) -Detail "Port is currently in use on 127.0.0.1"
} else {
    Write-Check -Status "PASS" -Component ("Port {0} (FastAPI)" -f $ApiPort) -Detail "Available"
}

if (Test-TcpPortInUse -Port $WebPort) {
    Write-Check -Status "WARN" -Component ("Port {0} (Vite UI)" -f $WebPort) -Detail "Port is currently in use on 127.0.0.1"
} else {
    Write-Check -Status "PASS" -Component ("Port {0} (Vite UI)" -f $WebPort) -Detail "Available"
}

# 8. Git status
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($null -ne $gitCmd -and (Test-Path (Join-Path $ProjectRoot ".git"))) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $gitStatus = @(& git -C $ProjectRoot status --porcelain 2>&1)
    $gitExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($gitExit -eq 0) {
        $dirtyCount = @($gitStatus | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count
        if ($dirtyCount -eq 0) {
            Write-Check -Status "PASS" -Component "Git working tree" -Detail "Clean"
        } else {
            Write-Check -Status "WARN" -Component "Git working tree" -Detail ("{0} uncommitted path(s)" -f $dirtyCount)
        }
    }
}

Write-Host ""
Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
if ($script:FailCount -eq 0) {
    Write-Host ("Summary: READY ({0} warning(s)). Start WinQuant with:" -f $script:WarnCount) -ForegroundColor Green
    Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\dev_start.ps1" -ForegroundColor Cyan
    exit 0
} else {
    Write-Host ("Summary: {0} FAILURE(s), {1} warning(s). Fix failed items above first." -f $script:FailCount, $script:WarnCount) -ForegroundColor Red
    exit 1
}
