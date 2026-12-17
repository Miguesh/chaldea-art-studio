# Windows

El proyecto se verificó en Windows con Python 3.12, uv y Node.js 24. Ejecuta PowerShell desde el directorio del proyecto. Los scripts también permiten invocación mediante una ruta absoluta.

```powershell
uv --version
node --version
.\scripts\Setup-Studio.ps1
Copy-Item .env.example .env
.\scripts\Start-Studio.ps1 doctor
.\scripts\Start-Studio.ps1 validate-workflow
.\scripts\Start-Studio.ps1
```

La copia de configuración es opcional. Conserva el `.env` existente cuando ya tengas uno. Art Studio sirve el build en [http://127.0.0.1:8766](http://127.0.0.1:8766). La migración se ejecuta al inicio. Para desarrollo de interfaz, abre otra terminal con `npm --prefix frontend run dev` y visita el puerto 5173.

## Cuando Windows bloquea el ejecutable de .venv

Usa el intérprete 3.12 instalado por uv y un directorio de dependencias independiente y reproducible. Utiliza este procedimiento si se bloquea el lanzador de `.venv`.

```powershell
.\scripts\Setup-Studio.ps1 -ManagedRuntime
.\scripts\Start-Studio.ps1 doctor -ManagedRuntime
.\scripts\Start-Studio.ps1 validate-workflow -ManagedRuntime
.\scripts\Start-Studio.ps1 -ManagedRuntime
```

Los scripts cargan las dependencias bloqueadas en `.artstudio/runtime`. ComfyUI conserva su intérprete y su propio directorio.

## Pruebas y diagnóstico

```powershell
uv run pytest -q
uv run ruff check .
uv run mypy
npm --prefix frontend run check
npm --prefix frontend run build
```

Si usas el modo administrado, sustituye los tres comandos de uv por estos:

```powershell
$studioPython = uv python find 3.12 --system
$env:PYTHONPATH = '.artstudio/runtime;src'
& $studioPython -m pytest -q
& $studioPython -m ruff check .
& $studioPython -m mypy
& $studioPython -m alembic check
```

Para Playwright usa Chrome instalado o ejecuta `npx playwright install chromium` desde `frontend`. Inicia la API aislada en una terminal:

```powershell
$env:APP_PORT = '8767'
$env:DATA_DIR = '.artstudio/e2e'
$env:COMFYUI_BASE_URL = 'http://127.0.0.1:8000'
.\scripts\Start-Studio.ps1 -ManagedRuntime
```

En otra terminal, selecciona Chrome con `$env:PLAYWRIGHT_CHANNEL = 'chrome'` si corresponde y ejecuta `npm --prefix frontend test`. Usa un directorio de datos separado para las pruebas.
