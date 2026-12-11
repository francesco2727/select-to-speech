# Remove the development install made by install-local.ps1 (shortcut, start at
# sign-in, running processes). The repository, its .venv and the build stay.
# The app installed with the installer is removed from Settings > Apps instead.
#
# Usage: powershell -ExecutionPolicy Bypass -File uninstall.ps1 [-Purge] [-Quiet]
#   -Purge  also deletes settings, downloaded voices and logs
param([switch]$Purge, [switch]$Quiet)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = $PSScriptRoot
$Name = 'Select to Speech (dev)'
$RunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

function Write-Info {
    param([string]$Message)
    if (-not $Quiet) { Write-Host "[+] $Message" }
}

# Only the processes started from this repository: an installed copy is left alone
function Get-DevProcess {
    param([string]$ProcessName)
    @(Get-Process -Name $ProcessName -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase) })
}

# The GUI first: it starts the daemon again when the daemon exits
$gui = @(Get-DevProcess 'select-to-speech-gui')
if ($gui.Count -gt 0) {
    Write-Info 'Closing the running GUI...'
    $gui | Stop-Process -Force
}
$daemon = @(Get-DevProcess 'select-to-speech')
if ($daemon.Count -gt 0) {
    Write-Info 'Stopping the daemon...'
    # Asked to exit, so that it puts back the volumes it lowered
    $backend = Join-Path $Root '.venv\Scripts\select-to-speech.exe'
    if (Test-Path $backend) { & $backend --stop | Out-Null }
    Get-DevProcess 'select-to-speech' | Stop-Process -Force
}

$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) "$Name.lnk"
if (Test-Path $shortcut) {
    Write-Info 'Removing the Start menu shortcut...'
    Remove-Item -Force $shortcut
}
if ((Get-ItemProperty $RunKey -ErrorAction SilentlyContinue).PSObject.Properties.Name -contains $Name) {
    Write-Info 'Removing the start at sign-in...'
    Remove-ItemProperty $RunKey -Name $Name
}

if ($Purge) {
    $data = Join-Path $env:LOCALAPPDATA 'select-to-speech'
    if (Test-Path $data) {
        Write-Info "Deleting settings, voices and logs ($data)..."
        Remove-Item -Recurse -Force $data
    }
}
Write-Info 'Done.'
