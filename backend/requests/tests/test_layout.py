"""The database's layout: the migrations, the tables in the code and the library agree."""

import psycopg
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from jobline_client import OUTBOX_SCHEMA
from jobline_testing.databases import Databases
from quranp_backend.main import migrate
from quranp_backend.platform.database import Base

SCHEMAS = {"platform", "guests", "files", "diagnostics", "requests", "translations"}


def test_the_migrations_make_what_the_code_expects(database: str) -> None:
    migrate(database)  # again, which changes nothing
    engine = sa.create_engine(database.replace("postgresql://", "postgresql+psycopg://"))
    with engine.connect() as connection:
        options = {
            "include_schemas": True,
            "compare_server_default": True,
            "include_name": lambda name, kind, _: kind != "schema" or name in SCHEMAS,
        }
        context = MigrationContext.configure(connection, opts=options)
        assert compare_metadata(context, Base.metadata) == []
    engine.dispose()
    assert {table.schema for table in Base.metadata.tables.values()} == SCHEMAS


def outbox_columns(url: str) -> list[tuple[object, ...]]:
    query = """
        SELECT column_name, data_type, is_nullable, column_default, is_identity
        FROM information_schema.columns WHERE table_name = 'job_outbox' ORDER BY ordinal_position
    """
    with psycopg.connect(url) as connection:
        indexes = "SELECT indexdef FROM pg_indexes WHERE tablename = 'job_outbox' ORDER BY 1"
        return connection.execute(query).fetchall() + connection.execute(indexes).fetchall()


def test_the_outbox_is_the_one_the_library_wants(database: str, databases: Databases) -> None:
    wanted = databases.new()
    with psycopg.connect(wanted) as connection:
        connection.execute(OUTBOX_SCHEMA)
    assert outbox_columns(database) == outbox_columns(wanted)
