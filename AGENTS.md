# Art Studio

Trabaja dentro de este repositorio. Mantén el dominio independiente de ComfyUI, Pillow, proveedores de nube y transportes. Toda ejecución de ComfyUI pasa por el registro de workflows y por la cola persistente.

Mantén secretos, modelos, bases de datos y medios de trabajo fuera de Git. Ejecuta `uv run pytest`, `uv run ruff check .`, `uv run mypy` y las verificaciones en `frontend/` antes de cerrar un cambio integral. Registra cambios de esquema con Alembic y cambios de contrato en la documentación del consumidor.

