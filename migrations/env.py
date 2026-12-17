from alembic import context

from art_studio.config import Settings
from art_studio.infrastructure.persistence.ce_models import metadata
from art_studio.infrastructure.persistence.db import Database


def migrate(connection):
    context.configure(connection=connection, target_metadata=metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    migrate(connection)
else:
    db = Database(Settings().data_dir / "studio.sqlite3")
    with db.engine.connect() as connection:
        migrate(connection)
