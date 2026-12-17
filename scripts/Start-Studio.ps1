param(
    [ValidateSet('serve', 'doctor', 'validate-workflow')][string]$Action = 'serve',
    [switch]$ManagedRuntime
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$previousPythonPath = $env:PYTHONPATH
try {
    if ($ManagedRuntime) {
        $studioPython = uv python find 3.12 --system
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 was not found.' }
        $env:PYTHONPATH = '.artstudio/runtime;src'
        & $studioPython -m art_studio.interfaces.cli $Action
    } else {
        uv run --locked art-studio $Action
    }
    if ($LASTEXITCODE -ne 0) { throw "Art Studio exited with code $LASTEXITCODE." }
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}

