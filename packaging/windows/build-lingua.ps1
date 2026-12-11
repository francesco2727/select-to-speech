# Build a slim lingua-language-detector wheel that only embeds the language models
# the app can actually speak, and install it into the Python environment in place
# of the stock PyPI wheel. Windows counterpart of packaging/build-lingua.sh.
#
# The lingua-rs release, the maturin version and the list of languages are read
# from packaging/build-lingua.sh, which stays their only source
# (tests/test_packaging.py checks the list against main.py).
#
# Requirements: cargo (Rust toolchain, MSVC target), git, uv, and the Python
# environment with the project installed.
param([string]$Python)

. "$PSScriptRoot\common.ps1"
$Python = Resolve-Python $Python

$linguaRepo = Get-ShellVariable 'build-lingua.sh' 'LINGUA_REPO'
$linguaTag = Get-ShellVariable 'build-lingua.sh' 'LINGUA_TAG'
$linguaCommit = Get-ShellVariable 'build-lingua.sh' 'LINGUA_COMMIT'
$maturinVersion = Get-ShellVariable 'build-lingua.sh' 'MATURIN_VERSION'

$script = Get-Content -Raw (Join-Path $Root 'packaging\build-lingua.sh')
$match = [regex]::Match($script, '(?m)^LANGUAGES=\(([^)]*)\)')
if (-not $match.Success) { throw 'LANGUAGES=(...) not found in packaging/build-lingua.sh' }
$languages = @($match.Groups[1].Value -split '\s+' | Where-Object { $_ })

$srcDir = Join-Path $Root 'build\lingua-rs'
$wheelDir = Join-Path $Root 'build\lingua-wheel'

if (-not (Test-Path (Join-Path $srcDir '.git'))) {
    # $srcDir may already exist with only a restored target\ (CI cache), so no `git clone`.
    New-Item -ItemType Directory -Force $srcDir | Out-Null
    Invoke-Native git -C $srcDir init --quiet
    Invoke-Native git -C $srcDir fetch --quiet --depth 1 $linguaRepo "refs/tags/$linguaTag"
    Invoke-Native git -C $srcDir -c advice.detachedHead=false checkout --quiet --force FETCH_HEAD
}
$actual = (& git -C $srcDir rev-parse HEAD).Trim()
if ($actual -ne $linguaCommit) {
    throw "lingua-rs checkout is at $actual, expected $linguaCommit"
}

Install-PythonPackage $Python "maturin==$maturinVersion"

$features = 'pyo3/extension-module,python,' + ($languages -join ',')
if (Test-Path $wheelDir) { Remove-Item -Recurse -Force $wheelDir }
Push-Location $srcDir
try {
    Invoke-Native $Python -m maturin build --release --locked `
        --no-default-features --features $features `
        --interpreter $Python --compatibility off --out $wheelDir
} finally {
    Pop-Location
}

$wheel = Get-ChildItem $wheelDir -Filter 'lingua_language_detector-*.whl' | Select-Object -First 1
if (-not $wheel) { throw "maturin produced no wheel in $wheelDir" }
Install-PythonPackage $Python --reinstall --no-deps $wheel.FullName
Write-Host ("Slim lingua installed ({0:N0} MB wheel, {1} languages)" -f ($wheel.Length / 1MB), $languages.Count)
