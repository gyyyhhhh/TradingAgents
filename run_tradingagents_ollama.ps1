param(
    [switch]$Checkpoint,
    [switch]$ClearCheckpoints,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$LauncherLog = Join-Path $ProjectRoot "logs\launcher_ollama.log"
$LocalState = Join-Path $ProjectRoot "local_state"
$Model = if ($env:TRADINGAGENTS_OLLAMA_MODEL) { $env:TRADINGAGENTS_OLLAMA_MODEL } else { "qwen3:latest" }
$OllamaBaseUrl = if ($env:OLLAMA_BASE_URL) { $env:OLLAMA_BASE_URL } else { "http://localhost:11434/v1" }

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LauncherLog) | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $LocalState "cache") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $LocalState "logs") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $LocalState "memory") | Out-Null

function Write-SetupHint {
    Write-Host ""
    Write-Host "Ollama is required for no-API-key local mode." -ForegroundColor Yellow
    Write-Host "Install it from: https://ollama.com/download/windows" -ForegroundColor Cyan
    Write-Host "After installing, run this shortcut again."
    Write-Host ""
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Virtual environment not found. Expected: $VenvPython"
}

$ollamaCommand = Get-Command ollama -ErrorAction SilentlyContinue
$ollamaExe = if ($ollamaCommand) { $ollamaCommand.Source } else { Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
if (-not (Test-Path -LiteralPath $ollamaExe)) {
    Write-SetupHint
    Read-Host "Press Enter to close"
    exit 1
}

try {
    Invoke-RestMethod -Uri ($OllamaBaseUrl -replace "/v1$", "/api/tags") -TimeoutSec 2 | Out-Null
} catch {
    Write-Host "Starting Ollama service..." -ForegroundColor Cyan
    Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 4
}

$modelAvailable = $false
try {
    $models = & $ollamaExe list
    $modelBase = $Model.Split(":")[0]
    $modelAvailable = ($models -match [regex]::Escape($Model)) -or ($models -match ("^" + [regex]::Escape($modelBase) + "\s"))
} catch {
    $modelAvailable = $false
}

if (-not $modelAvailable) {
    Write-Host ""
    Write-Host "Local model '$Model' is not installed in Ollama." -ForegroundColor Yellow
    $answer = Read-Host "Pull it now? This can be several GB. Type Y to continue"
    if ($answer.Trim().ToUpperInvariant() -eq "Y") {
        & $ollamaExe pull $Model
    } else {
        Write-Host "Cancelled. You can install it later with: ollama pull $Model"
        Read-Host "Press Enter to close"
        exit 1
    }
}

$env:TRADINGAGENTS_LLM_PROVIDER = "ollama"
$env:TRADINGAGENTS_DEEP_THINK_LLM = $Model
$env:TRADINGAGENTS_QUICK_THINK_LLM = $Model
$env:TRADINGAGENTS_LLM_BACKEND_URL = $OllamaBaseUrl
$env:TRADINGAGENTS_OUTPUT_LANGUAGE = if ($env:TRADINGAGENTS_OUTPUT_LANGUAGE) { $env:TRADINGAGENTS_OUTPUT_LANGUAGE } else { "Chinese" }
$env:TRADINGAGENTS_AUTO_TRANSLATE_TO_CHINESE = if ($env:TRADINGAGENTS_AUTO_TRANSLATE_TO_CHINESE) { $env:TRADINGAGENTS_AUTO_TRANSLATE_TO_CHINESE } else { "1" }
$env:TRADINGAGENTS_MAX_DEBATE_ROUNDS = if ($env:TRADINGAGENTS_MAX_DEBATE_ROUNDS) { $env:TRADINGAGENTS_MAX_DEBATE_ROUNDS } else { "1" }
$env:TRADINGAGENTS_MAX_RISK_ROUNDS = if ($env:TRADINGAGENTS_MAX_RISK_ROUNDS) { $env:TRADINGAGENTS_MAX_RISK_ROUNDS } else { "1" }
$env:TRADINGAGENTS_CACHE_DIR = Join-Path $LocalState "cache"
$env:TRADINGAGENTS_RESULTS_DIR = Join-Path $LocalState "logs"
$env:TRADINGAGENTS_MEMORY_LOG_PATH = Join-Path $LocalState "memory\trading_memory.md"
$env:LANGCHAIN_OPENAI_TCP_KEEPALIVE = "0"

$argsList = @("-m", "cli.main")
if ($Checkpoint) {
    $argsList += "--checkpoint"
}
if ($ClearCheckpoints) {
    $argsList += "--clear-checkpoints"
}
if ($RemainingArgs) {
    $argsList += $RemainingArgs
}

Set-Location -LiteralPath $ProjectRoot
try {
    "===== $(Get-Date -Format s) TradingAgents Ollama launch =====" | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
    "Model=$Model Endpoint=$OllamaBaseUrl" | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
    & $VenvPython @argsList
    $exitCode = if ($LASTEXITCODE -ne $null) { $LASTEXITCODE } else { 0 }
    if ($exitCode -ne 0) {
        Write-Host ""
        Write-Host "TradingAgents exited with code $exitCode." -ForegroundColor Red
        Write-Host "Log saved to: $LauncherLog" -ForegroundColor Yellow
        Read-Host "Press Enter to close"
        exit $exitCode
    }
} catch {
    $_ | Out-String | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
    Write-Host ""
    Write-Host "TradingAgents crashed." -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host "Log saved to: $LauncherLog" -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
}
