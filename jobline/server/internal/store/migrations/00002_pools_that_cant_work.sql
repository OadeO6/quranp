-- What is needed to fail those, and only those, who asked for a pool that can't
-- work; and to find who is next, and what is to be settled, at the same cost
-- however many jobs wait and however many people hold one of them. It goes on in
-- 00003 to 00005.
--
-- The version before is at work meanwhile, and there may be very many jobs. So what
-- keeps others waiting is over in a moment, however many there are, and what takes
-- long keeps nobody waiting: new columns and tables first (this one), then the
-- indexes, then the triggers, and in the end what the triggers would have written for
-- the jobs that were there before.

-- +goose Up

-- Every transaction of the version before takes job_active first, so this does too, or
-- the two would wait for each other. It doesn't wait long, because whoever comes after
-- it waits as well: `jobline migrate` tries again.
SET LOCAL lock_timeout = '1s';
LOCK TABLE job_active, job_holder IN ACCESS EXCLUSIVE MODE;

-- pool is where a holder wants the job to run; empty for holders from before this
-- column, who want it where it is. The other three say of the job what its own row
-- says too: where it waits, its kind and its size. With them those who want a job
-- elsewhere are found without a look at every job that waits.
ALTER TABLE job_holder
    ADD COLUMN pool text,
    ADD COLUMN waits_in text,
    ADD COLUMN kind text,
    ADD COLUMN size double precision;

-- Whoever moves a job, its holders' rows follow: also when the program is the version
-- before this one, which knows nothing of them and may take over again during an
-- update. Otherwise the search would find the same jobs for ever, and never get to
-- those behind them.
-- +goose StatementBegin
CREATE FUNCTION holders_follow_their_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE job_holder SET waits_in = NEW.pool WHERE job_id = NEW.id AND waits_in IS DISTINCT FROM NEW.pool;
    RETURN NULL;
END
$$;
-- +goose StatementEnd
CREATE TRIGGER holders_follow_their_job AFTER UPDATE OF pool ON job_active
    FOR EACH ROW WHEN (OLD.pool IS DISTINCT FROM NEW.pool) EXECUTE FUNCTION holders_follow_their_job();

-- Who takes turns: the fairness key, or the job itself without one.
CREATE FUNCTION turn_of(fairness_key text, id bigint) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE
    RETURN coalesce('key:' || fairness_key, 'job:' || id::text);

-- One row for each turn with a job in line: where it stands among the turns of its
-- pool. since and served are when it was last served, as `turn` says; for one that
-- never was, when its oldest job came, and 0. first is that job, smallest the size of
-- its smallest.
CREATE TABLE turn_waiting (
    pool     text             NOT NULL,
    turn     text             NOT NULL,
    since    timestamptz      NOT NULL,
    served   bigint           NOT NULL,
    first    bigint           NOT NULL,
    smallest double precision NOT NULL,
    PRIMARY KEY (pool, turn)
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);
CREATE INDEX turn_waiting_line ON turn_waiting (pool, since, served, first);

-- Who is first among those with a job up to some size? In the line itself any number of
-- others may stand before them. So it is also kept for each size apart, and for groups of
-- sizes, coarse and fine: the sizes up to a limit are always a few such groups together,
-- as the numbers up to 1234 are 0-999, 1000-1199, 1200-1229 and 1230-1234.
--
-- A group is a size without its last binary digits. The code of a size is its floating
-- point number read as a whole one, which keeps their order: without the last 52 digits
-- all sizes from one power of two to the next are the same, and with each 5 more there
-- are 32 groups for one before.
CREATE FUNCTION rough_size(size double precision, without integer) RETURNS bigint LANGUAGE sql IMMUTABLE PARALLEL SAFE
    RETURN (('x' || encode(float8send(size + 0.0), 'hex'))::bit(64)::bigint >> without) << without;
CREATE INDEX turn_waiting_size_52 ON turn_waiting (pool, rough_size(smallest, 52), since, served, first);
CREATE INDEX turn_waiting_size_47 ON turn_waiting (pool, rough_size(smallest, 47), since, served, first);
CREATE INDEX turn_waiting_size_42 ON turn_waiting (pool, rough_size(smallest, 42), since, served, first);
CREATE INDEX turn_waiting_size_37 ON turn_waiting (pool, rough_size(smallest, 37), since, served, first);
CREATE INDEX turn_waiting_size_32 ON turn_waiting (pool, rough_size(smallest, 32), since, served, first);
CREATE INDEX turn_waiting_size_0 ON turn_waiting (pool, rough_size(smallest, 0), since, served, first);

-- The turns whose line a transaction has changed, for as long as it lasts: at its end
-- they are looked at, each once. No other transaction ever sees a row of this, so a
-- crash has nothing to bring back.
CREATE UNLOGGED TABLE turn_changed (
    by_transaction xid8 NOT NULL,
    pool           text NOT NULL,
    turn           text NOT NULL,
    PRIMARY KEY (by_transaction, pool, turn)
) WITH (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 1000);

-- +goose Down

DROP TABLE turn_waiting, turn_changed;
DROP FUNCTION rough_size, turn_of;
DROP TRIGGER holders_follow_their_job ON job_active;
DROP FUNCTION holders_follow_their_job;
ALTER TABLE job_holder DROP COLUMN pool, DROP COLUMN waits_in, DROP COLUMN kind, DROP COLUMN size;
