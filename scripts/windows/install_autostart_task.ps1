param(
    [string]$ProjectDir = (Resolve-Path "$PSScriptRoot\..\..").Path,
    [string]$TaskName = "ClothesFindersMonitor",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $current = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $current.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run this script in an Administrator PowerShell."
    }
}

Assert-Admin

Push-Location $ProjectDir
try {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw "'py' launcher not found. Install Python 3 first."
    }

    if (-not (Test-Path ".venv\Scripts\python.exe")) {
        py -3 -m venv .venv
    }

    & ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
    & ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt

    if (-not (Test-Path ".env")) {
        Copy-Item ".env.example" ".env"
    }
}
finally {
    Pop-Location
}

$scriptPath = Join-Path $ProjectDir "scripts\windows\run_monitor.ps1"
if (-not (Test-Path $scriptPath)) {
    throw "run script not found: $scriptPath"
}

$firewallRule = "ClothesFindersMonitor-8000"
if (-not (Get-NetFirewallRule -DisplayName $firewallRule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule `
        -DisplayName $firewallRule `
        -Direction Inbound `
        -Action Allow `
        -Protocol TCP `
        -LocalPort $Port | Out-Null
}

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`" -ProjectDir `"$ProjectDir`" -Port $Port"

$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -AtLogOn)
)

$principal = New-ScheduledTaskPrincipal `
    -UserId "SYSTEM" `
    -RunLevel Highest `
    -LogonType ServiceAccount

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

$task = New-ScheduledTask `
    -Action $action `
    -Trigger $triggers `
    -Principal $principal `
    -Settings $settings `
    -Description "Run Clothes Finders monitor at startup and auto-restart on failures."

Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "Installed scheduled task: $TaskName"
Write-Host "Edit env file: $ProjectDir\.env"
Write-Host "Open dashboard: http://127.0.0.1:$Port"
