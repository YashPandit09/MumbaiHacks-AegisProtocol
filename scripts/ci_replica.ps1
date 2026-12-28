param(
    [string]$Ref = "HEAD"
)

$ErrorActionPreference = "Continue"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$cloneDir = Join-Path $env:TEMP "aegis-ci-clone"
$results = @()

function Record-Step {
    param([string]$Name, [int]$ExitCode, [string]$Note = "")
    $script:results += [pscustomobject]@{
        Step = $Name
        ExitCode = $ExitCode
        Note = $Note
    }
    Write-Output "STEP_EXIT [$Name]=$ExitCode $(if ($Note) { "($Note)" })"
}

function Find-Gitleaks {
    $cmd = Get-Command gitleaks -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $cacheRoot = Join-Path $env:USERPROFILE ".cache\pre-commit"
    if (Test-Path $cacheRoot) {
        $found = Get-ChildItem $cacheRoot -Recurse -Filter "gitleaks*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

# Save and scrub proxy + provider env vars (match CI runner environment)
$savedEnv = @{}
$envVarsToRemove = @(
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "ADMIN_API_KEY", "DEMO_MODE", "ENVIRONMENT"
)
Get-ChildItem Env: | ForEach-Object {
    if ($_.Name -match '^(LLM_|TAVILY_|APIFY_|TWILIO_|SUPABASE_|GEMINI_)' -or ($envVarsToRemove -contains $_.Name)) {
        $savedEnv[$_.Name] = $_.Value
        Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue
    }
}
$env:DEMO_MODE = "false"
$env:ENVIRONMENT = "development"

$origLoc = Get-Location
$anyFailure = $false

try {
    if (Test-Path $cloneDir) {
        Remove-Item -Recurse -Force $cloneDir -ErrorAction Stop
    }

    Write-Output "=== CLONE: git clone --no-hardlinks . $cloneDir (ref=$Ref) ==="
    git clone --no-hardlinks $repoRoot $cloneDir
    if ($LASTEXITCODE -ne 0) {
        Record-Step "clone" $LASTEXITCODE
        $anyFailure = $true
        exit 1
    }

    Set-Location $cloneDir
    if ($Ref -ne "HEAD") {
        git checkout --detach $Ref
        if ($LASTEXITCODE -ne 0) {
            Record-Step "checkout $Ref" $LASTEXITCODE
            $anyFailure = $true
            exit 1
        }
    }
    $checkedOut = (git rev-parse --short HEAD).Trim()
    Write-Output "Checked out commit: $checkedOut"

    # Confirm no untracked local files leaked into clone
    $forbidden = @(".env", ".venv", ".venv-verify", ".venv-ci", ".planning", "eval/results")
    foreach ($f in $forbidden) {
        if (Test-Path (Join-Path $cloneDir $f)) {
            Write-Output "ERROR: unexpected local path exists in clone: $f"
            $anyFailure = $true
        }
    }

    # Create fresh venv from hash-locked requirements
    Write-Output "=== CREATE VENV ==="
    $venvDir = Join-Path $cloneDir ".venv-replica"
    py -3.12 -m venv $venvDir
    Record-Step "venv-create" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true; exit 1 }

    $py = Join-Path $venvDir "Scripts\python.exe"
    $env:PATH = "$(Join-Path $venvDir 'Scripts');$env:PATH"

    Write-Output "=== CI 1: Install hash-locked dependencies ==="
    & $py -m pip install --upgrade pip --quiet
    Record-Step "pip-upgrade" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    & $py -m pip install --require-hashes -r requirements.txt --quiet
    Record-Step "pip-install-requirements" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    & $py -m pip install --require-hashes -r requirements-dev.txt --quiet
    Record-Step "pip-install-requirements-dev" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 2: Lint (ruff) ==="
    & $py -m ruff check backend scripts tests main.py
    Record-Step "ruff-check" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 3: Syntax check (compileall) ==="
    & $py -m compileall -q backend scripts tests main.py
    Record-Step "compileall" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 4: pre-commit run --all-files ==="
    & $py -m pre_commit run --all-files --show-diff-on-failure
    Record-Step "pre-commit" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 5: gitleaks history scan ==="
    $gitleaks = Find-Gitleaks
    if ($gitleaks) {
        & $gitleaks detect --source . --config .gitleaks.toml --baseline-path .gitleaks-baseline.json --log-opts=HEAD --redact=100 --no-banner
        Record-Step "gitleaks-history" $LASTEXITCODE "binary=$gitleaks"
        if ($LASTEXITCODE -ne 0) { $anyFailure = $true }
    } else {
        Record-Step "gitleaks-history" 0 "NOT RUN: gitleaks binary not found"
    }

    Write-Output "=== CI 6: Hermetic test suite (pytest) ==="
    & $py -m pytest -q
    Record-Step "pytest" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 7: Dependency audit (pip-audit) ==="
    & $py -m pip_audit -r requirements.txt
    Record-Step "pip-audit-requirements" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    & $py -m pip_audit -r requirements-dev.txt
    Record-Step "pip-audit-requirements-dev" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output "=== CI 8: Offline verification audit (verify_all) ==="
    & $py scripts/verify_all.py --sections 1,2,3,4,6,7
    Record-Step "verify_all-offline" $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { $anyFailure = $true }

    Write-Output ""
    Write-Output "=== CI REPLICA SUMMARY (commit=$checkedOut) ==="
    $results | Format-Table -AutoSize
} finally {
    Set-Location $origLoc
    foreach ($k in $savedEnv.Keys) {
        Set-Item "Env:$k" $savedEnv[$k]
    }
    if (-not $savedEnv.ContainsKey("DEMO_MODE")) { Remove-Item "Env:DEMO_MODE" -ErrorAction SilentlyContinue }
    if (-not $savedEnv.ContainsKey("ENVIRONMENT")) { Remove-Item "Env:ENVIRONMENT" -ErrorAction SilentlyContinue }
    if (Test-Path $cloneDir) {
        Write-Output "=== CLEANUP: removing $cloneDir ==="
        Remove-Item -Recurse -Force $cloneDir -ErrorAction SilentlyContinue
        if (Test-Path $cloneDir) {
            Write-Output "WARNING: failed to remove $cloneDir"
        } else {
            Write-Output "Cleanup OK: $cloneDir deleted"
        }
    }
}

if ($anyFailure) {
    exit 1
}
exit 0
