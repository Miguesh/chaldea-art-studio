[CmdletBinding(DefaultParameterSetName='Batch')]
param(
    [Parameter(Mandatory, ParameterSetName='Batch')][ValidateRange(1,50)][int]$Count,
    [Parameter(Mandatory, ParameterSetName='Series')][switch]$AllRemaining,
    [Parameter(Mandatory)][string]$Name,
    [switch]$Start,
    [switch]$Resume,
    [switch]$AllowPendingReview,
    [switch]$InspectScenes,
    [switch]$ManagedRuntime
)

$ErrorActionPreference = 'Stop'
$previousPythonPath = $env:PYTHONPATH
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if ($Start -and $Resume) { throw 'Elige -Start o -Resume.' }
    $options = @('--name', $Name)
    if ($AllRemaining) { $options += '--all-remaining' }
    else { $options += @('--count', $Count) }
    if ($Start) { $options += '--start' }
    if ($Resume) { $options += '--resume' }
    if ($AllowPendingReview) { $options += '--allow-pending-review' }
    if ($InspectScenes) { $options += '--inspect-scenes' }
    if ($ManagedRuntime) {
        $studioPython = uv python find 3.12 --system
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 was not found.' }
        $env:PYTHONPATH = '.artstudio/runtime;src'
        & $studioPython -u -m scripts.run_ce_batch @options
    } else {
        uv run --locked python -u -m scripts.run_ce_batch @options
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
