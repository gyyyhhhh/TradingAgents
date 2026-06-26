param(
    [string]$Python = "",
    [string]$TradeDate = "2026-06-18",
    [int]$ModeTimeoutSeconds = 600,
    [switch]$SkipLiveApi,
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $Python) {
    $VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $VenvPython) {
        $Python = $VenvPython
    } else {
        $Python = "python"
    }
}

if (-not $OutputDir) {
    $Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $OutputDir = Join-Path $RepoRoot "reports\validation_goal_$Stamp"
}

New-Item -ItemType Directory -Force $OutputDir | Out-Null
$env:PYTHONPATH = [string]$RepoRoot
Push-Location $RepoRoot

function Invoke-Logged {
    param(
        [string]$Name,
        [string]$LogPath,
        [scriptblock]$Command
    )
    Write-Host "== $Name =="
    try {
        & $Command 2>&1 | Tee-Object -FilePath $LogPath | Out-Host
        $ExitCode = $LASTEXITCODE
    } catch {
        $_ | Out-String | Tee-Object -FilePath $LogPath | Out-Host
        $ExitCode = 1
    }
    if ($null -eq $ExitCode) {
        $ExitCode = 0
    }
    Write-Host "$Name exit code: $ExitCode"
    return [int]$ExitCode
}

$TestLog = Join-Path $OutputDir "pytest_validation.log"
$TestExit = Invoke-Logged "targeted pytest" $TestLog {
    & $Python -m pytest `
        tests\test_structured_agents.py `
        tests\test_recommender_pipeline.py `
        tests\test_trade_committee.py `
        tests\test_market_prefetch.py `
        tests\test_news_prefetch.py `
        tests\test_portfolio_risk.py `
        tests\test_candidate_ranker_scoring.py `
        tests\test_structured_emulation_strict_keys.py `
        tests\test_schema_mode_matrix_summary.py `
        tests\test_trade_committee_metrics.py `
        tests\test_recommendation_report_portfolio_risk.py `
        tests\test_audit_validation_goal.py `
        tests\test_validation_goal_script_static.py `
        tests\test_regression_suite_script_static.py `
        -q
}

$HealthExit = 0
$HealthLog = Join-Path $OutputDir "llm_health.log"
if (-not $SkipLiveApi) {
    $HealthExit = Invoke-Logged "llm health preflight" $HealthLog {
        & $Python scripts\check_llm_health.py --timeout-seconds 60
    }
}

$MatrixDir = Join-Path $OutputDir "schema_mode_matrix"
$MatrixLog = Join-Path $OutputDir "schema_mode_matrix.log"
$MatrixExit = 0
if ($SkipLiveApi) {
    Write-Host "Skipping live API matrix by request."
    $ExistingMatrix = Join-Path $RepoRoot "reports\schema_mode_matrix_live_9x60s\matrix_summary.json"
    if (-not (Test-Path $ExistingMatrix)) {
        $ExistingMatrix = Get-ChildItem -LiteralPath (Join-Path $RepoRoot "reports") -Recurse -Filter "matrix_summary.json" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -like "*schema_mode_matrix*" } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1 -ExpandProperty FullName
    }
    if ($ExistingMatrix -and (Test-Path -LiteralPath $ExistingMatrix)) {
        New-Item -ItemType Directory -Force $MatrixDir | Out-Null
        Copy-Item $ExistingMatrix (Join-Path $MatrixDir "matrix_summary.json") -Force
    }
} elseif ($HealthExit -ne 0) {
    Write-Host "Skipping live compact/full matrix because LLM health preflight failed."
    $MatrixExit = $HealthExit
} else {
    $MatrixExit = Invoke-Logged "live compact/full matrix" $MatrixLog {
        & $Python scripts\run_schema_mode_matrix.py `
            --groups all `
            --market us `
            --trade-date $TradeDate `
            --horizon swing `
            --top-k 1 `
            --risk-level balanced `
            --candidate-analysis-depth quick `
            --research-depth 1 `
            --modes both `
            --mode-timeout-seconds $ModeTimeoutSeconds `
            --output-dir $MatrixDir
    }
}

$MatrixSummary = Join-Path $MatrixDir "matrix_summary.json"
$AuditJson = Join-Path $OutputDir "validation_goal_audit.json"
$AuditMd = Join-Path $OutputDir "validation_goal_audit.md"
$AuditLog = Join-Path $OutputDir "validation_goal_audit.log"
$AuditExit = Invoke-Logged "validation goal audit" $AuditLog {
    & $Python scripts\audit_validation_goal.py `
        --matrix-summary $MatrixSummary `
        --llm-health-log $HealthLog `
        --output-json $AuditJson `
        --output-md $AuditMd
}

$Summary = [ordered]@{
    output_dir = [string]$OutputDir
    pytest_exit = $TestExit
    llm_health_exit = $HealthExit
    llm_health_log = [string]$HealthLog
    matrix_exit = $MatrixExit
    audit_exit = $AuditExit
    matrix_summary = [string]$MatrixSummary
    audit_json = [string]$AuditJson
    audit_markdown = [string]$AuditMd
}
$SummaryPath = Join-Path $OutputDir "validation_goal_summary.json"
$Summary | ConvertTo-Json -Depth 4 | Set-Content -Path $SummaryPath -Encoding UTF8

Write-Host "Summary: $SummaryPath"
if ($TestExit -ne 0 -or $HealthExit -ne 0 -or $MatrixExit -ne 0 -or $AuditExit -ne 0) {
    Pop-Location
    exit 1
}
Pop-Location
exit 0
