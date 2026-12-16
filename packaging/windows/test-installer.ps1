# Smoke test of the Windows installer: install it silently in a temporary folder,
# run the installed programs, uninstall it.
#
# Usage: packaging\windows\test-installer.ps1 [-Installer path\to\setup.exe]
#   Installer defaults to the one in dist\installer.
#
# The app's settings and logs go to a temporary folder for the duration of the
# test. The installation itself is the real one for the current user (Start menu,
# "Installed apps", start at sign-in), so the test refuses to run when the app is
# already installed or running: it would replace and then remove it.
param([string]$Installer)

. "$PSScriptRoot\common.ps1"

$appName = 'Select to Speech'
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{C879549E-2281-4E3E-91BB-977427D0D2EE}_is1'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) "$appName.lnk"

function Assert-That {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "FAILED: $Message" }
    Write-Host "ok: $Message"
}

function Wait-Until {
    param([scriptblock]$Condition, [int]$Seconds)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while (-not (& $Condition)) {
        if ((Get-Date) -gt $deadline) { return $false }
        Start-Sleep -Milliseconds 250
    }
    return $true
}

function Get-AppProcess {
    @(Get-Process -Name 'select-to-speech', 'select-to-speech-gui' -ErrorAction SilentlyContinue)
}

# Run a program of the app and return its exit code and what it printed.
function Invoke-Captured {
    param([string]$Exe, [string[]]$Arguments)
    $out = Join-Path $work 'stdout.txt'
    $err = Join-Path $work 'stderr.txt'
    $process = Start-Process $Exe -ArgumentList $Arguments -Wait -PassThru -NoNewWindow `
        -RedirectStandardOutput $out -RedirectStandardError $err
    return @{
        ExitCode = $process.ExitCode
        Output   = (Get-Content -Raw -Encoding UTF8 $out) + (Get-Content -Raw -Encoding UTF8 $err)
    }
}

if (-not $Installer) {
    $Installer = Get-ChildItem (Join-Path $Root 'dist\installer') -Filter 'select-to-speech-*-setup.exe' |
        Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Installer -or -not (Test-Path $Installer)) { throw 'Installer not found: run build-installer.ps1 first' }
if (Test-Path $uninstallKey) { throw "$appName is installed for this user: the test would replace and remove it" }
if (@(Get-AppProcess).Count -gt 0) { throw "$appName is running: close it before the test" }

$work = Join-Path ([IO.Path]::GetTempPath()) ("sts-installer-test-" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$appDir = Join-Path $work 'app'
$backend = Join-Path $appDir 'backend\select-to-speech.exe'
$gui = Join-Path $appDir 'gui\select-to-speech-gui.exe'
$uninstaller = Join-Path $appDir 'unins000.exe'
New-Item -ItemType Directory -Force $work | Out-Null

$realLocalAppData = $env:LOCALAPPDATA
try {
    # --- Install ---------------------------------------------------------------
    $setup = Start-Process $Installer -Wait -PassThru -ArgumentList `
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/DIR=`"$appDir`"", "/LOG=`"$work\install.log`""
    Assert-That ($setup.ExitCode -eq 0) "silent installation (exit code $($setup.ExitCode))"
    Assert-That (Test-Path $backend) 'daemon installed'
    Assert-That (Test-Path $gui) 'GUI installed'
    foreach ($dll in 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
        Assert-That (Test-Path (Join-Path $appDir "gui\$dll")) "GUI ships $dll"
    }
    Assert-That (Test-Path $shortcut) 'Start menu shortcut'
    $autostart = (Get-Item $runKey).GetValue($appName)
    Assert-That ($autostart -eq "`"$gui`" --background") 'start at sign-in registered'

    # From here on the app keeps its settings, voices and logs in the work folder
    $env:LOCALAPPDATA = Join-Path $work 'LocalAppData'
    $ipcFile = Join-Path $env:LOCALAPPDATA 'select-to-speech\state\ipc.json'

    # --- Command line ------------------------------------------------------------
    $help = Invoke-Captured $backend '--help'
    Assert-That ($help.ExitCode -eq 0 -and $help.Output -match '--check') '--help prints the usage'
    $check = Invoke-Captured $backend '--check', '--lang', 'en'
    Write-Host $check.Output
    # The exit code depends on the machine (voices, Tesseract): only a crash fails
    Assert-That ($check.Output -match 'SELECT-TO-SPEECH' -and $check.Output -notmatch 'Traceback') '--check runs'
    # espeak-ng is shipped inside the backend: without it Kokoro and Piper cannot speak
    Assert-That ($check.Output -match 'espeak-ng \(built into the app\)') 'espeak-ng loads'

    # --- Daemon ------------------------------------------------------------------
    $daemon = Start-Process $backend -PassThru -WindowStyle Hidden
    Assert-That (Wait-Until { Test-Path $ipcFile } 90) 'daemon publishes its port and token'
    $ipc = Get-Content -Raw $ipcFile | ConvertFrom-Json
    $url = "http://127.0.0.1:$($ipc.port)/status"
    $refused = $false
    try { Invoke-WebRequest -UseBasicParsing $url | Out-Null } catch { $refused = $true }
    Assert-That $refused 'request without token refused'
    $status = Invoke-WebRequest -UseBasicParsing $url -Headers @{ 'X-STS-Token' = $ipc.token }
    Assert-That ($status.StatusCode -eq 200) 'request with token answered'
    # The default engine speaks with the voices of Windows, reached through COM:
    # the compiled program must find them (the runner has the English ones)
    $voices = Invoke-RestMethod "http://127.0.0.1:$($ipc.port)/voices?engine=windows" -Headers @{ 'X-STS-Token' = $ipc.token }
    Assert-That (@($voices.PSObject.Properties).Count -gt 0) 'daemon lists the voices installed in Windows'
    $stop = Invoke-Captured $backend '--stop'
    Assert-That ($stop.ExitCode -eq 0 -and $daemon.HasExited) '--stop ends the daemon'
    Assert-That (-not (Test-Path $ipcFile)) 'daemon removes its connection file'

    # --- GUI ---------------------------------------------------------------------
    $guiProcess = Start-Process $gui -ArgumentList '--background' -PassThru
    Assert-That (Wait-Until { Test-Path $ipcFile } 90) 'GUI starts the daemon installed next to it'
    Start-Sleep -Seconds 3
    Assert-That (-not $guiProcess.HasExited) 'GUI keeps running in the background'

    # --- Uninstall, with the app running -----------------------------------------
    Start-Process $uninstaller -Wait -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
    # The uninstaller goes on in a copy of itself after the process started here exits
    Assert-That (Wait-Until { -not (Test-Path $backend) -and -not (Test-Path $gui) } 60) 'programs removed'
    Assert-That (@(Get-AppProcess).Count -eq 0) 'uninstallation closes the running app'
    Assert-That (-not (Test-Path $uninstallKey)) 'removed from the installed apps'
    Assert-That (-not (Test-Path $shortcut)) 'Start menu shortcut removed'
    $autostart = (Get-Item $runKey).GetValue($appName)
    Assert-That (-not $autostart) 'start at sign-in removed'
    Assert-That (Test-Path (Join-Path $env:LOCALAPPDATA 'select-to-speech\config')) 'settings kept'

    Write-Host 'Installer smoke test passed.'
} finally {
    $env:LOCALAPPDATA = $realLocalAppData
    # After a failure: leave nothing running or installed
    Get-AppProcess | Where-Object { $_.Path -like "$work*" } | Stop-Process -Force -ErrorAction SilentlyContinue
    if (Test-Path $uninstaller) {
        Start-Process $uninstaller -Wait -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
        Start-Sleep -Seconds 3
    }
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
