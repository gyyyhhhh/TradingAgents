param(
    [string]$Python = "",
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
    $OutputDir = Join-Path $RepoRoot "local_state\performance_tracker_validation_$Stamp"
}

New-Item -ItemType Directory -Force $OutputDir | Out-Null
$env:PYTHONPATH = [string]$RepoRoot
Push-Location $RepoRoot

Write-Host "== targeted performance tracker pytest =="
& $Python -m pytest `
    tests\test_performance_tracker_schemas.py `
    tests\test_recommendation_store.py `
    tests\test_outcome_calculator.py `
    tests\test_benchmark_calculator.py `
    tests\test_performance_tracker_pipeline.py `
    -q
$TestExit = $LASTEXITCODE
if ($TestExit -ne 0) {
    Pop-Location
    exit $TestExit
}

Write-Host "== performance tracker smoke =="
$SmokeDir = Join-Path $OutputDir "smoke"
New-Item -ItemType Directory -Force $SmokeDir | Out-Null
$RecommendationJson = Join-Path $SmokeDir "recommendation.json"
$PriceCsv = Join-Path $SmokeDir "prices.csv"
$EvalDir = Join-Path $SmokeDir "evaluation"

@'
{
  "market": "us_equity",
  "trade_date": "2026-06-18",
  "horizon": "swing",
  "risk_level": "balanced",
  "recommendations": [
    {
      "symbol": "NVDA",
      "action": "BUY",
      "rank": 1,
      "final_score": 88.0,
      "confidence": 0.8,
      "position": "8%",
      "reference_price": 100.0,
      "stop_loss_price": "95",
      "take_profit": "112",
      "sector": "semiconductor",
      "core_reasons": ["mock strong factor"],
      "main_risks": ["mock valuation risk"]
    }
  ]
}
'@ | Set-Content -Path $RecommendationJson -Encoding UTF8

@'
date,symbol,close,high,low
2026-06-18,NVDA,100,101,99
2026-06-19,NVDA,102,103,101
2026-06-22,NVDA,104,105,103
2026-06-23,NVDA,105,106,104
2026-06-24,NVDA,106,107,105
2026-06-25,NVDA,108,109,107
2026-06-26,NVDA,109,110,108
2026-06-29,NVDA,110,111,109
2026-06-30,NVDA,111,112,110
2026-07-01,NVDA,112,113,111
2026-07-02,NVDA,113,114,112
2026-07-03,NVDA,114,115,113
2026-07-06,NVDA,115,116,114
2026-07-07,NVDA,116,117,115
2026-07-08,NVDA,117,118,116
2026-07-09,NVDA,118,119,117
2026-07-10,NVDA,119,120,118
2026-07-13,NVDA,120,121,119
2026-07-14,NVDA,121,122,120
2026-07-15,NVDA,122,123,121
2026-07-16,NVDA,123,124,122
2026-06-18,SPY,100,100,100
2026-06-19,SPY,101,101,101
2026-06-22,SPY,101,101,101
2026-06-23,SPY,102,102,102
2026-06-24,SPY,102,102,102
2026-06-25,SPY,103,103,103
2026-06-26,SPY,103,103,103
2026-06-29,SPY,104,104,104
2026-06-30,SPY,104,104,104
2026-07-01,SPY,105,105,105
2026-07-02,SPY,105,105,105
2026-07-03,SPY,106,106,106
2026-07-06,SPY,106,106,106
2026-07-07,SPY,107,107,107
2026-07-08,SPY,107,107,107
2026-07-09,SPY,108,108,108
2026-07-10,SPY,108,108,108
2026-07-13,SPY,109,109,109
2026-07-14,SPY,109,109,109
2026-07-15,SPY,110,110,110
2026-07-16,SPY,110,110,110
'@ | Set-Content -Path $PriceCsv -Encoding UTF8

& $Python scripts\evaluate_recommendation_performance.py `
    --recommendation-json $RecommendationJson `
    --price-csv $PriceCsv `
    --tracking-dir $OutputDir `
    --output-dir $EvalDir
$SmokeExit = $LASTEXITCODE
if ($SmokeExit -ne 0) {
    Pop-Location
    exit $SmokeExit
}

Write-Host "Summary: $(Join-Path $EvalDir 'performance_summary.json')"
Write-Host "Report: $(Join-Path $EvalDir 'performance_report.md')"
Pop-Location
exit 0
