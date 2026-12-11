# Compile the Python backend into a standalone directory with Nuitka.
# Windows counterpart of packaging/build-backend.sh.
#
# Output: dist\backend\ (select-to-speech.exe plus its DLLs and data), installed
# by the installer as {app}\backend\.
#
# Requirements: the Python environment must already have the project and its
# dependencies installed (uv sync --frozen --no-dev --no-editable), and the
# Visual Studio C++ build tools must be installed.
param([string]$Python, [string]$Version)

. "$PSScriptRoot\common.ps1"
$Python = Resolve-Python $Python
$Version = Resolve-Version $Version
$numericVersion = Get-NumericVersion $Version

$nuitkaVersion = Get-ShellVariable 'build-backend.sh' 'NUITKA_VERSION'
$outDir = Join-Path $Root 'dist\backend'
$buildDir = Join-Path $Root 'build\nuitka'

Set-Location $Root
Install-PythonPackage $Python "nuitka==$nuitkaVersion" ordered-set zstandard

# comtypes writes a Python wrapper for each COM type library the first time it is
# used (SAPI, for the Windows voices). The compiled program can neither write
# them next to itself nor compile them, so they are generated now, inside the
# comtypes package, and Nuitka compiles them with it.
# (single quotes only in the Python code: Windows PowerShell drops the double ones)
Invoke-Native $Python -c @'
import comtypes.client
for progid in ('SAPI.SpVoice', 'SAPI.SpMemoryStream', 'SAPI.SpAudioFormat', 'SAPI.SpObjectTokenCategory'):
    comtypes.client.CreateObject(progid)
import comtypes.gen.SpeechLib
'@

$nuitkaFlags = @(
    '--standalone'
    '--lto=yes'
    "--jobs=$env:NUMBER_OF_PROCESSORS"
    '--assume-yes-for-downloads'
    '--python-flag=no_site'
    '--python-flag=no_docstrings'
    '--python-flag=no_asserts'
    '--nofollow-import-to=pytest,unittest,doctest,pdb,tkinter,idlelib,sherpa_onnx.cli,comtypes.test'
    '--include-package=select_to_speech'
    '--include-package=sherpa_onnx'
    '--include-package=uvicorn'
    '--include-package=fastapi'
    '--include-package=pydantic'
    '--include-package=lingua'
    '--include-package=pedalboard'
    '--include-module=pedalboard_native'
    '--include-package=pyaudio'
    '--include-package=yaml'
    '--include-package=emoji'
    '--include-package=requests'
    '--include-package=urllib3'
    '--include-package=certifi'
    '--include-package=pycaw'
    '--include-package=comtypes'
    '--include-package=psutil'
    '--include-package=PIL'
    '--include-package-data=emoji'
    '--include-package-data=select_to_speech'
    '--include-package-data=certifi'
    # No console window when the GUI starts the daemon; --check and --help still
    # print when run from a terminal
    '--windows-console-mode=attach'
    "--windows-icon-from-ico=$Root\src\ui\windows\runner\resources\app_icon.ico"
    '--product-name=Select to Speech'
    '--file-description=Select to Speech daemon'
    "--file-version=$numericVersion"
    "--product-version=$numericVersion"
    '--copyright=GPL-3.0-or-later'
    "--output-dir=$buildDir"
    '--output-filename=select-to-speech.exe'
)

foreach ($dir in (Join-Path $buildDir 'entrypoint.dist'), $outDir) {
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
}
Invoke-Native $Python -m nuitka @nuitkaFlags 'src\select_to_speech\entrypoint.py'

New-Item -ItemType Directory -Force (Split-Path $outDir) | Out-Null
Move-Item (Join-Path $buildDir 'entrypoint.dist') $outDir

Write-Host "Backend built in $outDir ($(Get-DirectorySize $outDir))"
