"""Requests, their results and their translations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_TIME = sa.DateTime(timezone=True)
_JSON = postgresql.JSONB(none_as_null=True, astext_type=sa.Text())


def upgrade() -> None:
    """Apply it. The version of the program before this one must still work afterwards."""
    for schema in ("requests", "translations"):
        op.execute(f"CREATE SCHEMA {schema}")
    op.create_table(
        "translation",
        sa.Column("result", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("edition", sa.String(), nullable=False),
        sa.Column("translator", sa.String(), nullable=False),
        sa.Column("credit", sa.String(), nullable=False),
        sa.Column("texts", _JSON, nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.PrimaryKeyConstraint("result", "source", "version", name=op.f("translation_pkey")),
        schema="translations",
    )
    op.create_table(
        "processing",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("job", sa.String(), nullable=False),
        sa.Column("place", sa.String(), nullable=False),
        sa.Column("build", sa.String(), nullable=False),
        sa.Column("processing_version", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("timings", _JSON, nullable=True),
        sa.Column("created_at", _TIME, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("processing_pkey")),
        sa.UniqueConstraint("job", name=op.f("processing_job_key")),
        schema="requests",
    )
    op.create_table(
        "discarded_job",
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("at", _TIME, nullable=False),
        sa.PrimaryKeyConstraint("kind", "key", name=op.f("discarded_job_pkey")),
        schema="requests",
    )
    op.create_table(
        "request",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("guest", sa.String(), nullable=True),
        sa.Column("file", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("waqf", sa.Boolean(), nullable=False),
        sa.Column("forced", sa.Boolean(), nullable=False),
        sa.Column("sources", _JSON, nullable=False),
        sa.Column("allow_unverified", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("message", sa.String(), nullable=True),
        sa.Column("job_kind", sa.String(), nullable=False),
        sa.Column("job_key", sa.String(), nullable=False),
        sa.Column("job", sa.String(), nullable=True),
        sa.Column("job_sequence", sa.Integer(), nullable=False),
        sa.Column("audio_seconds", sa.Float(), nullable=True),
        sa.Column("processing", sa.String(), nullable=True),
        sa.Column("reused", sa.Boolean(), nullable=False),
        sa.Column("rerun_of", sa.String(), nullable=True),
        sa.Column("rerun_by", sa.String(), nullable=True),
        sa.Column("rerun_as", sa.String(), nullable=True),
        sa.Column("trace", sa.String(), nullable=True),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("identified_at", _TIME, nullable=True),
        sa.Column("running_since", _TIME, nullable=True),
        sa.Column("processed_at", _TIME, nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("look_at", _TIME, nullable=False),
        sa.Column("looks", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "state IN ('received', 'queued', 'processing', 'translating', 'done', 'failed',"
            " 'cancelled')",
            name=op.f("request_state"),
        ),
        sa.CheckConstraint("mode IN ('cpu', 'gpu')", name=op.f("request_mode")),
        sa.CheckConstraint(
            "(state = 'failed') = (reason IS NOT NULL)", name=op.f("request_reason")
        ),
        sa.CheckConstraint(
            "state NOT IN ('translating', 'done') OR processing IS NOT NULL",
            name=op.f("request_processing"),
        ),
        sa.CheckConstraint(
            "(state IN ('done', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name=op.f("request_finished_at"),
        ),
        sa.ForeignKeyConstraint(
            ["processing"], ["requests.processing.id"], name=op.f("request_processing_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("request_pkey")),
        schema="requests",
    )
    for name, columns, where in (
        ("request_file", ["file"], None),
        ("request_guest", ["guest", "created_at", "id"], None),
        ("request_created", ["created_at", "id"], None),
        ("request_state", ["state", "created_at", "id"], None),
        ("request_failed", ["finished_at", "id"], "state = 'failed' AND rerun_as IS NULL"),
        ("request_open", ["look_at"], "state NOT IN ('done', 'failed', 'cancelled')"),
    ):
        op.create_index(
            op.f(name),
            "request",
            columns,
            schema="requests",
            postgresql_where=None if where is None else sa.text(where),
        )
    op.create_table(
        "request_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("request", sa.String(), nullable=False),
        sa.Column("at", _TIME, nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("data", _JSON, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("request_event_pkey")),
        schema="requests",
    )
    op.create_index(
        op.f("request_event_request"), "request_event", ["request", "id"], schema="requests"
    )
    op.create_table(
        "time_record",
        sa.Column("request", sa.String(), nullable=False),
        sa.Column("finished_at", _TIME, nullable=False),
        sa.Column("mode_asked", sa.String(), nullable=False),
        sa.Column("mode_used", sa.String(), nullable=False),
        sa.Column("reused", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("build", sa.String(), nullable=False),
        sa.Column("audio_seconds", sa.Float(), nullable=False),
        sa.Column("identify_s", sa.Float(), nullable=False),
        sa.Column("queue_s", sa.Float(), nullable=False),
        sa.Column("start_s", sa.Float(), nullable=False),
        sa.Column("run_s", sa.Float(), nullable=False),
        sa.Column("parts", _JSON, nullable=False),
        sa.Column("translate_s", sa.Float(), nullable=False),
        sa.Column("lost_s", sa.Float(), nullable=False),
        sa.Column("total_s", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("request", name=op.f("time_record_pkey")),
        schema="requests",
    )
    op.create_index(
        op.f("time_record_finished_at"), "time_record", ["finished_at"], schema="requests"
    )
