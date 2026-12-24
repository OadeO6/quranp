-- Queries about workers and about handing out jobs.

-- name: SaveSession :one
-- A session that said bye stays gone.
INSERT INTO worker_session (worker, session, pools, slots, max_size, build, state, hello_at, last_seen_at)
VALUES ($1, $2, $3, $4, $5, $6, 'live', $7, $7)
ON CONFLICT (worker, session) DO UPDATE SET
    pools = excluded.pools, slots = excluded.slots, max_size = excluded.max_size,
    build = excluded.build, state = 'live', last_seen_at = excluded.last_seen_at
WHERE worker_session.state <> 'gone'
RETURNING *;

-- name: SeeSession :one
-- A sign of life, which also brings back a session that was lost.
UPDATE worker_session SET last_seen_at = $3, state = 'live'
WHERE worker = $1 AND session = $2 AND state <> 'gone'
RETURNING *;

-- name: EndSession :one
UPDATE worker_session SET state = 'gone', last_seen_at = $3
WHERE worker = $1 AND session = $2
RETURNING *;

-- name: LoseSilentSessions :many
UPDATE worker_session SET state = 'lost'
WHERE id IN (
    SELECT silent.id FROM worker_session AS silent
    WHERE silent.state = 'live' AND silent.last_seen_at <= sqlc.arg(silent_since)
    ORDER BY silent.id
    FOR UPDATE
)
RETURNING *;

-- name: SessionIsLive :one
SELECT EXISTS (SELECT FROM worker_session WHERE id = $1 AND state = 'live');

-- name: ForgetOldSessions :exec
DELETE FROM worker_session
WHERE state <> 'live' AND last_seen_at < sqlc.arg(before)
    AND NOT EXISTS (SELECT FROM job_active WHERE job_active.session_id = worker_session.id);

-- name: LiveSessions :many
-- Which of these still live. They can't say bye before this transaction ends.
SELECT id FROM worker_session
WHERE id = ANY (sqlc.arg(ids)::bigint[]) AND state = 'live'
ORDER BY id
FOR SHARE;

-- name: GivenToSessions :many
SELECT * FROM job_active
WHERE session_id = ANY (sqlc.arg(session_ids)::bigint[]) AND state = 'given'
ORDER BY id;

-- name: JobsOfSession :many
SELECT * FROM job_active WHERE session_id = $1 ORDER BY id;

-- name: LockActives :many
-- In one order, so that two reports can't wait for each other.
SELECT * FROM job_active WHERE public_id = ANY (sqlc.arg(public_ids)::text[]) ORDER BY id FOR UPDATE;

-- name: JobsWithoutLiveWorker :many
SELECT job_active.public_id FROM job_active
JOIN worker_session ON worker_session.id = job_active.session_id
WHERE worker_session.state <> 'live'
ORDER BY job_active.id;

-- name: JobsUnderTimeLimits :many
-- What the timers look at: every job a worker has, and those that expired. Two
-- halves, so that each finds its rows by its own small index.
SELECT public_id, kind, state, given_at, started_at, last_mark_at, stop_reason, stop_asked_at, expires_at
FROM job_active WHERE session_id IS NOT NULL
UNION ALL
SELECT public_id, kind, state, given_at, started_at, last_mark_at, stop_reason, stop_asked_at, expires_at
FROM job_active WHERE state = 'waiting' AND expires_at <= sqlc.arg(now)::timestamptz;

-- name: ClaimOldest :many
-- The oldest jobs of a pool whose time has come. Rows another transaction works
-- on are passed over, so nobody waits and nobody gets the same job.
SELECT * FROM job_active
WHERE pool = $1 AND state = 'waiting'
    AND (next_try_at IS NULL OR next_try_at <= sqlc.arg(now)::timestamptz)
    AND (expires_at IS NULL OR expires_at > sqlc.arg(now)::timestamptz)
ORDER BY queued_at, id
LIMIT sqlc.arg(at_most)::integer
FOR UPDATE SKIP LOCKED;

-- name: WaitingToBePlaced :many
-- For each fairness key its oldest jobs that some place could take. A key that
-- has thousands waiting can't push the others out of sight.
SELECT id, turn_key, queued_at, size FROM (
    SELECT id, queued_at, size,
        coalesce('key:' || fairness_key, 'job:' || id)::text AS turn_key,
        row_number() OVER (PARTITION BY coalesce('key:' || fairness_key, 'job:' || id) ORDER BY queued_at, id) AS nth
    FROM job_active
    WHERE pool = $1 AND state = 'waiting'
        AND (next_try_at IS NULL OR next_try_at <= sqlc.arg(now)::timestamptz)
        AND (expires_at IS NULL OR expires_at > sqlc.arg(now)::timestamptz)
        AND (sqlc.narg(largest)::double precision IS NULL OR coalesce(size, 0) <= sqlc.narg(largest))
) AS waiting
WHERE nth <= sqlc.arg(for_each_key)::integer
ORDER BY queued_at, id;

-- name: Turns :many
SELECT fairness_key, served, served_at FROM turn WHERE pool = $1 AND fairness_key = ANY (sqlc.arg(keys)::text[]);

-- name: TakeTurn :exec
INSERT INTO turn (pool, fairness_key, served_at) VALUES ($1, $2, $3)
ON CONFLICT (pool, fairness_key) DO UPDATE SET served = DEFAULT, served_at = excluded.served_at;

-- name: GiveTurnBack :exec
-- Without its turn the key waits since its oldest job came, as if it was never served.
DELETE FROM turn WHERE pool = $1 AND fairness_key = $2 AND served_at = $3;

-- name: ForgetOldTurns :exec
DELETE FROM turn WHERE served_at < sqlc.arg(before);

-- name: ClaimChosen :many
SELECT * FROM job_active
WHERE id = ANY (sqlc.arg(ids)::bigint[]) AND pool = $1 AND state = 'waiting'
ORDER BY id
FOR UPDATE SKIP LOCKED;
