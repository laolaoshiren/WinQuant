<#
.SYNOPSIS
    Upstream NautilusTrader wheel upgrade and contract compatibility verifier (Windows).

.DESCRIPTION
    1. Optionally checks/updates a local upstream `nautilus_trader` checkout if `-UpstreamRepo`
       is provided (or skipped cleanly in standalone WinQuant clones).
    2. Upgrades `nautilus-trader` in backend via `uv lock --upgrade-package nautilus-trader`
       and `uv sync` (skipped in `-DryRun`).
    3. Runs `uv run pytest tests/contract/test_upstream_compat.py -v` and prints a clear
       GREEN/RED compatibility report pinpointing any breaking API changes for
       `backend/src/nt_studio/compat/nautilus.py`.

    Compatible with Windows PowerShell 5.1+ (no &&).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\sync_upstream.ps1 -DryRun
    powershell -ExecutionPolicy Bypass -File scripts\sync_upstream.ps1
    powershell -ExecutionPolicy Bypass -File scripts\sync_upstream.ps1 -UpstreamRepo ..\nautilus_trader
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$UpstreamRepo = "",
    [string]$Remote = "origin",
    [string]$Branch = "develop"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"

function Get-InstalledNautilusVersion {
    param([string]$Dir)
    $venvPy = Join-Path $Dir ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        return "not-installed"
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $out = @(& $venvPy -c "import nautilus_trader; print(nautilus_trader.__version__)" 2>&1)
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($code -eq 0 -and $out.Count -gt 0) {
        $ver = ([string]$out[0]).Trim()
        if (-not [string]::IsNullOrWhiteSpace($ver)) {
            return $ver
        }
    }
    return "unknown"
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
if ($DryRun) {
    Write-Host "  WinQuant - Upstream NautilusTrader Compat Check [DRY-RUN]" -ForegroundColor Yellow
} else {
    Write-Host "  WinQuant - Upstream NautilusTrader Upgrade & Compat Check" -ForegroundColor Cyan
}
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ("Project Root  : {0}" -f $ProjectRoot)
Write-Host ("Backend Dir   : {0}" -f $BackendDir)
if (-not [string]::IsNullOrWhiteSpace($UpstreamRepo)) {
    Write-Host ("Upstream Repo : {0} ({1}/{2})" -f $UpstreamRepo, $Remote, $Branch)
} else {
    Write-Host "Upstream Mode : Standalone wheel sync (PyPI / uv lock)"
}
Write-Host ""

if ($null -eq (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "[FAIL] 'uv' not found in PATH." -ForegroundColor Red
    exit 1
}

$headBefore = "standalone"
$headAfter = "standalone"

# ------------------------------------------------------------------
# Step 1 (Optional): Sync local upstream nautilus_trader git checkout
# ------------------------------------------------------------------
if (-not [string]::IsNullOrWhiteSpace($UpstreamRepo)) {
    if ($null -eq (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "[FAIL] 'git' not found in PATH." -ForegroundColor Red
        exit 1
    }
    $resolvedUpstream = (Resolve-Path $UpstreamRepo).Path
    Write-Host "[Step 1/3] Checking optional upstream git checkout..." -ForegroundColor Cyan
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $dirtyLines = @(& git -C $resolvedUpstream status --porcelain 2>&1)
    $gitExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($gitExit -ne 0) {
        Write-Host ("[FAIL] git status failed: {0}" -f ($dirtyLines -join "`n")) -ForegroundColor Red
        exit 1
    }
    $dirtyLines = @($dirtyLines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    if ($dirtyLines.Count -gt 0) {
        Write-Host "[FAIL] Local upstream checkout has uncommitted changes." -ForegroundColor Red
        exit 1
    }
    $headBefore = ([string](& git -C $resolvedUpstream rev-parse --short HEAD)).Trim()
    $headAfter = $headBefore
    if ($DryRun) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & git -C $resolvedUpstream fetch $Remote $Branch 2>&1 | Out-Null
        $fetchExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($fetchExit -eq 0) {
            $incoming = @(& git -C $resolvedUpstream log ("HEAD..{0}/{1}" -f $Remote, $Branch) --oneline 2>&1)
            $incoming = @($incoming | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
            Write-Host ("[DRY-RUN] {0} incoming upstream commit(s) on {1}/{2}." -f $incoming.Count, $Remote, $Branch) -ForegroundColor Yellow
        }
    } else {
        & git -C $resolvedUpstream fetch $Remote
        & git -C $resolvedUpstream pull --ff-only $Remote $Branch
        $headAfter = ([string](& git -C $resolvedUpstream rev-parse --short HEAD)).Trim()
        Write-Host ("[OK]   Upstream HEAD: {0} -> {1}" -f $headBefore, $headAfter) -ForegroundColor Green
    }
    Write-Host ""
} else {
    Write-Host "[Step 1/3] Standalone mode (skipping local upstream git checkout)." -ForegroundColor DarkGray
    Write-Host ""
}

# ------------------------------------------------------------------
# Step 2: Upgrade nautilus-trader wheel in backend
# ------------------------------------------------------------------
Write-Host "[Step 2/3] Checking / upgrading nautilus-trader in backend..." -ForegroundColor Cyan
$ntBefore = Get-InstalledNautilusVersion -Dir $BackendDir
$ntAfter = $ntBefore

if ($DryRun) {
    Write-Host ("[DRY-RUN] Installed nautilus-trader: {0}" -f $ntBefore) -ForegroundColor Yellow
    Write-Host "[DRY-RUN] Would run in backend/: uv lock --upgrade-package nautilus-trader && uv sync" -ForegroundColor Yellow
} else {
    Push-Location $BackendDir
    try {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & uv lock --upgrade-package nautilus-trader
        $lockExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($lockExit -ne 0) {
            Write-Host "[FAIL] uv lock --upgrade-package nautilus-trader failed." -ForegroundColor Red
            exit 1
        }
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & uv sync
        $syncExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($syncExit -ne 0) {
            Write-Host "[FAIL] uv sync failed." -ForegroundColor Red
            exit 1
        }
    } finally {
        Pop-Location
    }
    $ntAfter = Get-InstalledNautilusVersion -Dir $BackendDir
    Write-Host ("[OK]   nautilus-trader version: {0} -> {1}" -f $ntBefore, $ntAfter) -ForegroundColor Green
}
Write-Host ""

# ------------------------------------------------------------------
# Step 3: Run upstream API contract compatibility test suite
# ------------------------------------------------------------------
Write-Host "[Step 3/3] Running upstream contract compatibility suite..." -ForegroundColor Cyan
$contractTest = Join-Path $BackendDir "tests\contract\test_upstream_compat.py"
if (-not (Test-Path $contractTest)) {
    Write-Host ("[FAIL] Contract test file not found: {0}" -f $contractTest) -ForegroundColor Red
    exit 1
}

$pytestOutput = @()
$pytestExit = 0
Push-Location $BackendDir
try {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $pytestOutput = @(& uv run pytest tests/contract/test_upstream_compat.py -v 2>&1)
    $pytestExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
} finally {
    Pop-Location
}

foreach ($line in $pytestOutput) {
    Write-Host $line
}

$failedTests = @($pytestOutput | Where-Object { $_ -match "^FAILED\s+" })

Write-Host ""
if ($pytestExit -eq 0) {
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "  COMPATIBILITY REPORT: GREEN (ALL CONTRACT TESTS PASSED)" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host ("  Mode            : {0}" -f ($(if ($DryRun) { "DRY-RUN" } else { "LIVE SYNC" }))) -ForegroundColor Green
    Write-Host ("  Upstream Git    : {0} -> {1}" -f $headBefore, $headAfter) -ForegroundColor Green
    Write-Host ("  nautilus-trader : {0} -> {1}" -f $ntBefore, $ntAfter) -ForegroundColor Green
    Write-Host "  Compat Facade   : backend/src/nt_studio/compat/nautilus.py is 100% compatible." -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green
    exit 0
} else {
    Write-Host "============================================================" -ForegroundColor Red
    Write-Host "  COMPATIBILITY REPORT: RED (UPSTREAM BREAKING API CHANGE)" -ForegroundColor Red
    Write-Host "============================================================" -ForegroundColor Red
    Write-Host ("  Mode            : {0}" -f ($(if ($DryRun) { "DRY-RUN" } else { "LIVE SYNC" }))) -ForegroundColor Red
    Write-Host ("  Upstream Git    : {0} -> {1}" -f $headBefore, $headAfter) -ForegroundColor Red
    Write-Host ("  nautilus-trader : {0} -> {1}" -f $ntBefore, $ntAfter) -ForegroundColor Red
    if ($failedTests.Count -gt 0) {
        Write-Host "  Failing Contract Checks:" -ForegroundColor Red
        foreach ($ft in $failedTests) {
            Write-Host ("    - {0}" -f $ft) -ForegroundColor Red
        }
    }
    Write-Host ""
    Write-Host "  NEXT ACTION:" -ForegroundColor Yellow
    Write-Host "    Update ONLY the anti-corruption layer:" -ForegroundColor Yellow
    Write-Host "      1. backend/src/nt_studio/compat/nautilus.py" -ForegroundColor Yellow
    Write-Host "      2. backend/src/nt_studio/compat/capabilities.py" -ForegroundColor Yellow
    Write-Host "    Then re-run: cd backend; uv run pytest tests/contract/test_upstream_compat.py -v" -ForegroundColor Yellow
    Write-Host "============================================================" -ForegroundColor Red
    exit $pytestExit
}
