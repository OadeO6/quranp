-- Queries about jobs. A transaction that enqueues a key, or moves a job between
-- job_active and job_history, first takes LockKey and only then row locks. So
-- for one key such changes happen one after another, and can't deadlock.

-- name: LockKey :exec
SELECT pg_advisory_xact_lock(hashtextextended(sqlc.arg(kind)::text || chr(31) || sqlc.arg(key)::text, 0));

-- name: InsertActive :one
INSERT INTO job_active (
    public_id, kind, key, state, pool, fairness_key, size, input, traceparent, created_at, queued_at,
    expires_at
) VALUES (
    $1, $2, $3, 'waiting', $4, $5, $6, $7, $8, $9, $9, $10
)
RETURNING *;

-- name: ReviveActive :one
-- Puts a finished job back among the active ones under its old row ID.
INSERT INTO job_active (
    id, public_id, kind, key, state, pool, fairness_key, size, input, traceparent, created_at,
    queued_at, sequence, attempt
) OVERRIDING SYSTEM VALUE VALUES (
    $1, $2, $3, $4, 'waiting', $5, $6, $7, $8, $9, $10, $11, $12, $13
)
RETURNING *;

-- name: KeyOf :one
-- In one statement, so that a job on its way in or out of the history is found.
SELECT kind, key FROM job_active WHERE job_active.public_id = $1
UNION ALL
SELECT kind, key FROM job_history WHERE job_history.public_id = $1
LIMIT 1;

-- name: FindActive :one
SELECT * FROM job_active WHERE public_id = $1;

-- name: LockActive :one
SELECT * FROM job_active WHERE public_id = $1 FOR UPDATE;

-- name: LockActiveByKey :one
SELECT * FROM job_active WHERE kind = $1 AND key = $2 FOR UPDATE;

-- name: SaveActive :exec
UPDATE job_active SET
    state = $2, pool = $3, expires_at = $4, next_try_at = $5, tries = $6, lost_free_used = $7,
    sequence = $8, attempt = $9, session_id = $10, given_at = $11, started_at = $12,
    last_mark_at = $13, last_mark_number = $14, progress = $15, stop_reason = $16,
    stop_asked_at = $17
WHERE id = $1;

-- name: DeleteActive :exec
DELETE FROM job_active WHERE id = $1;

-- name: AddHolder :exec
INSERT INTO job_holder (job_id, holder, since, released_at) VALUES ($1, $2, $3, $4);

-- name: ReleaseHolder :execrows
UPDATE job_holder SET released_at = $3
WHERE job_id = $1 AND holder = $2 AND released_at IS NULL;

-- name: Holders :many
SELECT * FROM job_holder WHERE job_id = $1 ORDER BY since, holder;

-- name: SaveAttempt :exec
INSERT INTO job_attempt (
    job_id, number, worker, state, given_at, started_at, ended_at, failure_reason, failure_message
) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (job_id, number) DO UPDATE SET
    state = excluded.state, started_at = excluded.started_at, ended_at = excluded.ended_at,
    failure_reason = excluded.failure_reason, failure_message = excluded.failure_message;

-- name: Attempts :many
SELECT * FROM job_attempt WHERE job_id = $1 ORDER BY number;

-- name: InsertHistory :exec
INSERT INTO job_history (
    id, public_id, kind, key, state, pool, fairness_key, size, input, result, failure_reason,
    failure_message, progress, holders, released, attempts, attempt, sequence, traceparent,
    created_at, queued_at, given_at, started_at, finished_at
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21,
    $22, $23, $24
);

-- name: FindHistory :one
SELECT * FROM job_history WHERE public_id = $1;

-- name: FindHistoryHeldBy :one
SELECT * FROM job_history
WHERE kind = $1 AND key = $2 AND (
    sqlc.arg(holder)::text = ANY (holders || released)
    OR EXISTS (
        SELECT FROM job_history_holder AS late
        WHERE late.job_id = job_history.id AND late.finished_at = job_history.finished_at
            AND late.holder = sqlc.arg(holder)::text
    )
)
ORDER BY finished_at DESC, id DESC
LIMIT 1;

-- name: FindDone :one
SELECT * FROM job_history
WHERE kind = $1 AND key = $2 AND state = 'done'
ORDER BY finished_at DESC, id DESC
LIMIT 1;

-- name: AddLateHolder :exec
INSERT INTO job_history_holder (job_id, finished_at, holder, since) VALUES ($1, $2, $3, $4);

-- name: CountReuse :one
UPDATE job_history SET sequence = sequence + 1 WHERE id = $1 AND finished_at = $2 RETURNING sequence;

-- name: ReleaseHolderFromHistory :execrows
UPDATE job_history SET
    holders = array_remove(holders, sqlc.arg(holder)::text),
    released = array_append(released, sqlc.arg(holder)::text)
WHERE id = $1 AND finished_at = $2 AND sqlc.arg(holder)::text = ANY (holders);

-- name: DeleteHistory :exec
DELETE FROM job_history WHERE id = $1 AND finished_at = $2;

-- name: ListFailed :many
SELECT * FROM job_history
WHERE state = 'failed'
    AND (sqlc.narg(kind)::text IS NULL OR kind = sqlc.narg(kind))
    AND (sqlc.narg(reason)::text IS NULL OR failure_reason = sqlc.narg(reason))
    AND (sqlc.narg(pool)::text IS NULL OR pool = sqlc.narg(pool))
    AND (sqlc.narg(failed_from)::timestamptz IS NULL OR finished_at >= sqlc.narg(failed_from))
    AND (sqlc.narg(failed_until)::timestamptz IS NULL OR finished_at <= sqlc.narg(failed_until))
    AND (
        sqlc.narg(before_at)::timestamptz IS NULL
        OR (finished_at, id) < (sqlc.narg(before_at), sqlc.narg(before_id)::bigint)
    )
ORDER BY finished_at DESC, id DESC
LIMIT sqlc.arg(at_most)::integer;

-- name: OldestFailed :many
SELECT public_id, finished_at, id FROM job_history
WHERE state = 'failed'
    AND (sqlc.narg(kind)::text IS NULL OR kind = sqlc.narg(kind))
    AND (sqlc.narg(reason)::text IS NULL OR failure_reason = sqlc.narg(reason))
    AND (sqlc.narg(pool)::text IS NULL OR pool = sqlc.narg(pool))
    AND (sqlc.narg(failed_from)::timestamptz IS NULL OR finished_at >= sqlc.narg(failed_from))
    AND finished_at <= sqlc.arg(failed_until)::timestamptz
    AND (
        sqlc.narg(after_at)::timestamptz IS NULL
        OR (finished_at, id) > (sqlc.narg(after_at), sqlc.narg(after_id)::bigint)
    )
ORDER BY finished_at, id
LIMIT sqlc.arg(at_most)::integer;

-- name: AddEvent :exec
INSERT INTO job_event (job_id, attempt, kind, at, data) VALUES ($1, $2, $3, $4, $5);

-- name: AddMarks :exec
-- All marks of a report at once. There can be thousands, after a long time
-- without an answer, and a statement for each would take longer than a step may.
INSERT INTO job_event (job_id, attempt, kind, at, data)
SELECT
    unnest(sqlc.arg(job_ids)::bigint[]), unnest(sqlc.arg(attempts)::integer[]), 'progress',
    sqlc.arg(now)::timestamptz, unnest(sqlc.arg(data)::text[])::json;

-- name: SaveMarks :exec
UPDATE job_active AS job SET
    last_mark_at = sqlc.arg(now)::timestamptz, last_mark_number = marked.number, progress = marked.progress::json
FROM (
    SELECT
        unnest(sqlc.arg(job_ids)::bigint[]) AS id, unnest(sqlc.arg(numbers)::integer[]) AS number,
        unnest(sqlc.arg(progress)::text[]) AS progress
) AS marked
WHERE job.id = marked.id;

-- name: Events :many
SELECT * FROM job_event WHERE job_id = $1 ORDER BY id;

-- name: AddToOutbox :exec
-- Behind an event of the same job that was put off, it is put off too.
INSERT INTO outbox (event_id, job_id, body, traceparent, created_at, next_try_at)
VALUES ($1, $2, $3, $4, $5, greatest($5, (SELECT max(next_try_at) FROM outbox WHERE job_id = $2)));

-- name: ActiveKindsAndPools :many
-- What the configuration must still know.
SELECT kind, pool, count(*) AS jobs FROM job_active GROUP BY kind, pool ORDER BY kind, pool;
