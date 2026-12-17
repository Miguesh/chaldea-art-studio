param(
    [string]$SourceRoot = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'CHALDEAI'),
    [ValidateRange(1024,65535)][int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $SourceRoot).Path
$packages = Join-Path $root '.venv/Lib/site-packages'
if (-not (Test-Path -LiteralPath $packages -PathType Container)) {
    throw 'Instala las dependencias de CHALDE.AI antes de iniciar el catálogo.'
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "El puerto $Port ya tiene un servicio activo."
}
$python = uv python find 3.12 --system
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 no está disponible.' }
$previous = $env:PYTHONPATH
Push-Location -LiteralPath $root
try {
    $env:PYTHONPATH = "$(Join-Path $root 'src');$packages"
    @'
import sys

import uvicorn
from fastapi.responses import JSONResponse

from chaldea_ai.bootstrap import create_runtime
from chaldea_ai.interfaces.web import create_web_app

app = create_web_app(create_runtime())

@app.middleware("http")
async def reads_only(request, call_next):
    if request.method != "GET":
        return JSONResponse({"detail": "Art Studio source accepts GET only"}, status_code=405)
    return await call_next(request)

uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), server_header=False, access_log=False)
'@ | & $python -u - $Port
    if ($LASTEXITCODE -ne 0) { throw "La fuente salió con código $LASTEXITCODE." }
} finally {
    $env:PYTHONPATH = $previous
    Pop-Location
}
