"""The first layout."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# The table of Jobline's client library, as version 0.1.0 wants it. A test holds it
# against what the library says today; when that changes, a new migration follows.
JOB_OUTBOX = """
CREATE TABLE job_outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    body        text        NOT NULL,
    traceparent text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    tries       integer     NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);
CREATE INDEX job_outbox_due ON job_outbox (next_try_at);
"""


def upgrade() -> None:
    """Apply it. The version of the program before this one must still work afterwards."""
    for schema in ("platform", "guests", "files", "diagnostics"):
        op.execute(f"CREATE SCHEMA {schema}")
    op.execute(JOB_OUTBOX)
    op.create_table(
        "echo",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("say", sa.String(), nullable=False),
        sa.Column("asked_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("job", sa.String(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "said", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("failure", sa.String(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('waiting', 'given', 'running', 'done', 'failed', 'cancelled')",
            name=op.f("echo_state"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("echo_pkey")),
        schema="diagnostics",
    )
    op.create_table(
        "video",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("guest", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("video_pkey")),
        schema="files",
    )
    op.create_index(op.f("video_guest"), "video", ["guest"], unique=False, schema="files")
    op.create_table(
        "guest",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("guest_pkey")),
        sa.UniqueConstraint("token_hash", name=op.f("guest_token_hash_key")),
        schema="guests",
    )
    op.create_table(
        "operator_key",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("key_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("operator_key_pkey")),
        sa.UniqueConstraint("key_hash", name=op.f("operator_key_key_hash_key")),
        schema="guests",
    )
    op.create_table(
        "kept_answer",
        sa.Column("caller", sa.String(), nullable=False),
        sa.Column("key_hash", sa.LargeBinary(), nullable=False),
        sa.Column("call", sa.String(), nullable=False),
        sa.Column("body_hash", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.Integer(), nullable=False),
        sa.Column("answer", sa.LargeBinary(), nullable=False),
        sa.Column("kept_until", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("caller", "key_hash", name=op.f("kept_answer_pkey")),
        schema="platform",
    )
    op.create_index(
        op.f("kept_answer_kept_until"),
        "kept_answer",
        ["kept_until"],
        unique=False,
        schema="platform",
    )
    op.create_table(
        "received_event",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("received_event_pkey")),
        schema="platform",
    )
    op.create_index(
        op.f("received_event_received_at"),
        "received_event",
        ["received_at"],
        unique=False,
        schema="platform",
    )
    op.create_table(
        "file",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("video", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("place", sa.String(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(), nullable=False),
        sa.Column("etag", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(state = 'uploaded') = (etag IS NOT NULL)", name=op.f("file_etag")),
        sa.CheckConstraint(
            "(state = 'uploaded') = (uploaded_at IS NOT NULL)", name=op.f("file_uploaded_at")
        ),
        sa.CheckConstraint(
            "kind IN ('raw_video', 'audio', 'silent_video')", name=op.f("file_kind")
        ),
        sa.CheckConstraint("state IN ('registered', 'uploaded')", name=op.f("file_state")),
        sa.CheckConstraint("size > 0", name=op.f("file_size")),
        sa.ForeignKeyConstraint(["video"], ["files.video.id"], name=op.f("file_video_fkey")),
        sa.PrimaryKeyConstraint("id", name=op.f("file_pkey")),
        sa.UniqueConstraint("place", name=op.f("file_place_key")),
        schema="files",
    )
    op.create_index(
        "file_one_of_each_kind",
        "file",
        ["video", "kind"],
        unique=True,
        schema="files",
        postgresql_where=sa.text("state = 'uploaded'"),
    )
    op.create_index(op.f("file_video"), "file", ["video"], unique=False, schema="files")
