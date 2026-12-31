"""Letting go of jobs through the outbox."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Version 2 of the table of Jobline's client library. A test holds the result against what
# the library says today; when that changes, a new migration follows.
JOB_OUTBOX_2 = """
ALTER TABLE job_outbox ADD COLUMN call text NOT NULL DEFAULT 'enqueue', ADD COLUMN about text;
UPDATE job_outbox SET about = encode(sha256(convert_to(concat_ws(E'\\n',
    said ->> 'kind', said ->> 'key', said ->> 'holder'), 'UTF8')), 'hex')
FROM (
    SELECT id AS row,
        regexp_replace(body, '(?<!\\\\)((\\\\\\\\)*)\\\\u0000', '\\1\\\\u0001', 'g')::json AS said
    FROM job_outbox
) AS saved
WHERE id = row;  -- the input may hold a NUL, which Postgres can't read
DROP INDEX job_outbox_due;
CREATE INDEX job_outbox_due ON job_outbox (next_try_at, id);
CREATE INDEX job_outbox_about ON job_outbox (about, id);
"""


def upgrade() -> None:
    """Apply it. The version of the program before this one must still work afterwards."""
    op.execute(JOB_OUTBOX_2)
