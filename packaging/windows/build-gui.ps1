# Build the Flutter Windows GUI bundle. Windows counterpart of packaging/build-gui.sh.
#
# Output: dist\gui\ (select-to-speech-gui.exe, its DLLs, data\), installed by the
# installer as {app}\gui\. Dart debug symbols are split out into build\gui-symbols\.
#
# Requirements: Flutter SDK and the Visual Studio C++ build tools.
param([string]$Version)

. "$PSScriptRoot\common.ps1"
$Version = Resolve-Version $Version

$uiDir = Join-Path $Root 'src\ui'
$bundleDir = Join-Path $uiDir 'build\windows\x64\runner\Release'
$outDir = Join-Path $Root 'dist\gui'
$symbolsDir = Join-Path $Root 'build\gui-symbols'

New-Item -ItemType Directory -Force $symbolsDir | Out-Null
Push-Location $uiDir
try {
    Invoke-Native flutter pub get
    # --build-name ends up in the version resource of the executable (Runner.rc)
    Invoke-Native flutter build windows --release "--split-debug-info=$symbolsDir" `
        "--build-name=$(Get-NumericVersion $Version)"
} finally {
    Pop-Location
}

# dartjni.dll comes from the `jni` package (transitive, Android-only use via
# dynamic_color) and needs jvm.dll, which the app does not ship. Nothing uses it.
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $bundleDir 'dartjni.dll')

if (Test-Path $outDir) { Remove-Item -Recurse -Force $outDir }
New-Item -ItemType Directory -Force (Split-Path $outDir) | Out-Null
Copy-Item -Recurse $bundleDir $outDir

# Flutter does not copy the Visual C++ runtime the executable links to, and a
# freshly installed Windows does not have it: ship it next to the executable.
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$runtime = @()
if (Test-Path $vswhere) {
    $runtime = @(& $vswhere -latest -products * -find 'VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT\*.dll' |
        Where-Object { (Split-Path -Leaf $_) -in 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll' })
}
if ($runtime.Count -lt 3) {
    throw 'Visual C++ runtime DLLs not found in the Visual Studio installation (component "C++ redistributable")'
}
# Several toolset versions may be installed: the last ones listed are the newest
$runtime | Sort-Object | ForEach-Object { Copy-Item -Force $_ $outDir }

Write-Host "GUI built in $outDir ($(Get-DirectorySize $outDir))"
