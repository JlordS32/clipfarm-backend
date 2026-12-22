. (Join-Path $PSScriptRoot 'common.ps1')

$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$PythonVersion = '3.12.10'
$NightStudioCommit = '669389ae3aebae400e3a8e47c5e4fb6a954aa5f5'
$Tar = Join-Path $env:SystemRoot 'System32\tar.exe'
$VisualCppUrl = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'

$Tools = @(
    @{
        Name = 'uv'
        Label = 'uv 0.13.4'
        Url = 'https://files.pythonhosted.org/packages/2f/b9/b526eab6c72eacc705a58378f6850fde046b28c86fed01bd42da61367c6b/uv-0.13.4-py3-none-win_amd64.whl'
        Algorithm = 'SHA256'
        Hash = 'b2ff80397273fff0e02c20eacae6882834c811827d6fc08f658db156fe754386'
        Folder = 'uv-0.13.4.data\scripts'
    },
    @{
        Name = 'node'
        Label = 'Node.js 24.24.0'
        Url = 'https://nodejs.org/dist/v24.24.0/node-v24.24.0-win-x64.zip'
        Algorithm = 'SHA256'
        Hash = '97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc'
        Folder = 'node-v24.24.0-win-x64'
    },
    @{
        Name = 'ffmpeg'
        Label = 'FFmpeg 8.1'
        Url = 'https://github.com/GyanD/codexffmpeg/releases/download/8.1/ffmpeg-8.1-essentials_build.zip'
        Algorithm = 'SHA256'
        Hash = '8748283d821613d930b0e7be685aaa9df4ca6f0ad4d0c42fd02622b3623463c6'
        Folder = 'ffmpeg-8.1-essentials_build'
    },
    @{
        Name = 'postgres'
        Label = 'PostgreSQL 18.7'
        Url = 'https://registry.npmjs.org/@embedded-postgres/windows-x64/-/windows-x64-18.7.0-beta.19.tgz'
        Algorithm = 'SHA512'
        Hash = '903a5d92a7af42e90d73a48b8f85f40bded1683173d8e339261c438835e802fe51f7e01d6198dd3440f9e9a64fb84d33e3a7024dc8676bef910674298798bb81'
        Folder = 'package\native'
    }
)

function Write-Step([string]$Message) {
    Write-Host ''
    Write-Host "== $Message" -ForegroundColor Green
}

function Remove-Folder([string]$Path) {
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force }
}

function Get-Download([string]$Url, [string]$Target) {
    for ($attempt = 1; ; $attempt++) {
        try {
            Invoke-WebRequest -Uri $Url -OutFile $Target -UseBasicParsing
            return
        } catch {
            if ($attempt -eq 3) { throw "Could not download $Url. $($_.Exception.Message)" }
            Start-Sleep -Seconds 3
        }
    }
}

function Expand-Download([string]$Archive, [string]$Target) {
    $null = New-Item -ItemType Directory -Path $Target -Force
    Invoke-Checked $Tar @('-xf', $Archive, '-C', $Target)
}

function Install-Tool([hashtable]$Tool) {
    $target = Join-Path $ToolRoot $Tool.Name
    $marker = Join-Path $target '.installed'
    if ((Test-Path -LiteralPath $marker) -and [IO.File]::ReadAllText($marker) -eq $Tool.Hash) {
        Write-Host "$($Tool.Label) is already here."
        return
    }
    Write-Host "Downloading $($Tool.Label)..."
    $scratch = Join-Path $ToolRoot "$($Tool.Name)-new"
    Remove-Folder $scratch
    $null = New-Item -ItemType Directory -Path $scratch -Force
    $archive = Join-Path $scratch 'download'
    Get-Download $Tool.Url $archive
    $actual = (Get-FileHash -LiteralPath $archive -Algorithm $Tool.Algorithm).Hash
    if ($actual -ne $Tool.Hash) {
        Remove-Folder $scratch
        throw "The $($Tool.Label) download does not match its expected checksum, so it was deleted."
    }
    $unpacked = Join-Path $scratch 'files'
    Expand-Download $archive $unpacked
    Remove-Folder $target
    Move-Item -LiteralPath (Join-Path $unpacked $Tool.Folder) -Destination $target
    [IO.File]::WriteAllText($marker, $Tool.Hash)
    Remove-Folder $scratch
}

function Assert-Computer {
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'ClipFarm needs 64-bit Windows.' }
    if (-not (Test-Path -LiteralPath $Tar)) { throw 'ClipFarm needs Windows 10 version 1803 or newer.' }
    foreach ($library in 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
        if (-not (Test-Path -LiteralPath (Join-Path $env:SystemRoot "System32\$library"))) {
            throw "Install Microsoft's Visual C++ runtime from $VisualCppUrl, then run the installer again."
        }
    }
}

function New-Secret {
    $bytes = New-Object byte[] 32
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    $generator.GetBytes($bytes)
    $generator.Dispose()
    return -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

function Initialize-Settings {
    if (Test-Path -LiteralPath $SettingsFile) {
        Write-Host "Keeping your settings in $SettingsFile."
        return
    }
    if (Test-Path -LiteralPath (Join-Path $DatabaseFiles 'PG_VERSION')) {
        throw "Your database is in $DatabaseFiles, but its password file $SettingsFile is missing. Restore that file first."
    }
    $lines = @(
        "CLIPFARM_DATABASE_URL=postgresql://clipfarm:$(New-Secret)@127.0.0.1:$DatabasePort/$DatabaseName",
        "CLIPFARM_API_TOKEN=$(New-Secret)",
        "CLIPFARM_ARTIFACT_ROOT=$(Join-Path $DataRoot 'artifacts')",
        "CLIPFARM_WORK_ROOT=$(Join-Path $DataRoot 'work')",
        "CLIPFARM_FONT_ROOT=$(Join-Path $DataRoot 'fonts')"
    )
    [IO.File]::WriteAllLines($SettingsFile, [string[]]$lines)
}

function Initialize-Database {
    if (Test-Path -LiteralPath (Join-Path $DatabaseFiles 'PG_VERSION')) { return }
    $scratch = "$DatabaseFiles-new"
    Remove-Folder $scratch
    $passwordFile = Join-Path $DataRoot 'database-password.tmp'
    $connection = [Uri](Read-Setting 'CLIPFARM_DATABASE_URL')
    try {
        [IO.File]::WriteAllText($passwordFile, $connection.UserInfo.Split(':')[1])
        Invoke-Checked (Join-Path $PostgresRoot 'initdb.exe') @(
            '-D', $scratch, '-U', 'clipfarm', '-A', 'scram-sha-256', "--pwfile=$passwordFile",
            '--encoding=UTF8', '--locale=C'
        )
    } finally {
        Remove-Item -LiteralPath $passwordFile -Force -ErrorAction SilentlyContinue
    }
    Move-Item -LiteralPath $scratch -Destination $DatabaseFiles
}

function Install-Backend {
    $env:UV_PROJECT_ENVIRONMENT = $Environment
    Invoke-Checked $Uv @(
        'sync', '--locked', '--no-dev', '--project', $Repository, '--managed-python',
        '--python', $PythonVersion
    )
}

function Install-NightStudio {
    $scratch = "$NightStudio-new"
    Remove-Folder $scratch
    $null = New-Item -ItemType Directory -Path $scratch -Force
    $archive = Join-Path $scratch 'download.zip'
    Get-Download "https://codeload.github.com/JlordS32/clipfarm-night-studio/zip/$NightStudioCommit" $archive
    $unpacked = Join-Path $scratch 'files'
    Expand-Download $archive $unpacked
    $source = (Get-ChildItem -LiteralPath $unpacked -Directory | Select-Object -First 1).FullName
    Push-Location $source
    try {
        $npm = Join-Path $NodeRoot 'npm.cmd'
        Invoke-Checked $npm @('ci', '--no-audit', '--no-fund')
        Invoke-Checked $npm @('run', 'build')
    } finally {
        Pop-Location
    }
    Remove-Folder (Join-Path $source 'node_modules')
    Remove-Folder $NightStudio
    Move-Item -LiteralPath $source -Destination $NightStudio
    Remove-Folder $scratch
}

function Initialize-Schema {
    Start-Database
    Push-Location $DataRoot
    try {
        Invoke-Checked $Python @((Join-Path $PSScriptRoot 'create_database.py'))
        Invoke-Checked $ClipFarm @('migrate')
    } finally {
        Pop-Location
        Stop-Database
    }
}

$singleRun = $null
try {
    Assert-Computer
    $singleRun = Enter-SingleRun
    Stop-Leftovers
    foreach ($folder in $ToolRoot, $LogRoot) { $null = New-Item -ItemType Directory -Path $folder -Force }

    Write-Step 'Getting the tools ClipFarm needs'
    foreach ($tool in $Tools) { Install-Tool $tool }
    Add-ToolsToPath

    Write-Step 'Installing ClipFarm'
    Install-Backend

    Write-Step 'Building Night Studio, the web app'
    Install-NightStudio

    Write-Step 'Setting up the database'
    Initialize-Settings
    Initialize-Database
    Initialize-Schema

    Write-Step 'ClipFarm is ready'
    Write-Host "Double-click start.cmd in $Repository to open it."
    Write-Host 'Your first clip also downloads a speech model of about 500 MB.'
} catch {
    Write-Host ''
    Write-Host "The install stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'It is safe to run the installer again.'
    exit 1
} finally {
    if ($singleRun) { $singleRun.ReleaseMutex() }
}
