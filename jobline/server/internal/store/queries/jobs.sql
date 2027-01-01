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

-- name: LockWaiting :many
-- Locks the keys and the rows of some waiting jobs, in the order everything does. It
-- waits for nobody: a job whose key or row somebody else has at this moment is left out.
WITH named AS MATERIALIZED (
    SELECT id, kind, key FROM job_active WHERE public_id = ANY (sqlc.arg(public_ids)::text[])
), mine AS MATERIALIZED (
    SELECT id FROM named WHERE pg_try_advisory_xact_lock(hashtextextended(kind || chr(31) || key, 0))
)
SELECT job.* FROM job_active AS job JOIN mine ON mine.id = job.id
WHERE job.state = 'waiting'
ORDER BY job.id
FOR UPDATE OF job SKIP LOCKED;

-- name: LockActiveByKey :one
SELECT * FROM job_active WHERE kind = $1 AND key = $2 FOR UPDATE;

-- name: SaveActive :exec
UPDATE job_active SET
    state = $2, pool = $3, expires_at = $4, next_try_at = $5, tries = $6, lost_free_used = $7,
    sequence = $8, attempt = $9, session_id = $10, given_at = $11, started_at = $12,
    last_mark_at = $13, last_mark_number = $14, progress = $15, stop_reason = $16,
    stop_asked_at = $17
WHERE id = $1;

-- name: SaveWaiting :exec
-- What changes of a job that goes on waiting, for many at once.
UPDATE job_active AS job SET pool = changed.pool, sequence = changed.sequence
FROM (
    SELECT
        unnest(sqlc.arg(ids)::bigint[]) AS id, unnest(sqlc.arg(pools)::text[]) AS pool,
        unnest(sqlc.arg(sequences)::integer[]) AS sequence
) AS changed
WHERE job.id = changed.id;

-- name: DeleteActive :exec
DELETE FROM job_active WHERE id = $1;

-- name: DeleteActives :exec
DELETE FROM job_active WHERE id = ANY (sqlc.arg(ids)::bigint[]);

-- name: AddHolder :exec
INSERT INTO job_holder (job_id, holder, since, released_at, pool, waits_in, kind, size)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8);

-- name: ReleaseHolder :execrows
-- Who lets go later has the later time, also if it began to ask before the other:
-- the last to let go is the one who hears how the job ended.
UPDATE job_holder SET released_at = greatest(
    sqlc.arg(released_at)::timestamptz,
    (SELECT max(before.released_at) + interval '1 microsecond' FROM job_holder AS before WHERE before.job_id = $1)
)
WHERE job_holder.job_id = $1 AND job_holder.holder = $2 AND job_holder.released_at IS NULL;

-- name: KeepWishes :exec
-- Before a job moves: holders from before wishes were kept want it where it is until
-- now. That it waits elsewhere then, the database notes with each holder by itself.
UPDATE job_holder SET pool = sqlc.arg(here)::text, kind = $2, size = $3
WHERE job_id = $1 AND pool IS NULL AND released_at IS NULL;

-- name: Holders :many
SELECT * FROM job_holder WHERE job_id = $1 ORDER BY since, holder;

-- name: FirstHolders :many
-- The holders of many jobs, of each at most so many: with fewer, these are all.
SELECT one.* FROM unnest(sqlc.arg(job_ids)::bigint[]) AS wanted (id) CROSS JOIN LATERAL (
    SELECT * FROM job_holder WHERE job_holder.job_id = wanted.id LIMIT sqlc.arg(of_each)::integer
) AS one
ORDER BY one.job_id, one.since, one.holder;

-- name: ReleaseHolders :exec
-- Lets go of these holders of many jobs, each at the time that belongs to it.
UPDATE job_holder AS one SET released_at = gone.at
FROM (
    SELECT
        unnest(sqlc.arg(job_ids)::bigint[]) AS job_id, unnest(sqlc.arg(holders)::text[]) AS holder,
        unnest(sqlc.arg(released_at)::timestamptz[]) AS at
) AS gone
WHERE one.job_id = gone.job_id AND one.holder = gone.holder;

-- name: EverHeld :one
SELECT EXISTS (SELECT FROM job_holder WHERE job_id = $1 AND holder = $2);

-- name: WishedPools :many
-- The pools in which those who need a job want it, whoever asked first before the
-- others. From one pool it goes on to the next, however many want the same.
WITH RECURSIVE wished AS (
    (
        SELECT one.pool, one.since, one.holder FROM job_holder AS one
        WHERE one.job_id = $1 AND one.released_at IS NULL AND one.pool IS NOT NULL
        ORDER BY one.pool, one.since, one.holder LIMIT 1
    )
    UNION ALL
    SELECT next.pool, next.since, next.holder FROM wished CROSS JOIN LATERAL (
        SELECT one.pool, one.since, one.holder FROM job_holder AS one
        WHERE one.job_id = $1 AND one.released_at IS NULL AND one.pool > wished.pool
        ORDER BY one.pool, one.since, one.holder LIMIT 1
    ) AS next
)
SELECT wish.pool::text AS pool FROM (
    SELECT wished.pool, wished.since, wished.holder FROM wished
    UNION ALL
    -- holders from before wishes were kept, who want it where it is
    (
        SELECT sqlc.arg(here)::text, old.since, old.holder FROM job_holder AS old
        WHERE old.job_id = $1 AND old.released_at IS NULL AND old.pool IS NULL
        ORDER BY old.since, old.holder LIMIT 1
    )
) AS wish
ORDER BY wish.since, wish.holder;

-- name: ReleaseWishers :many
-- Lets go of those who want a job in a pool, whoever asked first before the others, at
-- most so many at once. As with ReleaseHolder, they let go later than all before them.
WITH released AS (
    UPDATE job_holder AS one SET released_at = greatest(
        sqlc.arg(released_at)::timestamptz,
        (SELECT max(before.released_at) + interval '1 microsecond' FROM job_holder AS before WHERE before.job_id = $1)
    )
    FROM (
        SELECT job_id, holder FROM job_holder
        WHERE job_id = $1 AND pool = sqlc.arg(pool)::text AND released_at IS NULL
        ORDER BY since, holder LIMIT sqlc.arg(at_most)::integer
    ) AS failing
    WHERE one.job_id = failing.job_id AND one.holder = failing.holder
    RETURNING one.holder, one.since
)
SELECT holder FROM released ORDER BY since, holder;

-- name: SaveAttempt :exec
INSERT INTO job_attempt (
    job_id, number, worker, state, given_at, started_at, ended_at, failure_reason, failure_message
) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (job_id, number) DO UPDATE SET
    state = excluded.state, started_at = excluded.started_at, ended_at = excluded.ended_at,
    failure_reason = excluded.failure_reason, failure_message = excluded.failure_message;

-- name: Attempts :many
SELECT * FROM job_attempt WHERE job_id = $1 ORDER BY number;

-- name: AttemptsOf :many
SELECT * FROM job_attempt WHERE job_id = ANY (sqlc.arg(job_ids)::bigint[]) ORDER BY job_id, number;

-- name: InsertHistories :copyfrom
INSERT INTO job_history (
    id, public_id, kind, key, state, pool, fairness_key, size, input, result, failure_reason,
    failure_message, progress, holders, released, attempts, attempt, sequence, traceparent,
    created_at, queued_at, given_at, started_at, finished_at
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21,
    $22, $23, $24
);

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

-- name: AddEvents :copyfrom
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

-- name: AddManyToOutbox :exec
-- The same for many events, which leave in the order given here. One that belongs to no
-- trace has an empty traceparent.
INSERT INTO outbox (event_id, job_id, body, traceparent, created_at, next_try_at)
SELECT
    added.event_id, added.job_id, added.body::json, nullif(added.traceparent, ''), sqlc.arg(created_at)::timestamptz,
    greatest(sqlc.arg(created_at)::timestamptz, (SELECT max(before.next_try_at) FROM outbox AS before WHERE before.job_id = added.job_id))
FROM (
    SELECT
        unnest(sqlc.arg(event_ids)::text[]) AS event_id, unnest(sqlc.arg(job_ids)::bigint[]) AS job_id,
        unnest(sqlc.arg(bodies)::text[]) AS body, unnest(sqlc.arg(traceparents)::text[]) AS traceparent,
        generate_subscripts(sqlc.arg(event_ids)::text[], 1) AS number
) AS added
ORDER BY added.number;

-- name: ActiveKindsAndPools :many
-- What the configuration must still know: where jobs are, and where somebody
-- wants them. The server can't start before this is answered, however many jobs
-- wait, so it reads each job and each holder once, and joins nothing: whoever wants a
-- job where it is adds nothing to that.
SELECT kind, pool, sum(jobs)::bigint AS jobs FROM (
    SELECT kind, pool, count(*) AS jobs FROM job_active GROUP BY kind, pool
    UNION ALL
    SELECT kind::text, pool::text, count(DISTINCT job_id) FROM job_holder
    WHERE released_at IS NULL AND pool <> waits_in
    GROUP BY kind, pool
) AS used
GROUP BY kind, pool ORDER BY kind, pool;
