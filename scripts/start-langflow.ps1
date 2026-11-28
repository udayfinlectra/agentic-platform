<#
Starts Langflow for agentic-platform with the settings in .env.

    powershell -ExecutionPolicy Bypass -File scripts\start-langflow.ps1

- Sets PYTHONPATH to the repo, so Langflow can load the platform nodes (without it: "No module named 'platform_core'").
- Refuses to start a second copy when port 7860 is already in use (two Langflows on one database is unsafe;
  Langflow would otherwise silently move to 7861).
- Keep this window open; Ctrl+C stops Langflow. Then upload the flows once: python -m platform_core.langflow.setup
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path (Join-Path $Root ".env"))) {
    Write-Host "No .env found. Create it first: Copy-Item .env.example .env; notepad .env" -ForegroundColor Yellow
    exit 1
}
$port = 7860
$line = Select-String -Path (Join-Path $Root ".env") -Pattern '^\s*LANGFLOW_PORT\s*=\s*(\d+)' | Select-Object -First 1
if ($line) { $port = [int]$line.Matches[0].Groups[1].Value }

$busy = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $owner = (Get-Process -Id $busy[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName
    Write-Host "Port $port is already in use (process: $owner, id $($busy[0].OwningProcess))." -ForegroundColor Yellow
    Write-Host "Langflow is probably running already: open http://127.0.0.1:$port . Stop that one first to restart it."
    exit 1
}

$env:PYTHONPATH = $Root
Write-Host "Starting Langflow on http://127.0.0.1:$port (Ctrl+C to stop)..."
& (Join-Path $Root ".venv\Scripts\langflow.exe") run --env-file (Join-Path $Root ".env")
