# Contrato de consumo CHALDE.AI v1

Cada consumidor se registra como proyecto. Las entidades usan identificadores externos estables, tipo y región. Una asignación enlaza una revisión específica con propósito, edición y prioridad. La marca `official` distingue el arte oficial de una reinterpretación generada.

| Ruta de lectura | Comportamiento |
| --- | --- |
| `GET /api/v1/consumers/{consumer}/assets` | Devuelve revisiones aprobadas y asignaciones activas locales. Acepta `entity_type` e `entity_id` juntos y filtros `region`, `purpose` y `edition`. |
| `GET /api/v1/consumers/{consumer}/media/{id}` | Entrega un derivado asociado a una revisión aprobada bajo el mismo consumidor. |
| `GET /api/v1/consumers/{consumer}/manifest` | Exporta el catálogo publicado con URLs CDN, ediciones y formatos responsivos. |

Ejemplo local:

```text
GET /api/v1/consumers/chalde-ai/assets?entity_type=environment&entity_id=studio.pilot.tidal-observatory&region=global&purpose=hero-background&edition=pilot
```

Los resultados por entidad priorizan la región solicitada y admiten la región global. Dentro de ese orden se aplica la prioridad de asignación. Una edición sin variante publicada o aprobada puede usar una asignación oficial de la edición `default` para el mismo propósito. Selecciona el derivado adecuado a tu viewport mediante `width`, `height` y `mime`. El consumidor debe señalar las ediciones artísticas con la procedencia disponible.

La API local requiere el proceso del estudio y funciona con ComfyUI desconectado. Para consumo fuera del host, descarga un manifiesto publicado tras configurar un CDN autorizado y utilízalo como archivo versionado. Ese manifiesto incluye únicamente activos autorizados y puede consumirse con el estudio apagado. Una publicación retirada requiere regenerar los manifiestos copiados.

[Ejemplo ilustrativo de manifiesto](manifest.example.json). Los IDs, el dominio y los metadatos del ejemplo son sintéticos.


## Fuente e integración de Craft Essences

Art Studio solo lee en el origen configurado en `CE_SOURCE_URL` y comprueba que sea loopback. Usa `GET /api/v1/accounts` para verificar el perfil NA. Si aparecen varios, usa `CE_SOURCE_PROFILE` para seleccionar uno explícitamente. `GET /api/v1/accounts/{profile}` trae el roster completo, y se descartan los campos de copia y de cuenta después de deduplicar por región e ID. Se pagina `GET /api/v1/gallery/NA/essences?limit=60&offset=N` y se verifica que la revisión no cambie durante la enumeración. Para una identidad seleccionada se consulta `GET /api/v1/gallery/NA/essences/{id}?revision=REV` y `GET /api/v1/gallery/NA/essences/{id}/art?purpose=full&revision=REV`.

El origen observado provee los campos indispensables. Si el API o los originales no están disponibles, `CE_SOURCE_MANIFEST` y `CE_ARTWORK_ROOT` habilitan un export privado, explícito y de solo lectura. Su raíz JSON contiene `version: "1.0"`, `entries` y, opcionalmente, `copies`. Cada elemento en `entries` contiene `region: "NA"`, `catalog_id` entero positivo, `name`, `category`, `catalog_revision` y `artwork` con ruta POSIX relativa bajo la raíz configurada. También admite `number`, `rarity`, `description`, `artwork_width`, `artwork_height`, `artwork_sha256`, `existing_background` y `reason`. Exporta una fila por identidad poseída. El esquema rechaza IDs duplicados, rutas absolutas y escapes de raíz. Un original ausente o inseguro bloquea esa entrada.

`GET /api/v1/consumers/chalde-ai/craft-essence-environments` ofrece el manifiesto `1.0` para `chalde-ai`, `craft_essence`, región `NA`, propósito `hero-background` y edición `exhibition-v1`. La identidad usa `entity_id` como string del ID de catálogo. Cada asignación activa incluye IDs de activo y revisión, y derivados responsivos con rol, dimensiones, MIME, SHA-256, disponibilidad y URL privada estable del resolver de Studio. Una URL privada puede resolverse con caché local o R2 mediante Studio aunque la inferencia esté apagada. La opción `?public=true` usa el filtro de publicación y derechos vigente.

`?index=true` opta por el índice privado `1.1`. Agrega `media_id`, `role` y `coverage` con el ámbito, los conteos y la lista explícita de identidades de campaña sin asignación. La proyección contrasta las asignaciones activas con el inventario bajo la misma transacción de lectura y falla si existen duplicados, asignaciones fuera de la campaña o derivados omitidos. `digest` es SHA-256 del JSON UTF-8 con claves ordenadas, caracteres no ASCII escapados y separadores compactos, excluyendo únicamente `digest`. Las rutas 1.0 y el filtro público conservan su comportamiento.

CHALDE.AI consulta el índice desde el servidor y publica sus propias rutas privadas del mismo origen. La ficha consume WebP de 1080 px en móvil y 1536 px en escritorio. La ilustración oficial se abre por su ruta Atlas local. Una ficha excluida, sin asignación o con un fallo de medio conserva su escena local. La entrega de archivos sin caché requiere Art Studio y CHALDE.AI. ComfyUI y Ollama pueden permanecer apagados.

La instalación combinada con Docker admite derivados locales aprobados, cuyo
contenido se verifica por SHA-256. Configura `CHALDEA_STUDIO_ALLOW_LOCAL=0` para
exigir la verificación remota del índice. Los maestros permanecen en el estudio
y ambos modos usan las mismas rutas privadas.

Para una instalación nueva, usa la [guía de Docker](../operations/docker.md). En el arranque nativo, Art Studio usa el puerto 8766 y CHALDE.AI el 8765. Usa **Settings → Craft Essence environments → Refresh private artwork** después de aprobar o cambiar una asignación.

## Aprobación editorial de la exhibición

Haz un respaldo privado de SQLite con la API de backup y comprueba su integridad antes de aplicar cambios. Los medios quedan en sus almacenes actuales. El preflight enumera las revisiones actuales seleccionadas y produce un SHA-256 para aplicar el mismo plan por identidad y revisión.

```powershell
$studioPython = uv python find 3.12 --system
$env:PYTHONPATH = '.artstudio/runtime;src'
$audit = '.artstudio/backups/exhibition-review-local'
& $studioPython -X utf8 scripts/approve_ce_exhibition.py --audit "$audit/preflight.json"
$plan = Get-Content -Raw "$audit/preflight.json" | ConvertFrom-Json
& $studioPython -X utf8 scripts/approve_ce_exhibition.py --apply $plan.plan_sha256 --audit "$audit/applied-plan.json"
```

Los nombres de auditoría son nuevos en cada ejecución. Cada decisión aplicada usa el servicio **Aprobar y asignar**, queda vinculada al digest y conserva el estado anterior en la auditoría. Lee el manifiesto privado y el público después de aplicar. La representación previa de la base y de las asignaciones permite ensayar una restauración aislada. Para revertir toda la transacción en producción, utiliza el respaldo únicamente tras comprobar que no hay cambios posteriores que preservar.

El despliegue futuro con Studio apagado requiere un proveedor privado independiente, un manifiesto versionado y una identidad R2 de servidor de solo lectura limitada al alcance de entrega, o un servicio autenticado. La publicación se tramita por separado con derechos documentados.
