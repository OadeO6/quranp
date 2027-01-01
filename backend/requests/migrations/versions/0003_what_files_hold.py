"""Uploads in parts, and the sound that is in a file."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply it. The version of the program before this one must still work afterwards."""
    op.create_table(
        "audio",
        sa.Column("audio_hash", sa.String(), nullable=False),
        sa.Column("place", sa.String(), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("extractor", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("audio_hash", name=op.f("audio_pkey")),
        schema="files",
    )
    for column in (
        sa.Column("upload", sa.String()),
        sa.Column("part_size", sa.Integer()),
        sa.Column("audio", sa.String()),
        sa.Column("audio_warnings", postgresql.JSONB(none_as_null=True, astext_type=sa.Text())),
        sa.Column("file_hash", sa.String()),
    ):
        op.add_column("file", column, schema="files")
    op.create_check_constraint(
        op.f("file_upload"), "file", "(upload IS NULL) = (part_size IS NULL)", schema="files"
    )
    op.create_foreign_key(
        op.f("file_audio_fkey"),
        "file",
        "audio",
        ["audio"],
        ["audio_hash"],
        source_schema="files",
        referent_schema="files",
    )
    op.create_index(op.f("file_audio"), "file", ["audio"], schema="files")
