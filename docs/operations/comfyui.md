# Integración con ComfyUI

Ejecuta `art-studio doctor` y `art-studio validate-workflow` desde el checkout. La URL
nativa se toma de `COMFYUI_BASE_URL` y usa HTTP loopback. En Compose, configura
`STUDIO_COMFYUI_URL` y usa `docker compose exec studio art-studio doctor` para
confirmar los checkpoints instalados. Valida también el grafo desde el contenedor.
HTTPX y WebSocket establecen la conexión local sin los proxies del sistema.

El adaptador usa `/system_stats` y `/object_info/{clase}` para diagnóstico y validación, `/prompt` para envío, `/queue` y `/history/{id}` para reconciliar, `/ws` para pasos observados y `/view` para descargar el resultado. El workflow con referencia usa `/upload/image` antes de enviar el grafo. Su directorio de entrada usa nombres determinados por SHA-256 para poder reintentar sin sobrescribir archivos ajenos.

Cada trabajo tiene un prefijo de salida `artstudio/<uuid>/image`. El trabajador espera que la cola visible de ComfyUI esté libre antes de enviar otro trabajo. Los reintentos automáticos se limitan a la comprobación previa. Si hay incertidumbre después de enviar, conserva el ID, busca el resultado y ofrece reconciliación. La cancelación solo elimina el UUID pendiente mediante `POST /queue`. El flujo evita el interruptor global de ComfyUI.

Para una sola ejecución de diagnóstico real:

```powershell
uv run python scripts/verify_generation.py --checkpoint 'CHECKPOINT-DEVUELTO-POR-DOCTOR'
```

Este comando registra una imagen real e imprime los pasos recibidos. Usa el mismo directorio de datos que el estudio, así que detén su proceso temporalmente o selecciona otro `DATA_DIR`. Con el modo administrado usa `& $studioPython scripts/verify_generation.py --checkpoint 'CHECKPOINT-DEVUELTO-POR-DOCTOR'` tras preparar `PYTHONPATH`.

[Especificación de rutas de ComfyUI](https://docs.comfy.org/development/comfyui-server/comms_routes) · [Código de ComfyUI 0.48.1](https://github.com/Comfy-Org/ComfyUI/blob/v0.48.1/server.py)

