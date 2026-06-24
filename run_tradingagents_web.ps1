param(
    [int]$Port = 8799,
    [int[]]$BackupPorts = @(8800, 8801, 8802, 8899, 8999)
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONIOENCODING = "utf-8"
$ProcessPath = [Environment]::GetEnvironmentVariable("Path", "Process")
if ([string]::IsNullOrWhiteSpace($ProcessPath)) {
    $ProcessPath = [Environment]::GetEnvironmentVariable("PATH", "Process")
}
[Environment]::SetEnvironmentVariable("PATH", $null, "Process")
if (-not [string]::IsNullOrWhiteSpace($ProcessPath)) {
    [Environment]::SetEnvironmentVariable("Path", $ProcessPath, "Process")
}

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Virtual environment not found. Expected: $VenvPython"
}

Set-Location -LiteralPath $ProjectRoot

$LocalStateDir = Join-Path $ProjectRoot "local_state"
$CacheDir = Join-Path $LocalStateDir "cache"
$MemoryDir = Join-Path $LocalStateDir "memory"
New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
New-Item -ItemType Directory -Force -Path $MemoryDir | Out-Null
if ([string]::IsNullOrWhiteSpace($env:TRADINGAGENTS_CACHE_DIR)) {
    $env:TRADINGAGENTS_CACHE_DIR = $CacheDir
}
if ([string]::IsNullOrWhiteSpace($env:TRADINGAGENTS_MEMORY_LOG_PATH)) {
    $env:TRADINGAGENTS_MEMORY_LOG_PATH = Join-Path $MemoryDir "trading_memory.md"
}

function Test-LocalPortOpen {
    param([int]$PortToCheck)
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $async = $client.BeginConnect("127.0.0.1", $PortToCheck, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(500)) {
            $client.Close()
            return $false
        }
        $client.EndConnect($async)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

function Get-FirstFreePort {
    param([int[]]$Ports)
    foreach ($Candidate in $Ports) {
        if (-not (Test-LocalPortOpen -PortToCheck $Candidate)) {
            return $Candidate
        }
    }
    return $null
}

function Test-TradingAgentsWebUi {
    param([int]$PortToCheck)
    try {
        $Response = Invoke-RestMethod -Uri "http://127.0.0.1:$PortToCheck/api/doctor" -TimeoutSec 2
        if ($null -eq $Response.doctor) {
            return $false
        }
        $Server = $Response.doctor.server
        $Config = $Response.doctor.config
        return ($null -ne $Server -and $null -ne $Config -and $Server.url -like "http://127.0.0.1:*")
    } catch {
        return $false
    }
}

function Open-WebUi {
    param([string]$Address)
    try {
        $browser = [System.Diagnostics.ProcessStartInfo]::new($Address)
        $browser.UseShellExecute = $true
        [System.Diagnostics.Process]::Start($browser) | Out-Null
    } catch {
        Write-Host "Open this URL in your browser: $Address" -ForegroundColor Yellow
    }
}

$PortCandidates = @($Port) + $BackupPorts | Select-Object -Unique

$RunningPort = $null
foreach ($Candidate in $PortCandidates) {
    if (Test-TradingAgentsWebUi -PortToCheck $Candidate) {
        $RunningPort = $Candidate
        break
    }
}

if ($null -ne $RunningPort) {
    $Url = "http://127.0.0.1:$RunningPort"
    Write-Host ""
    Write-Host "TradingAgents Web UI is already running" -ForegroundColor Cyan
    Write-Host "URL: $Url"
    Open-WebUi -Address $Url
    return
}

$SelectedPort = Get-FirstFreePort -Ports $PortCandidates
if ($null -eq $SelectedPort) {
    throw "No free web UI port found. Tried: $($PortCandidates -join ', ')"
}
$env:TRADINGAGENTS_WEB_PORT = "$SelectedPort"
$env:TRADINGAGENTS_WEB_PORTS = ($PortCandidates -join ",")
$Url = "http://127.0.0.1:$SelectedPort"
$LogDir = Join-Path $ProjectRoot "webui\.jobs"
$OutLog = Join-Path $LogDir "webui_stdout.log"
$ErrLog = Join-Path $LogDir "webui_stderr.log"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Write-Host ""
Write-Host "TradingAgents Web UI" -ForegroundColor Cyan
Write-Host "URL: $Url"
if ($SelectedPort -ne $Port) {
    Write-Host "Default port $Port is busy; using backup port $SelectedPort." -ForegroundColor Yellow
}
Write-Host "Starting backend service..."

$Process = Start-Process `
    -FilePath $VenvPython `
    -ArgumentList @("-B", "-m", "webui.server") `
    -WorkingDirectory $ProjectRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog `
    -PassThru

$ReadyPort = $null
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    foreach ($Candidate in $PortCandidates) {
        if (Test-TradingAgentsWebUi -PortToCheck $Candidate) {
            $ReadyPort = $Candidate
            break
        }
    }
    if ($null -ne $ReadyPort) {
        break
    }
    if ($Process.HasExited) {
        break
    }
}

if ($null -eq $ReadyPort) {
    Write-Host "启动失败。错误日志：" -ForegroundColor Red
    Write-Host $ErrLog
    if (Test-Path -LiteralPath $ErrLog) {
        Get-Content -LiteralPath $ErrLog -Tail 40
    }
    throw "TradingAgents Web UI backend did not start."
}

$Url = "http://127.0.0.1:$ReadyPort"
Write-Host "Started. URL: $Url" -ForegroundColor Green
Open-WebUi -Address $Url
