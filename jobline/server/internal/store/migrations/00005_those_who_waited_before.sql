-- Brings the turns into turn_waiting whose jobs were in line before the triggers of
-- 00004. It goes through all turns once, in the order in which a transaction looks at
-- its own, and does the same for each as the triggers do. So it doesn't matter which of
-- the two comes to a turn first, and they never wait for each other in a circle. Every few
-- hundred turns are saved, so nobody waits long for one of them.
--
-- If it is interrupted it begins again, which changes nothing for the turns it did.

-- +goose NO TRANSACTION
-- +goose Up

SET statement_timeout = 0;
-- A commit for every few hundred turns needn't wait for the disk: what comes after it, such
-- as the note that this migration is done, can't be there without it.
SET synchronous_commit = off;
-- +goose StatementBegin
DO $$
DECLARE
    next record;
    last_pool text := '';
    last_turn text := '';
BEGIN
    LOOP
        SELECT array_agg(pool ORDER BY pool, turn) AS pools, array_agg(turn ORDER BY pool, turn) AS turns INTO next FROM (
            SELECT DISTINCT job.pool, turn_of(job.fairness_key, job.id) AS turn FROM job_active AS job
            WHERE job.state = 'waiting' AND job.next_try_at IS NULL
                AND (job.pool, turn_of(job.fairness_key, job.id)) > (last_pool, last_turn)
            ORDER BY 1, 2 LIMIT 200
        ) AS following;
        EXIT WHEN next.pools IS NULL;
        PERFORM keep_turns(next.pools, next.turns);
        COMMIT;
        last_pool := next.pools[cardinality(next.pools)];
        last_turn := next.turns[cardinality(next.turns)];
    END LOOP;
END
$$;
-- +goose StatementEnd
ANALYZE turn_waiting;
RESET synchronous_commit;
RESET statement_timeout;

-- +goose Down

DELETE FROM turn_waiting;
