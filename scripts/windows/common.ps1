Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Repository = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$DataRoot = Join-Path $env:LOCALAPPDATA 'ClipFarm'
$ToolRoot = Join-Path $DataRoot 'tools'
$SettingsFile = Join-Path $DataRoot '.env'
$Environment = Join-Path $DataRoot 'venv'
$NightStudio = Join-Path $DataRoot 'night-studio'
$DatabaseFiles = Join-Path $DataRoot 'postgres'
$LogRoot = Join-Path $DataRoot 'logs'

$ApiPort = 8000
$NightStudioPort = 4173
$DatabasePort = 47329
$DatabaseName = 'clipfarm'

$NodeRoot = Join-Path $ToolRoot 'node'
$Node = Join-Path $NodeRoot 'node.exe'
$Uv = Join-Path $ToolRoot 'uv\uv.exe'
$FfmpegRoot = Join-Path $ToolRoot 'ffmpeg\bin'
$PostgresRoot = Join-Path $ToolRoot 'postgres\bin'
$PgCtl = Join-Path $PostgresRoot 'pg_ctl.exe'
$ClipFarm = Join-Path $Environment 'Scripts\clipfarm.exe'
$Python = Join-Path $Environment 'Scripts\python.exe'

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$(Split-Path -Leaf $Program) stopped with code $LASTEXITCODE."
    }
}

function Read-Setting([string]$Name) {
    foreach ($line in [IO.File]::ReadAllLines($SettingsFile)) {
        if ($line.StartsWith("$Name=")) { return $line.Substring($Name.Length + 1).Trim() }
    }
    throw "$Name is missing from $SettingsFile."
}

function Test-Port([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $client.Connect('127.0.0.1', $Port)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-NightStudioProcess {
    Get-Process -Name node -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $Node }
}

function Get-ClipFarmProcess {
    Get-Process -Name clipfarm -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $ClipFarm }
}

function Invoke-PgCtl([string]$Arguments) {
    $process = Start-Process -FilePath $PgCtl -ArgumentList $Arguments -WindowStyle Hidden -PassThru
    $null = $process.Handle
    if (-not $process.WaitForExit(90000)) { throw 'The database did not answer within 90 seconds.' }
    return $process.ExitCode
}

function Start-Database {
    if ((Invoke-PgCtl "status -D `"$DatabaseFiles`"") -eq 0) { return }
    if (Test-Port $DatabasePort) {
        throw "Another program is using port $DatabasePort, which ClipFarm's database needs."
    }
    $log = Join-Path $LogRoot 'postgres.log'
    if ((Invoke-PgCtl "start -w -D `"$DatabaseFiles`" -l `"$log`" -o `"-p $DatabasePort`"") -ne 0) {
        throw "The database did not start on port $DatabasePort. See $log."
    }
}

function Stop-Database {
    $null = Invoke-PgCtl "stop -w -m fast -D `"$DatabaseFiles`""
}

function Enter-SingleRun {
    $mutex = New-Object Threading.Mutex($false, 'Local\ClipFarm')
    try {
        $free = $mutex.WaitOne(0)
    } catch [Threading.AbandonedMutexException] {
        $free = $true
    }
    if (-not $free) {
        throw 'ClipFarm is already starting, running or being installed in another window.'
    }
    return $mutex
}

function Stop-Leftovers {
    if (Get-ClipFarmProcess) { throw 'ClipFarm is still running. Close it, then try again.' }
    Get-NightStudioProcess | Stop-Process -Force
    if ((Test-Path -LiteralPath $PgCtl) -and (Test-Path -LiteralPath (Join-Path $DatabaseFiles 'PG_VERSION'))) {
        if ((Invoke-PgCtl "status -D `"$DatabaseFiles`"") -eq 0) { Stop-Database }
    }
}

function Add-ToolsToPath {
    $env:PATH = "$FfmpegRoot;$NodeRoot;$env:PATH"
}
