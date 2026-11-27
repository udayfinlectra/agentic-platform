<#
Installs the scanners and checkers the delivery and release stages use. Safe to re-run: installed tools are skipped.

    powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1            # everything
    powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1 -Only tflint,k6
    powershell -ExecutionPolicy Bypass -File scripts\install-tools.ps1 -Check     # report only, install nothing

Where things go
  winget (per user): tflint, actionlint, trivy, k6, gitleaks, act
  Python tools venv (config/delivery.yaml -> tools.venv, default D:\GIT\.agentic-tools): checkov, semgrep, bandit
     kept apart from the platform .venv so their pinned dependencies never clash with Langflow's
  Docker images: zaproxy/zap-stable (OWASP ZAP baseline scan); needs Docker Desktop running

The platform finds the venv tools without PATH changes (platform_core/tools.py -> find_tool).
#>
param(
    [string[]]$Only = @(),
    [switch]$Check,
    [string]$ToolsVenv = ""
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot

if (-not $ToolsVenv) {
    $line = Select-String -Path (Join-Path $Root "config\delivery.yaml") -Pattern '^\s*venv:\s*(.+)$' | Select-Object -First 1
    $ToolsVenv = if ($line) { $line.Matches[0].Groups[1].Value.Trim().Trim('"') } else { "D:\GIT\.agentic-tools" }
}

$Winget = @(
    @{ Name = "tflint";     Id = "TerraformLinters.tflint"; Exe = "tflint" },
    @{ Name = "actionlint"; Id = "rhysd.actionlint";        Exe = "actionlint" },
    @{ Name = "trivy";      Id = "AquaSecurity.Trivy";      Exe = "trivy" },
    @{ Name = "k6";         Id = "GrafanaLabs.k6";          Exe = "k6" },
    @{ Name = "gitleaks";   Id = "Gitleaks.Gitleaks";       Exe = "gitleaks" },
    @{ Name = "act";        Id = "nektos.act";              Exe = "act" }
)
$Pip = @(
    @{ Name = "checkov"; Package = "checkov"; Exe = "checkov" },
    @{ Name = "semgrep"; Package = "semgrep"; Exe = "semgrep" },
    @{ Name = "bandit";  Package = "bandit";  Exe = "bandit" }
)
$Images = @(
    @{ Name = "zap"; Image = "zaproxy/zap-stable" }
)

function Want($name) { return ($Only.Count -eq 0) -or ($Only -contains $name) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
$Report = @()

foreach ($t in $Winget) {
    if (-not (Want $t.Name)) { continue }
    if (Get-Command $t.Exe -ErrorAction SilentlyContinue) { $Report += "$($t.Name): already installed"; continue }
    if ($Check) { $Report += "$($t.Name): missing (winget $($t.Id))"; continue }
    Write-Host "Installing $($t.Name) ($($t.Id))..."
    winget install --id $t.Id --exact --silent --scope user --accept-package-agreements --accept-source-agreements | Out-Host
    if ($LASTEXITCODE -ne 0) {
        # some packages only offer a machine-wide installer
        winget install --id $t.Id --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    }
    Refresh-Path
    $Report += if (Get-Command $t.Exe -ErrorAction SilentlyContinue) { "$($t.Name): installed" } else { "$($t.Name): installed, open a new terminal so PATH picks it up (exit $LASTEXITCODE)" }
}

$venvPython = Join-Path $ToolsVenv "Scripts\python.exe"
$pipWanted = $Pip | Where-Object { Want $_.Name }
if ($pipWanted) {
    if (-not (Test-Path $venvPython)) {
        if ($Check) { $Report += "tools venv: missing ($ToolsVenv)" }
        else {
            $py = (Get-Command py -ErrorAction SilentlyContinue)
            if ($py) { & py -3.13 -m venv $ToolsVenv 2>$null; if ($LASTEXITCODE -ne 0) { & py -3 -m venv $ToolsVenv } }
            else { & python -m venv $ToolsVenv }
            & $venvPython -m pip install --quiet --upgrade pip | Out-Host
        }
    }
    foreach ($t in $pipWanted) {
        # checked by package, not launcher: checkov's Windows launcher is a .cmd that the platform bypasses
        # (it runs `<tools venv python> -m checkov.main`, see platform_core/tools.py -> tool_command)
        $present = $false
        if (Test-Path $venvPython) { & $venvPython -m pip show $t.Package *> $null; $present = ($LASTEXITCODE -eq 0) }
        if ($present) { $Report += "$($t.Name): already installed ($ToolsVenv)"; continue }
        if ($Check) { $Report += "$($t.Name): missing (pip $($t.Package) into $ToolsVenv)"; continue }
        Write-Host "Installing $($t.Name) into $ToolsVenv..."
        & $venvPython -m pip install --quiet $t.Package | Out-Host
        & $venvPython -m pip show $t.Package *> $null
        $Report += if ($LASTEXITCODE -eq 0) { "$($t.Name): installed ($ToolsVenv)" } else { "$($t.Name): pip install failed (exit $LASTEXITCODE)" }
    }
}

foreach ($i in $Images) {
    if (-not (Want $i.Name)) { continue }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { $Report += "$($i.Name): docker not installed"; continue }
    docker info --format "{{.ServerVersion}}" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { $Report += "$($i.Name): Docker Desktop is not running; start it and re-run with -Only $($i.Name)"; continue }
    docker image inspect $i.Image 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $Report += "$($i.Name): image $($i.Image) present"; continue }
    if ($Check) { $Report += "$($i.Name): image $($i.Image) missing"; continue }
    Write-Host "Pulling $($i.Image)..."
    docker pull $i.Image | Out-Host
    $Report += if ($LASTEXITCODE -eq 0) { "$($i.Name): pulled $($i.Image)" } else { "$($i.Name): pull failed" }
}

Write-Host ""
Write-Host "Tool status"
$Report | ForEach-Object { Write-Host "  $_" }
