# Shared by the scripts in packaging/windows: dot-source it.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

# Run a program and stop the script if it fails (PowerShell does not on its own).
function Invoke-Native {
    param([Parameter(Mandatory)][string]$Exe, [Parameter(ValueFromRemainingArguments)][string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Exe failed with exit code $LASTEXITCODE"
    }
}

# Absolute path of the Python interpreter the build uses (default: the project's .venv).
function Resolve-Python {
    param([string]$Python)
    if (-not $Python) { $Python = Join-Path $Root '.venv\Scripts\python.exe' }
    if (-not (Test-Path $Python)) {
        throw "Python interpreter not found: $Python (run 'uv sync --frozen --no-dev --no-editable' first)"
    }
    return (Resolve-Path $Python).Path
}

# Install packages into $Python's environment, with pip if it has it, else with uv.
function Install-PythonPackage {
    param([Parameter(Mandatory)][string]$Python, [Parameter(ValueFromRemainingArguments)][string[]]$Arguments)
    # Windows PowerShell turns redirected stderr output into errors: do not stop on them
    $ErrorActionPreference = 'Continue'
    & $Python -m pip --version *> $null
    $hasPip = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if ($hasPip) {
        Invoke-Native $Python -m pip install -q @Arguments
    } else {
        Invoke-Native uv pip install -q --python $Python @Arguments
    }
}

# Value of NAME="value" in one of the Linux build scripts, which stay the only
# place where versions and lists shared by both platforms are written.
function Get-ShellVariable {
    param([Parameter(Mandatory)][string]$Script, [Parameter(Mandatory)][string]$Name)
    $text = Get-Content -Raw (Join-Path $Root "packaging\$Script")
    $match = [regex]::Match($text, "(?m)^$Name=`"([^`"]*)`"")
    if (-not $match.Success) { throw "$Name not found in packaging/$Script" }
    return $match.Groups[1].Value
}

# Version to build: the argument, else the latest git tag, without the leading "v".
function Resolve-Version {
    param([string]$Version)
    if (-not $Version) {
        # Windows PowerShell turns redirected stderr output into errors: do not stop on them
        $ErrorActionPreference = 'Continue'
        $Version = & git -C $Root describe --tags --abbrev=0 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $Version) { $Version = 'v0.0.0' }
        $ErrorActionPreference = 'Stop'
    }
    return ($Version -replace '^v', '')
}

# The numeric part of a version (0.6.0 from 0.6.0-rc1): Windows version resources
# only take numbers.
function Get-NumericVersion {
    param([Parameter(Mandatory)][string]$Version)
    $match = [regex]::Match($Version, '^\d+(\.\d+){0,3}')
    if (-not $match.Success) { throw "Version '$Version' does not start with a number" }
    return $match.Value
}

function Get-DirectorySize {
    param([Parameter(Mandatory)][string]$Path)
    $bytes = (Get-ChildItem -Recurse -File $Path | Measure-Object -Sum Length).Sum
    return ('{0:N0} MB' -f ($bytes / 1MB))
}
