# Especificación de metadatos

| Tabla | Datos y relaciones |
| --- | --- |
| `projects` | ID estable y nombre visible. También permite registrar proyectos consumidores. |
| `collections` | Proyecto, categoría y nombre. La membresía de un activo requiere la misma categoría y proyecto. |
| `external_references` | Referencias oficiales por proyecto, URL y región, con procedencia, ID externo y condiciones. |
| `assets` | UUID, proyecto, categoría, colección, título, descripción, etiquetas, favorito, fuente, ID externo de origen, región, creación y número de revisión preferida. |
| `jobs` | UUID, proyecto, lote, reintento padre, estado, prioridad, solicitud estructurada, snapshot del grafo, ID externo, progreso, tiempos y diagnóstico. |
| `revisions` | UUID, número por activo, trabajo opcional, hash maestro, procedencia, estado editorial, derechos, evidencia y publicación. |
| `media` | UUID, revisión, rol, clave de objeto, dimensiones, MIME, tamaño, SHA-256, alfa, configuración de compresión y disponibilidades. |
| `review_decisions` | Decisiones por revisión con fecha, estado y nota. |
| `assignments` | Consumidor, tipo e ID de entidad, región, propósito, edición, prioridad, estado activo y revisión asignada. |

Las claves autogeneradas emplean UUID. Se guardan tiempos UTC y la API incluye la zona en ISO 8601. SQLite contiene metadatos y enlaces. Los objetos residen fuera de la base. Las copias exactas pueden compartir el mismo objeto en un proyecto y categoría y conservar sus respectivas identidades editoriales.

La procedencia generada almacena proveedor, nombre descubierto del checkpoint, workflow y versión, parámetros efectivos, semilla, tamaño solicitado e ID externo. La paleta y los detalles de procesamiento se derivan de los píxeles registrados. Un valor `null` para el hash o licencia del checkpoint indica que el operador todavía carece de esa evidencia. Una lista vacía de LoRA representa el grafo base sin nodos LoRA. Los perfiles de compatibilidad se documentan por separado.

