"""How Alembic runs our migrations: over psycopg, one server at a time."""

import sqlalchemy as sa
from alembic import context

from quranp_backend.diagnostics import tables as _diagnostics
from quranp_backend.files import tables as _files
from quranp_backend.guests import tables as _guests
from quranp_backend.platform import repeats as _repeats
from quranp_backend.platform.database import Base

# Importing a module's tables makes them known to the metadata.
_ALL = (_diagnostics, _files, _guests, _repeats)
SCHEMAS = {"platform", "guests", "files", "diagnostics"}

url = context.config.attributes["database_url"].replace("postgresql://", "postgresql+psycopg://", 1)
engine = sa.create_engine(url, poolclass=sa.NullPool)
with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=lambda name, kind, _: kind != "schema" or name in SCHEMAS,
    )
    with context.begin_transaction():
        # Two copies that start together must not both migrate.
        connection.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('quranp migrations'))"))
        context.run_migrations()
