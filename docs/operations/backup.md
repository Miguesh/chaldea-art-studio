# Copias de seguridad y recuperación

1. Detén Art Studio para realizar una copia coherente.
2. Copia `.artstudio/studio.sqlite3` y `.artstudio/objects` a un destino autorizado. Conserva el archivo WAL si existe y también la configuración no secreta, los descriptores de workflows y los contratos utilizados.
3. Para bibliotecas con derivados solo remotos, incluye un inventario verificado del bucket privado y una copia de los datos remotos conforme a tu política de retención. Conserva credenciales de recuperación por separado.
4. Restaura en un directorio aislado, configura `DATA_DIR` y arranca una instancia usando otro puerto. Verifica los hashes de varios medios y resuelve una asignación antes de sustituir el espacio original.

Para hacer una copia en caliente de SQLite usa su API de backup, como en `scripts/verify_consumer_offline.py`. La validez de un backup en caliente de objetos y metadatos exige una política de instantáneas coherente. El caché es regenerable.

Tras un reinicio el trabajador reanuda la consulta por ID externo. Si ComfyUI perdió su historial, abre el trabajo en Producción e inspecciona su resultado antes de considerar una nueva generación.


En la campaña Craft Essences, la base contiene inventario, procedencia, briefs, control editorial e historial de trabajo. Haz una copia antes de actualizar el esquema y restaura junto a los objetos locales y la configuración privada de R2 correspondiente. Excluye de Git `.artstudio/`, las bases, los modelos y los secretos. Los originales se pueden recuperar desde CHALDE.AI o desde el export configurado. La caché de originales y las capturas de evidencia del piloto quedan fuera del backup operativo normal.
