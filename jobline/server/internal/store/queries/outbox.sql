-- name: DueEvents :many
-- The events of one job leave in their order: one waits until those before it
-- have arrived.
SELECT * FROM outbox
WHERE next_try_at <= sqlc.arg(now)::timestamptz
    AND NOT EXISTS (
        SELECT FROM outbox AS earlier WHERE earlier.job_id = outbox.job_id AND earlier.id < outbox.id
    )
ORDER BY id
LIMIT sqlc.arg(at_most)::integer;

-- name: EventArrived :exec
DELETE FROM outbox WHERE id = $1;

-- name: EventFailed :exec
UPDATE outbox SET tries = tries + 1, next_try_at = $2 WHERE id = $1;

-- name: OutboxState :one
-- Without events, oldest is the time given.
SELECT count(*) AS waiting, coalesce(min(created_at), sqlc.arg(now))::timestamptz AS oldest FROM outbox;

-- name: CountJobs :many
SELECT kind, pool, state, count(*) AS jobs FROM job_active GROUP BY kind, pool, state;

-- name: CountWorkers :one
SELECT count(*) FROM worker_session WHERE state = 'live';
