param([switch]$ManagedRuntime)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$previousProjectEnvironment = $env:UV_PROJECT_ENVIRONMENT
try {
    if ($ManagedRuntime) {
        uv python install 3.12
        if ($LASTEXITCODE -ne 0) { throw 'Managed Python setup failed.' }
        $studioPython = uv python find 3.12 --system
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 was not found.' }
        New-Item -ItemType Directory -Force .artstudio | Out-Null
        $env:UV_PROJECT_ENVIRONMENT = '.artstudio/lock-environment'
        uv export --python $studioPython --frozen --no-hashes --no-emit-project -o .artstudio/dependencies.txt | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Locked requirements export failed.' }
        uv pip install --upgrade --target .artstudio/runtime --python $studioPython -r .artstudio/dependencies.txt
    } else {
        uv sync --locked --python 3.12
    }
    if ($LASTEXITCODE -ne 0) { throw 'Python setup failed.' }
    npm --prefix frontend ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend setup failed.' }
    npm --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally {
    $env:UV_PROJECT_ENVIRONMENT = $previousProjectEnvironment
    Pop-Location
}

