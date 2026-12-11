# Build the Windows installer from dist\backend and dist\gui with Inno Setup.
#
# Usage: packaging\windows\build-installer.ps1 [-Version 0.6.0]
#   Version defaults to the latest git tag without the leading "v".
# Output: dist\installer\select-to-speech-<version>-setup.exe
#
# Requirements: Inno Setup 6.3 or newer.
param([string]$Version)

. "$PSScriptRoot\common.ps1"
$Version = Resolve-Version $Version

foreach ($dir in 'dist\backend', 'dist\gui') {
    if (-not (Test-Path (Join-Path $Root $dir))) {
        throw "$dir missing: run packaging\windows\build-backend.ps1 and build-gui.ps1 first"
    }
}

$iscc = (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
if (-not $iscc) {
    $iscc = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) { throw 'Inno Setup 6 not found (winget install -e --id JRSoftware.InnoSetup)' }

$outDir = Join-Path $Root 'dist\installer'
if (Test-Path $outDir) { Remove-Item -Recurse -Force $outDir }
Invoke-Native $iscc /Qp "/DAppVersion=$Version" "/DNumericVersion=$(Get-NumericVersion $Version)" `
    (Join-Path $PSScriptRoot 'installer.iss')

$installer = Get-Item (Join-Path $outDir "select-to-speech-$Version-setup.exe")
Write-Host ("Installer built: {0} ({1:N0} MB)" -f $installer.FullName, ($installer.Length / 1MB))
