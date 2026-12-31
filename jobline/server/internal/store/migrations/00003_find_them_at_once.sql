-- The indexes for the queries of 00002. Each is made while everybody goes on working,
-- which takes a while when many jobs wait. It waits for transactions that began before
-- it, as long as they take, and nobody waits for it.
--
-- One that was interrupted stays behind and is of no use, so each is dropped before it
-- is made: then this can begin again.

-- +goose NO TRANSACTION
-- +goose Up

SET statement_timeout = 0;
SET lock_timeout = 0;

-- Those who want a job elsewhere than where it waits.
DROP INDEX CONCURRENTLY IF EXISTS job_holder_elsewhere;
CREATE INDEX CONCURRENTLY job_holder_elsewhere ON job_holder (kind, waits_in, pool, size, job_id)
    WHERE released_at IS NULL AND pool <> waits_in;
-- Who asked first for each pool a job is wanted in, and who comes next.
DROP INDEX CONCURRENTLY IF EXISTS job_holder_wish;
CREATE INDEX CONCURRENTLY job_holder_wish ON job_holder (job_id, pool, since, holder) WHERE released_at IS NULL;
-- Who let go last.
DROP INDEX CONCURRENTLY IF EXISTS job_holder_released;
CREATE INDEX CONCURRENTLY job_holder_released ON job_holder (job_id, released_at) WHERE released_at IS NOT NULL;

-- Jobs too large for every worker.
DROP INDEX CONCURRENTLY IF EXISTS job_active_size;
CREATE INDEX CONCURRENTLY job_active_size ON job_active (pool, coalesce(size, 0)) WHERE state = 'waiting';

-- The line of a pool: its waiting jobs that could be handed out now. A job isn't in
-- line while next_try_at is set. When that time comes, the hand-out empties it; and
-- it sets it to expires_at once a job has expired, until the timers drop that job. So
-- neither those that have to wait nor those that came too late are looked at again
-- and again. (job_active_queue does the same for the version before this one, and
-- goes with the next migration.)
DROP INDEX CONCURRENTLY IF EXISTS job_active_line;
CREATE INDEX CONCURRENTLY job_active_line ON job_active (pool, queued_at, id) WHERE state = 'waiting' AND next_try_at IS NULL;
DROP INDEX CONCURRENTLY IF EXISTS job_active_due;
CREATE INDEX CONCURRENTLY job_active_due ON job_active (pool, coalesce(next_try_at, expires_at))
    WHERE state = 'waiting' AND coalesce(next_try_at, expires_at) IS NOT NULL
        AND (next_try_at IS NULL OR expires_at IS NULL OR next_try_at < expires_at);
-- The jobs of one turn in line, the oldest and the smallest first.
DROP INDEX CONCURRENTLY IF EXISTS job_active_turn;
CREATE INDEX CONCURRENTLY job_active_turn ON job_active (pool, turn_of(fairness_key, id), queued_at, id)
    WHERE state = 'waiting' AND next_try_at IS NULL;
DROP INDEX CONCURRENTLY IF EXISTS job_active_turn_size;
CREATE INDEX CONCURRENTLY job_active_turn_size ON job_active (pool, turn_of(fairness_key, id), coalesce(size, 0))
    WHERE state = 'waiting' AND next_try_at IS NULL;

-- So that Postgres knows from the start what these are good for.
ANALYZE job_active;
ANALYZE job_holder;

RESET lock_timeout;
RESET statement_timeout;

-- +goose Down

DROP INDEX job_active_size, job_active_line, job_active_due, job_active_turn, job_active_turn_size;
DROP INDEX job_holder_elsewhere, job_holder_wish, job_holder_released;
