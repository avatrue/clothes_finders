param(
    [string]$TaskName = "ClothesFindersMonitor",
    [string]$FirewallRuleName = "ClothesFindersMonitor-8000"
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $current = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $current.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run this script in an Administrator PowerShell."
    }
}

Assert-Admin

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task: $TaskName"
}
else {
    Write-Host "Task not found: $TaskName"
}

if (Get-NetFirewallRule -DisplayName $FirewallRuleName -ErrorAction SilentlyContinue) {
    Remove-NetFirewallRule -DisplayName $FirewallRuleName
    Write-Host "Removed firewall rule: $FirewallRuleName"
}
else {
    Write-Host "Firewall rule not found: $FirewallRuleName"
}
