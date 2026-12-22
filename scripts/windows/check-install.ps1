. (Join-Path $PSScriptRoot 'common.ps1')

$ClipTimeoutMinutes = 15
$Sample = Join-Path $LogRoot 'check-sample.mp4'

function New-Sample {
    $speech = Join-Path $LogRoot 'check-speech.wav'
    Add-Type -AssemblyName System.Speech
    $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $voice.SetOutputToWaveFile($speech)
    $voice.Speak('Watch this jump. I really do not think he is going to make it. Wait, he actually made it! That was the best moment of the whole stream.')
    $voice.Dispose()
    Invoke-Checked (Join-Path $FfmpegRoot 'ffmpeg.exe') @(
        '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=30', '-i', $speech,
        '-shortest', '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', $Sample
    )
}

function Get-Api([string]$Path) {
    $headers = @{ Authorization = "Bearer $(Read-Setting 'CLIPFARM_API_TOKEN')" }
    Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort$Path" -Headers $headers -UseBasicParsing
}

function Wait-Until([scriptblock]$Condition, [string]$Problem, [int]$Minutes) {
    $deadline = (Get-Date).AddMinutes($Minutes)
    while ((Get-Date) -lt $deadline) {
        $value = & $Condition
        if ($value) { return $value }
        Start-Sleep -Seconds 2
    }
    throw $Problem
}

function Assert-NightStudio {
    $origin = "http://127.0.0.1:$NightStudioPort"
    $line = Get-Content (Join-Path $LogRoot 'night-studio.log') | Where-Object { $_ -like 'One-time sign-in code:*' }
    $body = @{ code = $line.Split(':')[1].Trim(); destination = '/dashboard' }
    $page = Invoke-WebRequest -Uri "$origin/sign-in" -Method Post -Body $body -Headers @{ Origin = $origin } `
        -SessionVariable session -UseBasicParsing
    if ($page.Content -notlike '*<div id="root">*') { throw 'Night Studio did not open after signing in.' }
    $null = Invoke-RestMethod -Uri "$origin/v1/settings" -WebSession $session -UseBasicParsing
    Write-Host 'Night Studio signs in and reaches ClipFarm.'
}

function Assert-Clip {
    New-Sample
    Push-Location $DataRoot
    try {
        Invoke-Checked $ClipFarm @(
            'submit', $Sample, '--creator', 'install-check', '--source-url', 'https://example.com/install-check',
            '--model', 'as-picked', '--key', [guid]::NewGuid().ToString()
        )
    } finally {
        Pop-Location
    }
    $run = Wait-Until {
        $job = @(Get-Api '/v1/jobs')[0]
        Write-Host "Clip job: $($job.state)"
        if ($job.state -in 'succeeded', 'failed', 'cancelled', 'expired') { $job }
    } 'The clip was not finished in time.' $ClipTimeoutMinutes
    Write-Host ($run | ConvertTo-Json -Depth 6)
    $clips = @(Get-Api '/v1/clips')
    Write-Host ($clips | ConvertTo-Json -Depth 6)
    if ($run.state -ne 'succeeded' -or $clips.Count -eq 0) { throw 'No clip was made.' }
}

function Assert-SecondStartRefused {
    powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'start.ps1') -NoBrowser
    if ($LASTEXITCODE -eq 0) { throw 'A second start was not refused.' }
    if (-not (Get-NightStudioProcess) -or -not (Test-Port $DatabasePort)) { throw 'A second start broke the first.' }
    Write-Host 'A second start leaves the first one running.'
}

function Show-Size([string]$Path) {
    $bytes = (Get-ChildItem -LiteralPath $Path -Recurse -Force -File | Measure-Object -Property Length -Sum).Sum
    Write-Host ('{0}: {1:N1} GB' -f $Path, ($bytes / 1GB))
}

function Assert-Stopped {
    Get-ClipFarmProcess | Stop-Process -Force
    $null = Wait-Until { -not (Get-NightStudioProcess) } 'Night Studio kept running.' 1
    $null = Wait-Until { -not (Test-Port $DatabasePort) } 'The database kept running.' 1
    Write-Host 'Everything stops together.'
}

$null = Wait-Until {
    try { (Invoke-RestMethod "http://127.0.0.1:$ApiPort/health/ready" -UseBasicParsing).status -eq 'ready' } catch { $false }
} 'ClipFarm did not start.' 3
Assert-NightStudio
Assert-SecondStartRefused
Assert-Clip
Assert-Stopped
Show-Size $DataRoot
Show-Size (Join-Path $env:LOCALAPPDATA 'uv')
Show-Size (Join-Path $env:APPDATA 'uv')
Show-Size (Join-Path $env:USERPROFILE '.cache\huggingface')
