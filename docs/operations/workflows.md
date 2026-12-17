# Registro de workflows

Exporta **Save (API Format)** en ComfyUI y guarda un archivo `*.api.json` local. Crea un descriptor `*.workflow.json` con ID, versión, título, familia, biblioteca generada, nombre del archivo y mapeo explícito de parámetros. Usa [environment.workflow.json](../../workflows/environment.workflow.json) como referencia. Mantén cada versión inmutable cuando existan trabajos registrados.

```powershell
uv run art-studio validate-workflow --workflow environment --version 1
```

El CLI valida el grafo exportado contra las definiciones instaladas. La API vuelve a validar el grafo después de sustituir sus parámetros. El registro comprueba los nodos permitidos, tipos, entrada y salida de enlaces, opciones, límites, ciclos, conexiones y una única salida. Los nombres de archivo de salida de cada ejecución se construyen con el UUID del trabajo. El registro se carga al arranque.

| Flujo en Crear | Archivo API | Entradas |
| --- | --- | --- |
| Illustrious V1 · Solo prompt | [illustrious_environment.api.json](../../workflows/illustrious_environment.api.json) | Prompt positivo, negativo y ajustes de muestreo |
| Illustrious V2 · Prompt + imagen de referencia | [illustrious_environment.api.V2.json](../../workflows/illustrious_environment.api.V2.json) | Prompts, muestreo y una revisión de imagen obligatoria |

Al seleccionar V2, **Subir imagen de referencia** aparece justo debajo de **Workflow**. Puedes hacer clic, arrastrar una imagen o abrir **Elegir de la biblioteca**. La cola fija el ID de revisión y SHA-256 del maestro, y sube el archivo por contenido a ComfyUI antes de enviar el grafo. V2 conserva el `IPAdapterUnifiedLoader`, el preset PLUS, el peso `0.15` y el intervalo hasta `0.5` del archivo exportado. Al cambiar de versión, el editor carga los prompts, la semilla y los demás valores del archivo seleccionado.

```powershell
uv run art-studio validate-workflow --workflow environment --version 2
```

Con el estudio en marcha, el script puede verificar ambos presets con tu archivo. Envía una generación con los ajustes originales de cada versión y verifica la referencia de V2 mediante su hash.

```powershell
uv run python scripts/verify_illustrious_versions.py 'ruta/a/tu-referencia.png'
```

[Familias y contratos futuros](../../config/workflow-families.json) · [Formato API de ComfyUI](https://github.com/Comfy-Org/docs/blob/main/development/api-development/workflow-api-format.mdx)

## Perfil de Craft Essence

`config/craft-essence-environment-v1.json` usa el grafo registrado `environment@1` con una configuración de generación de 1536 × 864, batch 1, 35 pasos, CFG 5.5, `dpmpp_2m`, `karras` y denoise 1.0. La semilla persiste por intento. El trabajo y la revisión conservan el perfil, la versión del grafo y el SHA-256 validado contra el historial real de ComfyUI. Un reintento confirmado conserva la semilla del intento anterior. Regenerar genera una nueva semilla.

El registro valida todos los nodos y las conexiones del perfil antes de enviar el trabajo. La ilustración íntegra es una entrada de Qwen y de la vista de composición. V1 recibe los dos prompts, la semilla y sus parámetros. Los presets de ejemplo describen un entorno original.
