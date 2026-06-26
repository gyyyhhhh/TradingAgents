param(
    [string]$Python = "",
    [string]$TradeDate = "2026-06-18",
    [int]$ModeTimeoutSeconds = 600,
    [switch]$SkipLiveApi,
    [string]$OutputDir = "",
    [string]$StableBaseline = "recommender-afml-schema-v1",
    [double]$MaxActionDriftRate = 0.0,
    [double]$MaxFallbackRate = 0.0,
    [int]$MaxTimeoutEvents = 0,
    [int]$MaxStructuredFailures = 0,
    [int]$MaxMissingFieldFailures = 0,
    [int]$MaxMissingFieldIssues = 3,
    [int]$MaxStructuredRepairFailures = 0,
    [int64]$MaxTotalTokens = 0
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
    $OutputDir = Join-Path $RepoRoot "reports\regression_suite_$Stamp"
}

New-Item -ItemType Directory -Force $OutputDir | Out-Null
$ValidationDir = Join-Path $OutputDir "validation_goal"
$ValidationScript = Join-Path $PSScriptRoot "run_validation_goal.ps1"

$ValidationArgs = @(
    "-ExecutionPolicy", "Bypass",
    "-File", $ValidationScript,
    "-Python", $Python,
    "-TradeDate", $TradeDate,
    "-ModeTimeoutSeconds", $ModeTimeoutSeconds,
    "-OutputDir", $ValidationDir
)
if ($SkipLiveApi) {
    $ValidationArgs += "-SkipLiveApi"
}

Write-Host "== regression validation =="
& powershell @ValidationArgs
$ValidationExit = $LASTEXITCODE

$MatrixSummaryPath = Join-Path $ValidationDir "schema_mode_matrix\matrix_summary.json"
$ValidationSummaryPath = Join-Path $ValidationDir "validation_goal_summary.json"
$AuditJsonPath = Join-Path $ValidationDir "validation_goal_audit.json"
$RegressionSummaryPath = Join-Path $OutputDir "regression_summary.json"
$RegressionMarkdownPath = Join-Path $OutputDir "regression_summary.md"

function New-Check {
    param(
        [string]$Name,
        [bool]$Passed,
        [string]$Expected,
        [object]$Actual
    )
    [ordered]@{
        name = $Name
        passed = $Passed
        expected = $Expected
        actual = $Actual
    }
}

$Checks = New-Object System.Collections.Generic.List[object]
$Matrix = $null
$Totals = $null
$Audit = $null
$ValidationSummary = $null

if (Test-Path $MatrixSummaryPath) {
    $Matrix = Get-Content -LiteralPath $MatrixSummaryPath -Raw | ConvertFrom-Json
    $Totals = $Matrix.totals
}
if (Test-Path $AuditJsonPath) {
    $Audit = Get-Content -LiteralPath $AuditJsonPath -Raw | ConvertFrom-Json
}
if (Test-Path $ValidationSummaryPath) {
    $ValidationSummary = Get-Content -LiteralPath $ValidationSummaryPath -Raw | ConvertFrom-Json
}

$Checks.Add((New-Check "validation_exit" ($ValidationExit -eq 0) "0" $ValidationExit))
$Checks.Add((New-Check "llm_health_exit" ([bool]$SkipLiveApi -or ($null -ne $ValidationSummary -and [int]$ValidationSummary.llm_health_exit -eq 0)) "0 before live matrix" $(if ($SkipLiveApi) { "skipped" } elseif ($null -eq $ValidationSummary) { "missing" } else { $ValidationSummary.llm_health_exit })))
$Checks.Add((New-Check "audit_complete" ($null -ne $Audit -and [bool]$Audit.complete) "true" $(if ($null -eq $Audit) { "missing" } else { $Audit.complete })))

if ($null -eq $Totals) {
    $Checks.Add((New-Check "matrix_summary" $false "present" "missing"))
} else {
    $Checks.Add((New-Check "mode_runs" ([int]$Totals.mode_runs -eq 6) "6 compact/full benchmark runs" $Totals.mode_runs))
    $Checks.Add((New-Check "ok_mode_runs" ([int]$Totals.ok_mode_runs -eq [int]$Totals.mode_runs) "all mode runs ok" "$($Totals.ok_mode_runs)/$($Totals.mode_runs)"))
    $Checks.Add((New-Check "report_completion_rate" ([double]$Totals.report_completion_rate -eq 1.0) "1.0" $Totals.report_completion_rate))
    $Checks.Add((New-Check "timeout_events" ([int]$Totals.timeout_events -le $MaxTimeoutEvents) "<= $MaxTimeoutEvents" $Totals.timeout_events))
    $Checks.Add((New-Check "structured_failures" ([int]$Totals.structured_failures -le $MaxStructuredFailures) "<= $MaxStructuredFailures" $Totals.structured_failures))
    $Checks.Add((New-Check "structured_missing_field_failures" ([int]$Totals.structured_missing_field_failures -le $MaxMissingFieldFailures) "<= $MaxMissingFieldFailures" $Totals.structured_missing_field_failures))
    $Checks.Add((New-Check "structured_repair_failures" ([int]$Totals.structured_repair_failures -le $MaxStructuredRepairFailures) "<= $MaxStructuredRepairFailures" $Totals.structured_repair_failures))
    $Checks.Add((New-Check "missing_field_issue_count" ([int]$Totals.missing_field_issue_count -le $MaxMissingFieldIssues) "<= $MaxMissingFieldIssues" $Totals.missing_field_issue_count))
    $Checks.Add((New-Check "fallback_rate" ([double]$Totals.fallback_rate -le $MaxFallbackRate) "<= $MaxFallbackRate" $Totals.fallback_rate))
    $Checks.Add((New-Check "action_drift_rate" ([double]$Totals.action_drift_rate -le $MaxActionDriftRate) "<= $MaxActionDriftRate" $Totals.action_drift_rate))
    if ($MaxTotalTokens -gt 0) {
        $Checks.Add((New-Check "total_tokens" ([int64]$Totals.total_tokens -le $MaxTotalTokens) "<= $MaxTotalTokens" $Totals.total_tokens))
    }
}

$Complete = $true
foreach ($Check in $Checks) {
    if (-not [bool]$Check.passed) {
        $Complete = $false
        break
    }
}

$Result = [ordered]@{
    stable_baseline = $StableBaseline
    complete = $Complete
    generated_at = (Get-Date).ToString("o")
    input = [ordered]@{
        trade_date = $TradeDate
        mode_timeout_seconds = $ModeTimeoutSeconds
        skip_live_api = [bool]$SkipLiveApi
        benchmark_groups = [ordered]@{
            us_growth = "NVDA,MSFT,TSLA"
            etf_beta = "SPY,QQQ,SOXL"
            style_mix = "AMZN,PG,CAT"
        }
    }
    validation_exit = $ValidationExit
    llm_health_exit = $(if ($null -eq $ValidationSummary) { $null } else { $ValidationSummary.llm_health_exit })
    llm_health_log = $(if ($null -eq $ValidationSummary) { $null } else { $ValidationSummary.llm_health_log })
    validation_summary = [string]$ValidationSummaryPath
    matrix_summary = [string]$MatrixSummaryPath
    audit_json = [string]$AuditJsonPath
    checks = $Checks
    totals = $Totals
}

$Result | ConvertTo-Json -Depth 8 | Set-Content -Path $RegressionSummaryPath -Encoding UTF8

$Markdown = New-Object System.Collections.Generic.List[string]
$Markdown.Add("# Regression Suite Summary")
$Markdown.Add("")
$Markdown.Add("- Stable baseline: ``$StableBaseline``")
$Markdown.Add("- Complete: ``$Complete``")
$Markdown.Add("- Validation summary: ``$ValidationSummaryPath``")
$Markdown.Add("- Matrix summary: ``$MatrixSummaryPath``")
$Markdown.Add("")
$Markdown.Add("| Check | Passed | Expected | Actual |")
$Markdown.Add("|---|---:|---|---|")
foreach ($Check in $Checks) {
    $Markdown.Add("| $($Check.name) | $($Check.passed) | $($Check.expected) | $($Check.actual) |")
}
$Markdown -join "`n" | Set-Content -Path $RegressionMarkdownPath -Encoding UTF8

Write-Host "Regression summary: $RegressionSummaryPath"
if (-not $Complete) {
    exit 1
}
exit 0
