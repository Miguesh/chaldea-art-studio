# Art Studio con Docker

Desde la raíz del repositorio, con Docker y Compose:

```console
docker compose up -d --build --wait
docker compose logs studio
```

Abre [Art Studio](http://127.0.0.1:8766). Compose aplica las migraciones en el
primer inicio y guarda la base de datos, los objetos, la cola y la caché en
`studio-state`. Cambia `STUDIO_PORT` si el puerto está ocupado. La publicación
del puerto se limita a 127.0.0.1. Mantén la aplicación en una instalación
personal y local.

## Probar el flujo editorial

La [demo de portafolio](../../README.md#run-the-portfolio-demo) usa un proyecto de
Compose y un volumen separados. Exporta los resultados a CSV y JSON para revisar
el flujo sin modelos ni credenciales.

En **Biblioteca**, importa una imagen de prueba que puedas usar y registra su
procedencia. En **Revisión**, aprueba su revisión. En **Asignaciones**, crea una
asignación para el proyecto consumidor **studio**, con un tipo y un identificador
de prueba. Consulta `/api/v1/consumers/studio/assets` y abre una URL de
derivado devuelta por el manifiesto. El maestro queda en almacenamiento privado.

## ComfyUI, Ollama y CHALDE.AI

Para generar, mantén ComfyUI en ejecución y configura `STUDIO_COMFYUI_URL`. El
valor del contenedor apunta a `http://host.docker.internal:8188`. Instala en
ComfyUI un checkpoint compatible con el perfil de workflow. Los modelos y
checkpoints se instalan por separado. Para los briefs visuales configura
`STUDIO_OLLAMA_URL` y `CE_VISION_MODEL`. El flujo por omisión usa
`qwen3-vl:8b-instruct`.

Para conectar ambos proyectos, clona Art Studio junto al repositorio CHALDEAI.
Desde la raíz de **CHALDEAI** ejecuta:

```console
docker compose -f compose.yaml -f compose.studio.yaml up -d --build --wait
```

Crea tu cuenta NA en CHALDE.AI, instala su catálogo Atlas y registra tus Craft
Essences. En Studio, carga el inventario de Craft Essences y revisa qué
originales tienen disponibilidad y procedencia. Sigue las instrucciones de
[campaña](craft-essences.md) para seleccionar identidades y aprobar revisiones.
El modo local verifica los archivos y derivados por SHA-256 antes de la
revisión. El modo S3 verifica los objetos privados remotos.

## R2 privado

En el entorno de Compose, configura `STORAGE_PROVIDER=s3`, `S3_ENDPOINT_URL`,
`S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY_ID` y `S3_SECRET_ACCESS_KEY`.
Mantén el bucket privado. Para que la consola exija verificación remota,
configura también `CHALDEA_STUDIO_ALLOW_LOCAL=0` en la instalación combinada.
La [guía S3](s3.md) describe la sincronización y recuperación.

## Copias y actualización

Ejecuta `docker compose stop` antes de copiar `studio:/state/.` con
`docker compose cp`. Para restaurar, usa un proyecto nuevo con un volumen vacío,
crea el contenedor con `docker compose up --no-start`, copia la copia de seguridad
a `studio:/state/` y ejecuta:

```console
docker compose run --rm --no-deps --user root studio chown -R chaldea:chaldea /state
docker compose up -d --wait
```

Usa el mismo nombre de proyecto durante todos los pasos. Para actualizar conserva
el volumen y ejecuta `docker compose up -d --build --wait`. Guarda copias
privadas separadas de cualquier bucket y de la configuración con secretos.
