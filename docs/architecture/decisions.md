# Decisiones de arquitectura

## ADR 001 · SQLite y un proceso

La operación inicial se concentra en Windows y una GPU. SQLite con claves foráneas y WAL ofrece persistencia transaccional simple. Un bloqueo del directorio de datos impide iniciar dos trabajadores sobre la misma biblioteca. La migración a varios procesos requerirá un mecanismo de adquisición de trabajos y aislamiento del proveedor.

## ADR 002 · ComfyUI por loopback

Art Studio valida y parametriza grafos revisados, persiste el UUID antes de `POST /prompt` y observa cola e historial. ComfyUI ejecuta en su instalación independiente. Una respuesta de envío perdida se reconcilia por UUID. Si falta evidencia, el estado pasa a desconocido y el operador puede reconciliarlo sin repetir automáticamente la solicitud.

## ADR 003 · Separación de originales, derechos y entrega

Cada revisión puede conservar un maestro local y varios derivados. Una decisión artística habilita asignación local. La publicación requiere una declaración de derechos sustentada con evidencia y un destino separado. El consumidor recibe identificadores y derivados ordenados por ancho.

## ADR 004 · Obra auxiliar y fuentes oficiales

El arte oficial requiere procedencia explícita. Una URL en el catálogo de referencias se registra como dato y requiere una importación aparte para obtener una revisión local. Las capas mantienen alfa si la fuente lo aporta. Las variaciones tienen su propia biblioteca y un consumidor puede seleccionar ediciones y usar fallback oficial cuando exista una asignación autorizada.

