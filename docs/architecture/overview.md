# Arquitectura

La campaña de Craft Essences recibe catálogo e ilustración mediante un adaptador de solo lectura e infiere briefs mediante un proveedor visual. La migración `0003` agrega campañas, entradas, briefs versionados e intentos. Los intentos reutilizan los trabajos, revisiones, medios y asignaciones del estudio. El coordinador ejecuta por fases dentro del trabajador persistente, con Qwen antes de ComfyUI. La comprobación del grafo ejecutado precede a la ingesta y la sincronización privada precede a la revisión. [Operación y recuperación de la campaña](../operations/craft-essences.md)

El monolito modular ejecuta FastAPI, SQLite y un trabajador de generación en el mismo proceso. React consume la API del estudio. ComfyUI ejecuta inferencia en su propio proceso y entorno Python.

```mermaid
flowchart LR
  React[React] --> API[API Studio v1]
  API --> App[Servicios de aplicación]
  App --> SQLite[(SQLite)]
  App --> Disk[(Objetos locales)]
  Worker[Trabajador de generación] --> SQLite
  Worker --> Comfy[ComfyUI local]
  Worker --> Imaging[Validación y derivados]
  Imaging --> Disk
  App --> Private[(S3 privado opcional)]
  App --> CDN[(Bucket de publicación y CDN opcionales)]
  Consumer[Consumidor v1] --> API
  Consumer --> CDN
```

| Ubicación | Responsabilidad |
| --- | --- |
| `src/art_studio/domain` | Categorías, procedencia, estados y reglas de revisión. |
| `src/art_studio/application` | Contratos de generación, brief, planificación, trabajador e ingesta, derechos y publicación. |
| `src/art_studio/infrastructure` | Proveedores ComfyUI y S3, rutas y escrituras locales, Pillow, SQLAlchemy y contrato de embeddings. |
| `src/art_studio/integrations/chaldeai` | Selección de revisiones, ediciones, fallback y DTO del consumidor. |
| `src/art_studio/interfaces` | HTTP versionado, transporte local, validación de entradas y CLI. |
| `frontend` | Vista de trabajo en React y TypeScript, compilada por Vite. |
| `workflows`, `config` | Workflows API, descriptores, perfiles y contratos de familias futuras. |
| `migrations`, `scripts`, `tests` | Esquema versionado, operación de Windows, pruebas y verificación real optativa. |

El núcleo de dominio usa tipos de Python. La aplicación depende de un protocolo para la generación y usa adaptadores concretos para persistencia e imagen en esta versión. Las consultas usan SQLAlchemy. Una migración a PostgreSQL requiere sustituir la configuración del motor, revisar DDL y mecanismos de exclusión del trabajador y probar concurrencia y migraciones.

Una revisión por resultado preserva el historial. Los binarios se almacenan por categoría, proyecto y contenido. Los estados de generación, revisión, derechos, disponibilidad y publicación son independientes.

