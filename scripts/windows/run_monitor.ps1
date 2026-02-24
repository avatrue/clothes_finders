param(
    [string]$ProjectDir = (Resolve-Path "$PSScriptRoot\..\..").Path,
    [string]$Host = "0.0.0.0",
    [int]$Port = 8000,
    [int]$RestartDelaySeconds = 5
)

$ErrorActionPreference = "Stop"

$pythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $pythonExe)) {
    throw "Python virtual environment not found: $pythonExe"
}

$logDir = Join-Path $ProjectDir "data\logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

$runtimeLog = Join-Path $logDir "monitor.runtime.log"
$supervisorLog = Join-Path $logDir "monitor.supervisor.log"

while ($true) {
    $started = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $supervisorLog -Value "[$started] starting uvicorn host=$Host port=$Port"

    Push-Location $ProjectDir
    try {
        & $pythonExe -m uvicorn app.main:app --host $Host --port $Port *>> $runtimeLog
        $exitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }

    $ended = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $supervisorLog -Value "[$ended] uvicorn exited code=$exitCode, restarting in ${RestartDelaySeconds}s"
    Start-Sleep -Seconds $RestartDelaySeconds
}
