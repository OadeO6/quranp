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
-- A sign of life, which also brings back a session that was lost. Of two at once the
-- later one counts.
UPDATE worker_session SET last_seen_at = greatest(last_seen_at, $3), state = 'live'
WHERE worker = $1 AND session = $2 AND state <> 'gone'
RETURNING *;

-- name: EndSession :one
UPDATE worker_session SET state = 'gone', last_seen_at = $3
WHERE worker = $1 AND session = $2
RETURNING *;

-- name: LoseSilentSessions :many
-- It waits for nobody: a session that somebody holds at this moment is just giving a
-- sign of life, being given a job, or saying bye.
UPDATE worker_session SET state = 'lost'
WHERE id IN (
    SELECT silent.id FROM worker_session AS silent
    WHERE silent.state = 'live' AND silent.last_seen_at <= sqlc.arg(silent_since)
    ORDER BY silent.id
    FOR NO KEY UPDATE SKIP LOCKED
)
RETURNING id;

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

-- name: WorkersOfPools :many
-- What is known of the workers of each pool, by the build they run and the
-- largest job they take.
SELECT
    pool::text AS pool, coalesce(build, '')::text AS build,
    coalesce(max_size, 'infinity')::double precision AS largest,
    bool_or(state = 'live' AND last_seen_at > sqlc.arg(silent_since)::timestamptz)::boolean AS live,
    max(last_seen_at)::timestamptz AS last_seen_at
FROM worker_session, unnest(pools) AS pool
GROUP BY pool, coalesce(build, ''), coalesce(max_size, 'infinity');

-- name: JobsTooLarge :many
-- Jobs that wait in a pool although they are larger than a size.
SELECT public_id FROM job_active
WHERE pool = $1 AND state = 'waiting' AND coalesce(size, 0) > sqlc.arg(above)::double precision
ORDER BY coalesce(size, 0)
LIMIT sqlc.arg(at_most)::integer;

-- name: JobsWantedElsewhere :many
-- Jobs of a kind that wait in one pool while somebody wants them in another, and
-- that are larger than one size and no larger than another. From each job found it
-- goes on to the next, past all the others who want the same.
WITH RECURSIVE found AS (
    (
        SELECT one.size, one.job_id FROM job_holder AS one
        WHERE one.kind = $1 AND one.waits_in = sqlc.arg(here)::text AND one.pool = sqlc.arg(wanted)::text
            AND one.size > sqlc.arg(above)::double precision AND one.size <= sqlc.arg(up_to)::double precision
            AND one.released_at IS NULL AND one.pool <> one.waits_in
        ORDER BY one.size, one.job_id LIMIT 1
    )
    UNION ALL
    SELECT next.size, next.job_id FROM found CROSS JOIN LATERAL (
        SELECT one.size, one.job_id FROM job_holder AS one
        WHERE one.kind = $1 AND one.waits_in = sqlc.arg(here)::text AND one.pool = sqlc.arg(wanted)::text
            AND (one.size, one.job_id) > (found.size, found.job_id) AND one.size <= sqlc.arg(up_to)::double precision
            AND one.released_at IS NULL AND one.pool <> one.waits_in
        ORDER BY one.size, one.job_id LIMIT 1
    ) AS next
)
SELECT job.public_id FROM found JOIN job_active AS job ON job.id = found.job_id
WHERE job.state = 'waiting'
LIMIT sqlc.arg(at_most)::integer;

-- name: JobsOfSession :many
SELECT * FROM job_active WHERE session_id = $1 ORDER BY id;

-- name: LockActives :many
-- In one order, so that two reports can't wait for each other.
SELECT * FROM job_active WHERE public_id = ANY (sqlc.arg(public_ids)::text[]) ORDER BY id FOR UPDATE;

-- name: JobsWithoutLiveWorker :many
-- That only jobs with a session are meant, a join alone doesn't tell Postgres, which
-- then reads all that wait.
SELECT job_active.public_id FROM job_active
JOIN worker_session ON worker_session.id = job_active.session_id
WHERE worker_session.state <> 'live' AND job_active.session_id IS NOT NULL
ORDER BY job_active.id;

-- name: JobsWithWorkers :many
-- Every job a worker has, for its time limits.
SELECT public_id, kind, state, given_at, started_at, last_mark_at, stop_reason, stop_asked_at
FROM job_active WHERE session_id IS NOT NULL;

-- name: JobsExpired :many
SELECT public_id FROM job_active WHERE state = 'waiting' AND expires_at <= sqlc.arg(now)::timestamptz
ORDER BY expires_at LIMIT sqlc.arg(at_most)::integer;

-- name: KeepLine :execrows
-- Brings into line the jobs of a pool whose next try has come, and takes out those
-- that have expired, at most so many. Jobs somebody works on follow with the next look.
UPDATE job_active SET next_try_at = CASE WHEN expires_at <= sqlc.arg(now)::timestamptz THEN expires_at END
WHERE id IN (
    SELECT due.id FROM job_active AS due
    WHERE due.pool = $1 AND due.state = 'waiting' AND coalesce(due.next_try_at, due.expires_at) IS NOT NULL
        AND (due.next_try_at IS NULL OR due.expires_at IS NULL OR due.next_try_at < due.expires_at)
        AND coalesce(due.next_try_at, due.expires_at) <= sqlc.arg(now)::timestamptz
    ORDER BY coalesce(due.next_try_at, due.expires_at)
    LIMIT sqlc.arg(at_most)::integer
    FOR UPDATE SKIP LOCKED
);

-- name: ClaimOldest :many
-- The oldest jobs in the line of a pool. Rows another transaction works on are passed
-- over, so nobody waits and nobody gets the same job.
SELECT * FROM job_active
WHERE pool = $1 AND state = 'waiting' AND next_try_at IS NULL
    AND (expires_at IS NULL OR expires_at > sqlc.arg(now)::timestamptz)
ORDER BY queued_at, id
LIMIT sqlc.arg(at_most)::integer
FOR UPDATE SKIP LOCKED;

-- name: FrontOfLine :many
-- The turns of a pool that have waited longest.
SELECT turn, since, served FROM turn_waiting
WHERE pool = $1
ORDER BY since, served, first LIMIT sqlc.arg(at_most)::integer;

-- name: FrontOfLineUpTo :many
-- The same for a place that takes jobs up to a size: the turns that have waited longest
-- among those with a job for it. The sizes up to that one are taken in six parts, from
-- coarse to fine, and each part group by group (rough_size): of each group the first
-- turns, and of these the first. How many groups there are depends on how many digits
-- the sizes have, and not on how many turns wait. Only in the last part each size is a
-- group of its own, and that holds just the sizes less than a millionth below the limit.
WITH RECURSIVE groups (without, code, below, turn, since, served, first) AS (
    (
        SELECT 52, -1::bigint, rough_size(sqlc.arg(largest)::double precision, 52), NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
        UNION ALL SELECT 47, rough_size(sqlc.arg(largest)::double precision, 52) - 1, rough_size(sqlc.arg(largest)::double precision, 47), NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
        UNION ALL SELECT 42, rough_size(sqlc.arg(largest)::double precision, 47) - 1, rough_size(sqlc.arg(largest)::double precision, 42), NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
        UNION ALL SELECT 37, rough_size(sqlc.arg(largest)::double precision, 42) - 1, rough_size(sqlc.arg(largest)::double precision, 37), NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
        UNION ALL SELECT 32, rough_size(sqlc.arg(largest)::double precision, 37) - 1, rough_size(sqlc.arg(largest)::double precision, 32), NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
        UNION ALL SELECT 0, rough_size(sqlc.arg(largest)::double precision, 32) - 1, rough_size(sqlc.arg(largest)::double precision, 0) + 1, NULL::text, NULL::timestamptz, NULL::bigint, NULL::bigint
    )
    UNION ALL
    -- From a group it goes on to the first turn of the next one.
    SELECT groups.without, next.code, groups.below, next.turn, next.since, next.served, next.first
    FROM groups CROSS JOIN LATERAL (
        (
            SELECT rough_size(one.smallest, 52) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 52 AND one.pool = $1 AND rough_size(one.smallest, 52) > groups.code
            ORDER BY rough_size(one.smallest, 52), one.since, one.served, one.first LIMIT 1
        )
        UNION ALL
        (
            SELECT rough_size(one.smallest, 47) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 47 AND one.pool = $1 AND rough_size(one.smallest, 47) > groups.code
            ORDER BY rough_size(one.smallest, 47), one.since, one.served, one.first LIMIT 1
        )
        UNION ALL
        (
            SELECT rough_size(one.smallest, 42) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 42 AND one.pool = $1 AND rough_size(one.smallest, 42) > groups.code
            ORDER BY rough_size(one.smallest, 42), one.since, one.served, one.first LIMIT 1
        )
        UNION ALL
        (
            SELECT rough_size(one.smallest, 37) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 37 AND one.pool = $1 AND rough_size(one.smallest, 37) > groups.code
            ORDER BY rough_size(one.smallest, 37), one.since, one.served, one.first LIMIT 1
        )
        UNION ALL
        (
            SELECT rough_size(one.smallest, 32) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 32 AND one.pool = $1 AND rough_size(one.smallest, 32) > groups.code
            ORDER BY rough_size(one.smallest, 32), one.since, one.served, one.first LIMIT 1
        )
        UNION ALL
        (
            SELECT rough_size(one.smallest, 0) AS code, one.turn, one.since, one.served, one.first FROM turn_waiting AS one
            WHERE groups.without = 0 AND one.pool = $1 AND rough_size(one.smallest, 0) > groups.code
            ORDER BY rough_size(one.smallest, 0), one.since, one.served, one.first LIMIT 1
        )
    ) AS next
    WHERE next.code < groups.below
)
SELECT line.turn::text AS turn, line.since::timestamptz AS since, line.served::bigint AS served FROM (
    SELECT groups.turn, groups.since, groups.served, groups.first FROM groups WHERE groups.turn IS NOT NULL
    UNION ALL
    -- Those behind the first of each group, if more than one is asked for.
    SELECT more.turn, more.since, more.served, more.first FROM groups CROSS JOIN LATERAL (
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 52 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 52) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    UNION ALL
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 47 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 47) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    UNION ALL
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 42 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 42) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    UNION ALL
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 37 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 37) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    UNION ALL
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 32 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 32) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    UNION ALL
    (
        SELECT one.turn, one.since, one.served, one.first FROM turn_waiting AS one
        WHERE groups.without = 0 AND sqlc.arg(at_most)::integer > 1 AND one.pool = $1 AND rough_size(one.smallest, 0) = groups.code
            AND (one.since, one.served, one.first) > (groups.since, groups.served, groups.first)
        ORDER BY one.since, one.served, one.first LIMIT sqlc.arg(at_most)::integer - 1
    )
    ) AS more
    WHERE groups.turn IS NOT NULL
) AS line
ORDER BY line.since, line.served, line.first LIMIT sqlc.arg(at_most)::integer;

-- name: OldestOfTurns :many
-- The oldest jobs of some turns, each up to a size, for each turn so many. It looks
-- only so far into a turn: SmallOfTurns finds what lies behind that.
SELECT DISTINCT job.id, asked.turn::text AS turn, job.queued_at, job.size
FROM (SELECT unnest(sqlc.arg(turns)::text[]) AS turn, unnest(sqlc.arg(largest)::double precision[]) AS largest) AS asked
CROSS JOIN LATERAL (
    SELECT front.id, front.queued_at, front.size FROM (
        SELECT one.id, one.queued_at, coalesce(one.size, 0)::double precision AS size, one.expires_at FROM job_active AS one
        WHERE one.pool = $1 AND turn_of(one.fairness_key, one.id) = asked.turn AND one.state = 'waiting' AND one.next_try_at IS NULL
        ORDER BY one.queued_at, one.id LIMIT sqlc.arg(look_at)::integer
    ) AS front
    WHERE front.size <= asked.largest AND (front.expires_at IS NULL OR front.expires_at > sqlc.arg(now)::timestamptz)
    ORDER BY front.queued_at, front.id LIMIT sqlc.arg(for_each)::integer
) AS job
ORDER BY job.queued_at, job.id;

-- name: SmallOfTurns :many
-- The same for turns that begin with very many jobs too large: of their smallest jobs
-- the oldest.
SELECT DISTINCT job.id, asked.turn::text AS turn, job.queued_at, job.size
FROM (SELECT unnest(sqlc.arg(turns)::text[]) AS turn, unnest(sqlc.arg(largest)::double precision[]) AS largest) AS asked
CROSS JOIN LATERAL (
    SELECT small.id, small.queued_at, small.size FROM (
        SELECT one.id, one.queued_at, coalesce(one.size, 0)::double precision AS size, one.expires_at FROM job_active AS one
        WHERE one.pool = $1 AND turn_of(one.fairness_key, one.id) = asked.turn AND one.state = 'waiting' AND one.next_try_at IS NULL
            AND coalesce(one.size, 0) <= asked.largest
        ORDER BY coalesce(one.size, 0) LIMIT sqlc.arg(look_at)::integer
    ) AS small
    WHERE small.expires_at IS NULL OR small.expires_at > sqlc.arg(now)::timestamptz
    ORDER BY small.queued_at, small.id LIMIT sqlc.arg(for_each)::integer
) AS job
ORDER BY job.queued_at, job.id;

-- name: LockTurns :exec
-- Makes sure that some turns have a row and that these are ours, in one order: so two
-- who hand out jobs at the same time don't wait for each other in a circle.
INSERT INTO turn (pool, fairness_key, served_at)
SELECT DISTINCT sqlc.arg(pool)::text, named.key, sqlc.arg(served_at)::timestamptz
FROM (SELECT unnest(sqlc.arg(fairness_keys)::text[]) AS key) AS named
ORDER BY named.key
ON CONFLICT (pool, fairness_key) DO UPDATE SET pool = excluded.pool WHERE false;

-- name: TakeTurn :exec
INSERT INTO turn (pool, fairness_key, served_at) VALUES ($1, $2, $3)
ON CONFLICT (pool, fairness_key) DO UPDATE SET served = DEFAULT, served_at = excluded.served_at;

-- name: GiveTurnBack :exec
-- Without its turn the key waits since its oldest job came, as if it was never served.
DELETE FROM turn WHERE pool = $1 AND fairness_key = $2 AND served_at = $3;

-- name: ForgetOldTurns :exec
-- But for those that wait at this moment: they go on counting from it.
DELETE FROM turn WHERE served_at < sqlc.arg(before)
    AND NOT EXISTS (SELECT FROM turn_waiting AS line WHERE line.pool = turn.pool AND line.turn = turn.fairness_key);

-- name: ClaimChosen :many
SELECT * FROM job_active
WHERE id = ANY (sqlc.arg(ids)::bigint[]) AND pool = $1 AND state = 'waiting' AND next_try_at IS NULL
    AND (expires_at IS NULL OR expires_at > sqlc.arg(now)::timestamptz)
ORDER BY id
FOR UPDATE SKIP LOCKED;
