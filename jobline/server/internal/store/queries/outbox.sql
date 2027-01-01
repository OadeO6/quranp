-- name: DueEvents :many
-- The events of one job leave in their order: one waits until those before it
-- have arrived. They are also put off together, so that while the receiver is
-- away the events that can't leave yet aren't looked at again and again. busy
-- are the jobs that have an event on its way.
SELECT * FROM outbox
WHERE next_try_at <= sqlc.arg(now)::timestamptz
    AND NOT job_id = ANY (sqlc.arg(busy)::bigint[])
    AND NOT EXISTS (
        SELECT FROM outbox AS earlier WHERE earlier.job_id = outbox.job_id AND earlier.id < outbox.id
    )
ORDER BY next_try_at, id
LIMIT sqlc.arg(at_most)::integer;

-- name: EventsArrived :exec
DELETE FROM outbox WHERE id = ANY (sqlc.arg(ids)::bigint[]);

-- name: EventFailed :exec
UPDATE outbox SET next_try_at = $3, tries = tries + CASE WHEN id = $1 THEN 1 ELSE 0 END
WHERE job_id = $2;

-- name: OutboxState :one
-- Without events, oldest is the time given.
SELECT count(*) AS waiting, coalesce(min(created_at), sqlc.arg(now))::timestamptz AS oldest FROM outbox;

-- name: CountJobs :many
SELECT kind, pool, state, count(*) AS jobs FROM job_active GROUP BY kind, pool, state;

-- name: CountWorkers :one
SELECT count(*) FROM worker_session WHERE state = 'live';
