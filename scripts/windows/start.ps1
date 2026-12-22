param([switch]$NoBrowser)

. (Join-Path $PSScriptRoot 'common.ps1')

$ReadyTimeoutSeconds = 120
$NightStudioUrl = "http://127.0.0.1:$NightStudioPort/"

function Assert-Ready {
    foreach ($file in $SettingsFile, $ClipFarm, $Node, $PgCtl, (Join-Path $NightStudio 'dist\index.html')) {
        if (-not (Test-Path -LiteralPath $file)) { throw 'ClipFarm is not installed yet. Run install.cmd first.' }
    }
    Stop-Leftovers
    if (Test-Port $ApiPort) { throw "Another program is using port $ApiPort. Close it, then try again." }
}

function Start-NightStudio {
    $output = Join-Path $LogRoot 'night-studio.log'
    $errors = Join-Path $LogRoot 'night-studio-errors.log'
    $process = Start-Process -FilePath $Node -ArgumentList 'server/start.ts' -WorkingDirectory $NightStudio `
        -WindowStyle Hidden -RedirectStandardOutput $output -RedirectStandardError $errors -PassThru
    $null = $process.Handle
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        $line = Get-Content -LiteralPath $output -ErrorAction SilentlyContinue |
            Where-Object { $_ -like 'One-time sign-in code:*' }
        if ($line) { return @{ Process = $process; Code = $line.Split(':')[1].Trim() } }
        if ($process.HasExited) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $process.HasExited) { $process.Kill() }
    throw "Night Studio did not start. See $errors."
}

function Wait-Api($Process) {
    $deadline = (Get-Date).AddSeconds($ReadyTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) { throw 'ClipFarm stopped while starting. The reason is shown above.' }
        try {
            $null = Invoke-WebRequest -Uri "http://127.0.0.1:$ApiPort/health/ready" -UseBasicParsing -TimeoutSec 5
            return
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    throw "ClipFarm was not ready after $ReadyTimeoutSeconds seconds."
}

function Show-SignIn([string]$Code) {
    try {
        Set-Clipboard -Value $Code
        $hint = 'It is already copied, so you can paste it.'
    } catch {
        $hint = 'Copy it into the sign-in page.'
    }
    Write-Host ''
    Write-Host "ClipFarm is running at $NightStudioUrl" -ForegroundColor Green
    Write-Host "Sign-in code: $Code" -ForegroundColor Green
    Write-Host $hint
    Write-Host 'The code works once. To sign in again, restart ClipFarm.'
    Write-Host 'Keep this window open. Press Ctrl+C here to stop ClipFarm.'
    Write-Host ''
}

$singleRun = $null
$studio = $null
$api = $null
$databaseStarted = $false
$failed = $false
try {
    $singleRun = Enter-SingleRun
    Assert-Ready
    Add-ToolsToPath
    $env:CLIPFARM_API_TOKEN = Read-Setting 'CLIPFARM_API_TOKEN'
    Write-Host 'Starting ClipFarm...'
    $databaseStarted = $true
    Start-Database
    $studio = Start-NightStudio
    $api = Start-Process -FilePath $ClipFarm -ArgumentList 'start' -WorkingDirectory $DataRoot -NoNewWindow -PassThru
    $null = $api.Handle
    Wait-Api $api
    Show-SignIn $studio.Code
    if (-not $NoBrowser) { Start-Process $NightStudioUrl }
    while (-not $api.HasExited) { Start-Sleep -Milliseconds 500 }
    throw 'ClipFarm stopped unexpectedly. The reason is shown above.'
} catch {
    Write-Host ''
    Write-Host $_.Exception.Message -ForegroundColor Red
    $failed = $true
} finally {
    if ($api -and -not $api.WaitForExit(20000)) { $api.Kill() }
    if ($studio -and -not $studio.Process.HasExited) { $studio.Process.Kill() }
    if ($databaseStarted) { Stop-Database }
    if ($singleRun) { $singleRun.ReleaseMutex() }
}
if ($failed) { exit 1 }
