param(
    [switch]$Checkpoint,
    [switch]$ClearCheckpoints,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONIOENCODING = "utf-8"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $ProjectRoot ".env"
$LauncherLog = Join-Path $ProjectRoot "logs\launcher_api.log"

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LauncherLog) | Out-Null

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Virtual environment not found. Expected: $VenvPython"
}

if (Test-Path -LiteralPath $EnvFile) {
    Get-Content -LiteralPath $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -eq "" -or $line.StartsWith("#") -or -not $line.Contains("=")) {
            return
        }

        $parts = $line.Split("=", 2)
        $name = $parts[0].Trim()
        $value = $parts[1].Trim().Trim('"').Trim("'")
        if ($name -ne "" -and $value -ne "") {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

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
    "===== $(Get-Date -Format s) TradingAgents API launch =====" | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
    "Provider=$env:TRADINGAGENTS_LLM_PROVIDER Model=$env:TRADINGAGENTS_QUICK_THINK_LLM Endpoint=$env:TRADINGAGENTS_LLM_BACKEND_URL" | Add-Content -LiteralPath $LauncherLog -Encoding UTF8

    Write-Host ""
    Write-Host "TradingAgents API mode" -ForegroundColor Cyan
    Write-Host "Provider: $env:TRADINGAGENTS_LLM_PROVIDER"
    Write-Host "Model: $env:TRADINGAGENTS_QUICK_THINK_LLM"
    Write-Host "Endpoint: $env:TRADINGAGENTS_LLM_BACKEND_URL"
    $ApiKey = if ($env:TRADINGAGENTS_LLM_PROVIDER -eq "openai-compatible") { $env:OPENAI_API_KEY } else { $env:DEEPSEEK_API_KEY }
    $ApiKeyName = if ($env:TRADINGAGENTS_LLM_PROVIDER -eq "openai-compatible") { "OPENAI_API_KEY" } else { "DEEPSEEK_API_KEY" }
    if ($ApiKey) {
        $suffix = if ($ApiKey.Length -ge 4) { $ApiKey.Substring($ApiKey.Length - 4) } else { "****" }
        Write-Host "$ApiKeyName loaded: yes, suffix=$suffix"
    } else {
        Write-Host "$ApiKeyName loaded: no" -ForegroundColor Yellow
    }

    if ($env:TRADINGAGENTS_LLM_BACKEND_URL -and $ApiKey) {
        $modelsUrl = $env:TRADINGAGENTS_LLM_BACKEND_URL.TrimEnd("/") + "/models"
        try {
            Invoke-RestMethod -Method Get -Uri $modelsUrl -Headers @{ Authorization = "Bearer $ApiKey" } -TimeoutSec 20 | Out-Null
            Write-Host "API authentication check: OK" -ForegroundColor Green
        } catch {
            $message = $_.Exception.Message
            if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
                $message = $_.ErrorDetails.Message
            }
            "API auth check failed: $message" | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
            Write-Host ""
            Write-Host "API authentication check failed; continuing anyway." -ForegroundColor Yellow
            Write-Host $message -ForegroundColor Yellow
            Write-Host "If the next LLM call also fails, regenerate/copy the API token key from the New API token page." -ForegroundColor Yellow
            Write-Host "Log saved to: $LauncherLog" -ForegroundColor Yellow
        }
    }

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
