# Almacenamiento y caché

`.artstudio/objects` contiene maestros y derivados agrupados por categoría, proyecto y hash del maestro. Los archivos se validan con Pillow, con límites de bytes, píxeles y formatos, y se escriben de manera atómica. La API local sirve archivos por IDs de medios registrados. La ruta lógica y los detalles de credenciales permanecen en el backend.

El procesador conserva el original byte a byte. Aplica orientación EXIF al generar derivados, conserva la relación de aspecto y mantiene el alfa cuando existe. El ancho máximo de entrega es 2560 píxeles y los escalones inferiores evitan ampliar imágenes. La base guarda la configuración de compresión de cada derivado.

Con S3, cada objeto sincronizado se relee y se compara por tamaño exacto y SHA-256. Los reintentos se reanudan por objeto. La aplicación verifica integridad del contenido, independientemente del ETag remoto. El trabajador registra una revisión por trabajo aunque la ingesta se repita.

`CACHE_BUDGET_MB` controla el caché temporal de lecturas remotas. El caché elimina primero los objetos menos usados al superar el límite. Los objetos privados sincronizados pueden pasar a estado solo remoto mediante expulsión explícita de derivados, tras comprobar todas las referencias y volver a leer el objeto. Los maestros permanecen en el almacén local. Las decisiones de revisión y archivo conservan los originales. El presupuesto se aplica al caché remoto y la vista de configuración muestra por separado la ocupación de la biblioteca persistente.


## Imágenes de origen de la campaña

`DATA_DIR/ce-source-cache` es una caché privada separada con límite `CE_SOURCE_CACHE_MB` de 128 MiB por defecto. Guarda solo originales solicitados para inferencia y previsualización, con verificación de hashes. Solo los fondos generados entran en la biblioteca de objetos y en R2. Los maestros generados quedan como PNG y cada fondo tiene WebP de 1536, 1080 y 320 píxeles de ancho. Las alertas del volumen de campaña se configuran con `CE_STORAGE_WARN_GB` y `CE_STORAGE_HIGH_GB`.

La exhibición privada entrega los derivados a CHALDE.AI por la API de consumidor. El caché de la consola retiene únicamente sus WebP solicitados y se configura en el repositorio de CHALDE.AI. El script `scripts/verify_ce_exhibition_remote.py` valida una muestra por SHA-256 desde una copia aislada de la base, con el almacén local vacío, caché de lectura desactivada y los servicios de generación inaccesibles.
