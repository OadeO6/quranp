-- From here on the database keeps turn_waiting itself, for this version and the one
-- before.
--
-- A transaction notes which turns it changed, and at its very end looks at each of
-- them, all in one order. By then it waits for no other lock any more. So people who
-- share a turn hold each other up only for that moment, nobody waits in a circle, also
-- when two programs hand out jobs for a moment, and a thousand jobs of one turn cost
-- one look.

-- +goose Up

SET LOCAL lock_timeout = '1s';
-- Whoever is changing jobs at this moment finishes first, and those jobs count among the
-- ones that were there before (00005).
LOCK TABLE job_active IN SHARE ROW EXCLUSIVE MODE;

-- What is so now of one turn; nothing when it has no job in line.
CREATE FUNCTION turn_now(its_pool text, its_turn text) RETURNS TABLE (since timestamptz, served bigint, first bigint, smallest double precision)
LANGUAGE sql STABLE AS $$
    SELECT coalesce(last.served_at, oldest.queued_at), coalesce(last.served, 0), oldest.id, least_of.size
    FROM (
        SELECT queued_at, id FROM job_active
        WHERE pool = its_pool AND turn_of(fairness_key, id) = its_turn AND state = 'waiting' AND next_try_at IS NULL
        ORDER BY queued_at, id LIMIT 1
    ) AS oldest
    CROSS JOIN (
        SELECT coalesce(size, 0) AS size FROM job_active
        WHERE pool = its_pool AND turn_of(fairness_key, id) = its_turn AND state = 'waiting' AND next_try_at IS NULL
        ORDER BY coalesce(size, 0) LIMIT 1
    ) AS least_of
    LEFT JOIN turn AS last ON last.pool = its_pool AND last.fairness_key = its_turn
$$;

-- keep_turns makes the rows of some turns say what is so now.
-- +goose StatementBegin
CREATE FUNCTION keep_turns(their_pools text[], their_turns text[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    -- First all of the rows are ours, one after another in the one order. Nobody else can
    -- change what is said of these turns then: whoever changed one before has saved it, and
    -- whoever does so later waits for us before that can be seen. A turn without a row gets
    -- one, also if it has no job in line: somebody else may be bringing it in at this
    -- moment, from what was so before our own change, and then this waits for them.
    INSERT INTO turn_waiting (pool, turn, since, served, first, smallest)
    SELECT named.pool, named.turn, coalesce(now.since, 'infinity'), coalesce(now.served, 0), coalesce(now.first, 0), coalesce(now.smallest, 0)
    FROM unnest(their_pools, their_turns) AS named (pool, turn) LEFT JOIN LATERAL turn_now(named.pool, named.turn) AS now ON true
    ORDER BY named.pool, named.turn
    ON CONFLICT (pool, turn) DO UPDATE SET pool = excluded.pool WHERE false; -- which only locks it
    -- This is a statement of its own, and so it sees all that others saved until now.
    UPDATE turn_waiting AS line SET
        since = coalesce(now.since, 'infinity'), served = coalesce(now.served, 0), first = coalesce(now.first, 0), smallest = coalesce(now.smallest, 0)
    FROM unnest(their_pools, their_turns) AS named (pool, turn) LEFT JOIN LATERAL turn_now(named.pool, named.turn) AS now ON true
    WHERE line.pool = named.pool AND line.turn = named.turn
        AND (line.since, line.served, line.first, line.smallest)
            IS DISTINCT FROM (coalesce(now.since, 'infinity'), coalesce(now.served, 0), coalesce(now.first, 0), coalesce(now.smallest, 0));
    -- Those that have no job in line. It doesn't look at the jobs again: that a turn has
    -- none, Postgres might find out by reading all that wait.
    DELETE FROM turn_waiting AS line USING unnest(their_pools, their_turns) AS named (pool, turn)
    WHERE line.pool = named.pool AND line.turn = named.turn AND line.first = 0;
END
$$;

CREATE FUNCTION note_changed_turns() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- A turn may have been given back in the pool a job comes from, so both are looked at.
    INSERT INTO turn_changed (by_transaction, pool, turn)
    SELECT pg_current_xact_id(), changed.pool, turn_of(coalesce(NEW.fairness_key, OLD.fairness_key), coalesce(NEW.id, OLD.id))
    FROM unnest(ARRAY[OLD.pool, NEW.pool]) AS changed (pool) WHERE changed.pool IS NOT NULL
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END
$$;

CREATE FUNCTION keep_changed_turns() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    changed record;
BEGIN
    -- The first of a transaction's rows does this for all of them.
    SELECT array_agg(pool) AS pools, array_agg(turn) AS turns INTO changed
    FROM turn_changed WHERE by_transaction = pg_current_xact_id();
    IF changed.pools IS NOT NULL THEN
        PERFORM keep_turns(changed.pools, changed.turns);
        DELETE FROM turn_changed WHERE by_transaction = pg_current_xact_id();
    END IF;
    RETURN NULL;
END
$$;
-- +goose StatementEnd

CREATE TRIGGER job_comes_into_line AFTER INSERT ON job_active
    FOR EACH ROW WHEN (NEW.state = 'waiting' AND NEW.next_try_at IS NULL) EXECUTE FUNCTION note_changed_turns();
CREATE TRIGGER job_leaves_the_line AFTER DELETE ON job_active
    FOR EACH ROW WHEN (OLD.state = 'waiting' AND OLD.next_try_at IS NULL) EXECUTE FUNCTION note_changed_turns();
CREATE TRIGGER job_changes_its_line AFTER UPDATE ON job_active
    FOR EACH ROW WHEN (
        (OLD.state = 'waiting' AND OLD.next_try_at IS NULL OR NEW.state = 'waiting' AND NEW.next_try_at IS NULL)
        AND (OLD.pool, OLD.state = 'waiting' AND OLD.next_try_at IS NULL)
            IS DISTINCT FROM (NEW.pool, NEW.state = 'waiting' AND NEW.next_try_at IS NULL)
    ) EXECUTE FUNCTION note_changed_turns();
CREATE CONSTRAINT TRIGGER keep_changed_turns AFTER INSERT ON turn_changed DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION keep_changed_turns();

-- +goose Down

LOCK TABLE job_active IN SHARE ROW EXCLUSIVE MODE;
DROP TRIGGER job_comes_into_line ON job_active;
DROP TRIGGER job_leaves_the_line ON job_active;
DROP TRIGGER job_changes_its_line ON job_active;
DROP TRIGGER keep_changed_turns ON turn_changed;
DROP FUNCTION note_changed_turns, keep_changed_turns, keep_turns, turn_now;
DELETE FROM turn_waiting;
