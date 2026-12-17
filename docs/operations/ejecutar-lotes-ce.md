# Ejecutar lotes de Craft Essences desde PowerShell

El comando de lotes llama al API local de Art Studio y usa su cola persistente. La redacción de briefs y el control visual opcional se hacen con Ollama, y la generación se hace con ComfyUI. El comando se ejecuta desde PowerShell y no necesita abrir un chat de Codex.

## 1. Arranca los servicios

Mantén abiertos CHALDE.AI en `127.0.0.1:8765`, Ollama en `127.0.0.1:11434` con `qwen3-vl:8b-instruct` y ComfyUI en `127.0.0.1:8188` con Illustrious XL v2.0. Configura tu almacenamiento local o privado en `.env`. Arranca Art Studio desde la raíz del repositorio y deja abierta esa terminal.

```powershell
.\scripts\Start-Studio.ps1 -ManagedRuntime
```

`-ManagedRuntime` usa el intérprete administrado por uv. Si la instalación ya funciona, reutilízala. En una instalación nueva, ejecuta `.\scripts\Setup-Studio.ps1 -ManagedRuntime` primero.

Si CHALDE.AI no está abierto, puedes levantar solo la fuente de catálogo en otra terminal del estudio:

```powershell
.\scripts\Start-ChaldeaSource.ps1
```

El iniciador usa las dependencias ya instaladas en el repositorio vecino CHALDEAI y expone el API de solo lectura en `127.0.0.1:8765`. Si la fuente se desconecta durante el análisis, deja esa terminal abierta y usa `-Resume` con el mismo nombre. El comando comprueba la conexión y, si falló una ficha, su revisión fijada antes de volver a ponerla en cola.

## 2. Previsualiza y ejecuta

### Todos los fondos restantes

Con Art Studio abierto, este comando fija la selección elegible del momento y encadena lotes de hasta 50. El número de lotes depende del inventario elegible. Quita `-Start` para ver los tamaños del plan sin crear trabajos ni guardar una selección.

```powershell
.\scripts\Run-CraftEssenceBatch.ps1 -AllRemaining -Name mi-serie-de-fondos -Start -ManagedRuntime
```

El modo de serie aplica el prompt de escenarios desocupados y el control visual de Qwen a cada lote. Intenta como máximo dos reemplazos por identidad si detecta una figura humana o una forma dudosa. Si una duda persiste, la inspección no está disponible o se modifica la revisión mientras se inspecciona, para antes de pasar al siguiente lote. Las aprobaciones existentes se conservan. Los resultados nuevos quedan disponibles para revisión privada en Studio.

La serie permite continuar con los siguientes lotes aunque los anteriores sigan pendientes de aprobación editorial. Los lotes se generan y verifican de uno en uno. El piloto ya aprobado sigue siendo un requisito.

Para retomar, usa el mismo nombre. La serie recupera su selección original, omite lotes completados y reutiliza trabajos, revisiones y controles ya guardados. `-Resume` puede volver a poner en cola fallos confirmados del lote actual. Ante un resultado incierto de ComfyUI, concilia el trabajo en Studio antes de volver a intentarlo.

```powershell
.\scripts\Run-CraftEssenceBatch.ps1 -AllRemaining -Name mi-serie-de-fondos -Resume -ManagedRuntime
```

Los informes se actualizan al cerrar cada lote. En `.artstudio/ce-evidence/mi-serie-de-fondos/` encontrarás `informe.md`, `metricas-por-fondo.csv` y los informes individuales en `lote-01`, `lote-02`, etc. El CSV separa los tiempos de análisis, ComfyUI, R2 e inspección, y conserva los tokens de entrada y salida de Qwen junto con los reintentos.

### Un solo lote

En otra terminal, desde la misma carpeta, elige un nombre que no esté usado. Previsualizar muestra las identidades elegibles elegidas y no registra trabajos.

```powershell
.\scripts\Run-CraftEssenceBatch.ps1 -Count 10 -Name mi-primer-lote -ManagedRuntime
```

Añade `-Start` para ejecutar esa selección. Usa `-InspectScenes` para que Qwen examine después cada fondo y anote si encontró una figura humana o dudosa. El análisis de originales tiene prompts de escenarios desocupados y bloquea menciones figurativas en el prompt positivo. Los resultados del control son evidencia para tu revisión.

```powershell
.\scripts\Run-CraftEssenceBatch.ps1 -Count 10 -Name mi-primer-lote -Start -InspectScenes -ManagedRuntime
```

Cada lote admite entre **1 y 50 identidades nuevas** y requiere el piloto de diez ya aprobado. Si quieres iniciar el siguiente lote mientras aún revisas los fondos anteriores, añade `-AllowPendingReview`. Esa opción conserva las decisiones y las revisiones anteriores. El comando sigue exigiendo que el lote previo haya terminado de generar.

## 3. Retomar y revisar resultados

El comando registra los IDs elegidos antes de ponerlos en cola. Si cierras la terminal que muestra el progreso, Art Studio conserva el lote activo mientras su trabajador siga abierto. Para retomar el seguimiento del lote o iniciar los siguientes, usa `-Resume` con el mismo nombre y opciones. Reutilizar el nombre conserva las identidades del plan. Para pausar el trabajo usa **Pausar** en Studio. Si el API detiene una etapa por un fallo, el comando muestra el motivo. Corrige el servicio o solicita **Reintentar etapa** en la lista de Studio antes de retomar si el fallo persiste.

Los archivos quedan en `.artstudio/ce-evidence/<nombre>`. Deja que el comando exporte sus métricas antes de tomar decisiones editoriales.

| Archivo | Uso |
| --- | --- |
| `informe.md` | Tiempo del lote y tabla por fondo |
| `metricas-por-imagen.csv` | Análisis, generación, R2 y tokens de cada imagen |
| `fondos.jpg` | Contacto de todos los fondos para una primera inspección |
| `control-figuras.json` | Resultados, tiempos y tokens del control opcional |
| `run.json` | Selección persistente que usa el comando para retomar |

Para aprobar o rechazar, abre **Craft Essences** en Studio. **Solo fondo** permite revisar la imagen antes de ver la composición. Si quieres repetir el control después de regenerar un caso, vuelve a ejecutar el mismo comando con `-InspectScenes`. El control reutiliza las comprobaciones de revisiones que ya conoce y añade las nuevas. [Abrir Art Studio](http://127.0.0.1:8766/#craft-essences)
