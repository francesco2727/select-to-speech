# Development install on Windows: runs the backend from the repo's .venv and the GUI
# from the locally built Flutter bundle. End users should use the installer instead.
# Windows counterpart of install-local.sh.
#
# Usage (from a clone on a Windows disk, not a \\wsl.localhost path):
#   powershell -ExecutionPolicy Bypass -File install-local.ps1 [-NoAutostart]
#
# Requirements: uv, the Flutter SDK and the Visual Studio C++ build tools.
param([switch]$NoAutostart)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = $PSScriptRoot
$Name = 'Select to Speech (dev)'
$GuiExe = Join-Path $Root 'src\ui\build\windows\x64\runner\Release\select-to-speech-gui.exe'
$RunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

function Invoke-Native {
    param([Parameter(Mandatory)][string]$Exe, [Parameter(ValueFromRemainingArguments)][string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" }
}

if ($Root.StartsWith('\\')) {
    throw 'Flutter cannot build from a network path: clone the repository on a Windows disk.'
}
foreach ($tool in @{ Name = 'uv'; Hint = 'winget install -e --id astral-sh.uv' },
                  @{ Name = 'flutter'; Hint = 'https://docs.flutter.dev/get-started/install/windows/desktop' }) {
    if (-not (Get-Command $tool.Name -ErrorAction SilentlyContinue)) {
        throw "$($tool.Name) was not found in PATH. Install it first: $($tool.Hint)"
    }
}
if (Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{C879549E-2281-4E3E-91BB-977427D0D2EE}_is1') {
    Write-Warning 'Select to Speech is also installed with its installer: both would start at sign-in.'
    Write-Warning 'Uninstall it first if you want to run the development build.'
}

# Close a running development build: its files are about to be replaced
& (Join-Path $Root 'uninstall.ps1') -Quiet

Write-Host '[+] Installing the Python dependencies (uv sync)...'
# Same Python as the release builds (see .github/workflows/release.yml)
Invoke-Native uv sync --project $Root --python 3.12

Write-Host '[+] Building the Flutter user interface (release mode)...'
Push-Location (Join-Path $Root 'src\ui')
try {
    Invoke-Native flutter pub get
    Invoke-Native flutter build windows --release
} finally {
    Pop-Location
}

# The GUI finds the backend by walking up from its folder to the repo's .venv
Write-Host '[+] Creating the Start menu shortcut...'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) "$Name.lnk"))
$shortcut.TargetPath = $GuiExe
$shortcut.WorkingDirectory = Split-Path $GuiExe
$shortcut.Save()

if (-not $NoAutostart) {
    Write-Host '[+] Registering the start at sign-in...'
    Set-ItemProperty $RunKey -Name $Name -Value "`"$GuiExe`" --background"
}

Write-Host '[+] Starting Select to Speech in the background...'
Start-Process $GuiExe -ArgumentList '--background'

Write-Host ''
Write-Host '[+] Installation complete.'
Write-Host "    Logs:    $env:LOCALAPPDATA\select-to-speech\state\app.log"
Write-Host '    Update:  git pull; .\install-local.ps1'
Write-Host ''
Write-Host '[+] Running the system check...'
& uv run --project $Root select-to-speech --check
exit 0
