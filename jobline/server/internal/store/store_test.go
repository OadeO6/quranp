package store_test

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

func TestMigrationsRunOnceAndAreNoticedWhenMissing(t *testing.T) {
	pool := storetest.New(t)
	if err := store.CheckMigrated(t.Context(), pool); err != nil {
		t.Errorf("a migrated database was refused: %v", err)
	}
	if err := store.Migrate(t.Context(), pool); err != nil {
		t.Errorf("migrating again: %v", err)
	}
	if _, err := pool.Exec(t.Context(), "DELETE FROM goose_db_version WHERE version_id > 0"); err != nil {
		t.Fatal(err)
	}
	if err := store.CheckMigrated(t.Context(), pool); !errors.Is(err, store.ErrNotMigrated) {
		t.Errorf("got %v", err)
	}
}

// The version before is at work while the layout changes. Neither waits for the other in
// a circle, a migration that didn't get its locks begins again, and the jobs that waited
// all along are in line afterwards.
func TestAMigrationGetsAlongWithTheVersionBefore(t *testing.T) {
	pool := storetest.New(t)
	do := func(statement string) {
		t.Helper()
		if _, err := pool.Exec(t.Context(), statement); err != nil {
			t.Fatalf("%s: %v", statement, err)
		}
	}
	atLayoutOne(t, pool)
	const job = `INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at, next_try_at) VALUES `
	do(job + `
		('a1', 'k', 'a1', 'waiting', 'p', 'ada', 30, '{}', '2026-12-24 10:02Z', '2026-12-24 10:02Z', NULL),
		('a2', 'k', 'a2', 'waiting', 'p', 'ada', 20, '{}', '2026-12-24 10:01Z', '2026-12-24 10:01Z', NULL),
		('b1', 'k', 'b1', 'waiting', 'p', 'bob', NULL, '{}', '2026-12-24 10:03Z', '2026-12-24 10:03Z', NULL),
		('c1', 'k', 'c1', 'waiting', 'p', 'cy', 10, '{}', '2026-12-24 10:04Z', '2026-12-24 10:04Z', '2026-12-24 11:00Z'),
		('d1', 'k', 'd1', 'waiting', 'p', NULL, 40, '{}', '2026-12-24 10:05Z', '2026-12-24 10:05Z', NULL)`)
	do("INSERT INTO turn (pool, fairness_key, served_at) VALUES ('p', 'key:bob', '2026-12-24 10:30Z')")

	// An enqueue of the version before has saved its job, and not yet its holder.
	enqueue, err := pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer enqueue.Rollback(context.WithoutCancel(t.Context())) //nolint:errcheck // done already when all goes well
	if _, err := enqueue.Exec(t.Context(), job+"('late', 'k', 'late', 'waiting', 'p', NULL, NULL, '{}', '2026-12-24 10:06Z', '2026-12-24 10:06Z', NULL)"); err != nil {
		t.Fatal(err)
	}
	migrated := make(chan error, 1)
	go func() { migrated <- store.Migrate(t.Context(), pool) }()
	waits := func(wanted bool) {
		t.Helper()
		for waiting := !wanted; waiting != wanted; time.Sleep(time.Millisecond) {
			select {
			case err := <-migrated:
				t.Fatalf("it didn't go on trying: %v", err)
			default:
			}
			if err := pool.QueryRow(t.Context(), `SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND relation = 'job_active'::regclass)`).Scan(&waiting); err != nil {
				t.Fatal(err)
			}
		}
	}
	waits(true)
	// Everybody else waits behind it now, and with the limit of the version before: 3 seconds.
	if _, err := pool.Exec(t.Context(), "UPDATE job_active SET tries = tries WHERE public_id = 'c1'"); err != nil {
		t.Fatalf("the version before was held up for too long: %v", err)
	}
	if _, err := enqueue.Exec(t.Context(), "INSERT INTO job_holder (job_id, holder, since) SELECT id, 'h', created_at FROM job_active WHERE public_id = 'late'"); err != nil {
		t.Fatalf("the version before was refused: %v", err)
	}
	waits(false) // it gave up, so that whoever waits behind it can go on
	waits(true)  // and tries again
	if err := enqueue.Commit(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := <-migrated; err != nil {
		t.Fatal(err)
	}

	// The version before goes on with the new layout for a while.
	do(job + "('e1', 'k', 'e1', 'waiting', 'p', 'eve', NULL, '{}', '2026-12-24 10:07Z', '2026-12-24 10:07Z', NULL)")
	do("DELETE FROM job_active WHERE public_id = 'd1'")
	rows, err := pool.Query(t.Context(), `
		SELECT concat_ws(' ', split_part(line.turn, ':', 1), job.public_id, to_char(since, 'HH24:MI'), served > 0, smallest)
		FROM turn_waiting AS line JOIN job_active AS job ON job.id = line.first ORDER BY since`)
	if err != nil {
		t.Fatal(err)
	}
	line, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	if want := []string{"key a2 10:01 f 20", "job late 10:06 f 0", "key e1 10:07 f 0", "key b1 10:30 t 0"}; !slices.Equal(line, want) {
		t.Errorf("in line are %q, not %q", line, want)
	}
}

// Two transactions change the jobs of one turn at the same time. The second looks at the turn
// only when the first is saved, or else it would write down what was so before: also when the
// first changed nothing that the list says of the turn.
func TestTwoWhoChangeOneTurnSeeEachOther(t *testing.T) {
	const insert = `INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at)
		SELECT name, 'k', name, 'waiting', 'p', 'ada', size, '{}', queued::timestamptz, queued::timestamptz FROM (VALUES %s) AS job (name, size, queued)`
	for name, test := range map[string]struct {
		before, one, other string
		turns              int
	}{
		"both bring a job": {
			fmt.Sprintf(insert, "('there before', 30, '2026-12-24 10:05Z')"),
			fmt.Sprintf(insert, "('the oldest', 20, '2026-12-24 10:01Z')"),
			fmt.Sprintf(insert, "('the smallest', 10, '2026-12-24 10:03Z')"), 1,
		},
		"both take one away": {
			fmt.Sprintf(insert, "('first', 20, '2026-12-24 10:01Z'), ('second', 20, '2026-12-24 10:03Z')"),
			"DELETE FROM job_active WHERE public_id = 'second'",
			"DELETE FROM job_active WHERE public_id = 'first'", 0,
		},
	} {
		t.Run(name, func(t *testing.T) {
			pool := storetest.New(t)
			if _, err := pool.Exec(t.Context(), test.before); err != nil {
				t.Fatal(err)
			}
			one, err := pool.Begin(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			defer one.Rollback(context.WithoutCancel(t.Context())) //nolint:errcheck // done already when all goes well
			for _, statement := range []string{"SET LOCAL idle_in_transaction_session_timeout = 0", test.one, "SET CONSTRAINTS ALL IMMEDIATE"} {
				if _, err := one.Exec(t.Context(), statement); err != nil {
					t.Fatal(err)
				}
			}
			saved := make(chan error, 1)
			go func() {
				saved <- pgx.BeginFunc(t.Context(), pool, func(other pgx.Tx) error {
					_, err := other.Exec(t.Context(), "SET LOCAL lock_timeout = 0; SET LOCAL statement_timeout = 0; "+test.other)
					return err
				})
			}()
			for waits := false; !waits && len(saved) == 0; time.Sleep(time.Millisecond) {
				if err := pool.QueryRow(t.Context(), "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock')").Scan(&waits); err != nil {
					t.Fatal(err)
				}
			}
			if err := one.Commit(t.Context()); err != nil {
				t.Fatal(err)
			}
			if err := <-saved; err != nil {
				t.Fatal(err)
			}
			if turns, wrong := lineIsRight(t, pool); turns != test.turns || len(wrong) > 0 {
				t.Errorf("of %d turns, where there are %d, these are wrong: %v", turns, test.turns, wrong)
			}
		})
	}
}

// lineIsRight compares the database's list of the turns in line with what one gets from
// reading every job, and returns what is only in one of them.
func lineIsRight(t *testing.T, pool *pgxpool.Pool) (turns int, wrong []string) {
	t.Helper()
	err := pool.QueryRow(t.Context(), `
		WITH listed AS (SELECT pool, turn, since, served, first, smallest FROM turn_waiting),
		waiting AS (
			SELECT
				job.pool, coalesce('key:' || job.fairness_key, 'job:' || job.id) AS turn,
				coalesce(max(last.served_at), min(job.queued_at)) AS since, coalesce(max(last.served), 0) AS served,
				(array_agg(job.id ORDER BY job.queued_at, job.id))[1] AS first, min(coalesce(job.size, 0)) AS smallest
			FROM job_active AS job
			LEFT JOIN turn AS last ON last.pool = job.pool AND last.fairness_key = coalesce('key:' || job.fairness_key, 'job:' || job.id)
			WHERE job.state = 'waiting' AND job.next_try_at IS NULL
			GROUP BY 1, 2
		)
		SELECT (SELECT count(*) FROM waiting), coalesce(array_agg(wrong::text), '{}') FROM (
			(TABLE listed EXCEPT TABLE waiting) UNION ALL (TABLE waiting EXCEPT TABLE listed)
		) AS wrong`).Scan(&turns, &wrong)
	if err != nil {
		t.Fatal(err)
	}
	return turns, wrong
}

// atLayoutOne empties a database and gives it the layout of the version before.
func atLayoutOne(t *testing.T, pool *pgxpool.Pool) {
	t.Helper()
	for _, statement := range []string{"DROP SCHEMA public CASCADE", "CREATE SCHEMA public"} {
		if _, err := pool.Exec(t.Context(), statement); err != nil {
			t.Fatalf("%s: %v", statement, err)
		}
	}
	if err := store.MigrateTo(t.Context(), pool, 1); err != nil {
		t.Fatal(err)
	}
}

// Jobs come, change and go all the while, by programs that know nothing of the line.
// Whether a turn is brought in by the migration or by such a change, and in whichever
// order: in the end each is in line once, and says what is so.
func TestNoTurnIsLostWhileTheLayoutChanges(t *testing.T) {
	pool := storetest.New(t)
	atLayoutOne(t, pool)
	if _, err := pool.Exec(t.Context(), `
		INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at)
		SELECT 'j' || n, 'k', 'j' || n, 'waiting', 'p' || n % 2, 'guest' || n % 200, n % 90, '{}', '2026-12-24 10:00Z', timestamptz '2026-12-24 10:00Z' + n * interval '1 second'
		FROM generate_series(1, 2000) AS n`); err != nil {
		t.Fatal(err)
	}
	// Each of these is a transaction of its own, about a few jobs of a few turns.
	changes := []string{
		`INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at)
			SELECT $1 || '-' || n, 'k', $1 || '-' || n, 'waiting', 'p' || n % 2, 'guest' || (n * $2) % 260, n, '{}', '2026-12-24 09:00Z', timestamptz '2026-12-24 11:00Z' - $2 * interval '1 second' FROM generate_series(1, 3) AS n`,
		"DELETE FROM job_active WHERE $1 <> '' AND id IN (SELECT id FROM job_active WHERE id % 97 = $2 % 97 ORDER BY id LIMIT 3 FOR UPDATE SKIP LOCKED)",
		"UPDATE job_active SET pool = CASE pool WHEN 'p0' THEN 'p1' ELSE 'p0' END WHERE $1 <> '' AND id IN (SELECT id FROM job_active WHERE id % 89 = $2 % 89 ORDER BY id LIMIT 3 FOR UPDATE SKIP LOCKED)",
		"UPDATE job_active SET next_try_at = CASE WHEN next_try_at IS NULL THEN timestamptz '2026-12-24 12:00Z' END WHERE $1 <> '' AND id IN (SELECT id FROM job_active WHERE id % 83 = $2 % 83 ORDER BY id LIMIT 3 FOR UPDATE SKIP LOCKED)",
	}
	stop, done := make(chan struct{}), make(chan error)
	var before, meanwhile atomic.Int64
	const writers = 4
	for writer := range writers {
		go func() {
			for n := 0; ; n++ {
				select {
				case <-stop:
					done <- nil
					return
				default:
				}
				_, err := pool.Exec(t.Context(), changes[(n+writer)%len(changes)], fmt.Sprintf("w%d-%d", writer, n), 7*n+writer)
				if err != nil && !store.Unavailable(err) {
					done <- err
					return
				}
				before.Add(1)
			}
		}()
	}
	for before.Load() < 20 { // they are at work
		time.Sleep(time.Millisecond)
	}
	begun := before.Load()
	if err := store.Migrate(t.Context(), pool); err != nil {
		t.Error(err)
	}
	meanwhile.Store(before.Load() - begun)
	for after := before.Load(); before.Load() < after+20; {
		time.Sleep(time.Millisecond)
	}
	close(stop)
	for range writers {
		if err := <-done; err != nil {
			t.Errorf("a change was refused: %v", err)
		}
	}
	turns, wrong := lineIsRight(t, pool)
	if len(wrong) > 0 {
		t.Errorf("of %d turns these are wrong: %v", turns, wrong)
	}
	if turns < 200 || meanwhile.Load() == 0 {
		t.Errorf("this shows little: %d turns, and %d changes meanwhile", turns, meanwhile.Load())
	}
	var left int
	if err := pool.QueryRow(t.Context(), "SELECT count(*) FROM turn_changed").Scan(&left); err != nil || left != 0 {
		t.Errorf("%d notes of changed turns stay behind: %v", left, err)
	}
	t.Logf("%d changes while the layout changed, %d turns", meanwhile.Load(), turns)
}

// A migration that takes long can be cut off anywhere, and then begins again.
func TestAMigrationThatWasCutOffBeginsAgain(t *testing.T) {
	pool := storetest.New(t)
	atLayoutOne(t, pool)
	do := func(statement string) {
		t.Helper()
		if _, err := pool.Exec(t.Context(), statement); err != nil {
			t.Fatalf("%s: %v", statement, err)
		}
	}
	do(`INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at)
		SELECT 'j' || n, 'k', 'j' || n, 'waiting', 'p', '{}', '2026-12-24 10:00Z', '2026-12-24 10:00Z' FROM generate_series(1, 500) AS n`)
	if err := store.MigrateTo(t.Context(), pool, 2); err != nil {
		t.Fatal(err)
	}
	// Cut off while it made the second index, which is there and of no use.
	do("CREATE INDEX job_holder_elsewhere ON job_holder (job_id)")
	do("CREATE INDEX job_holder_wish ON job_holder (job_id)")
	do("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'job_holder_wish'::regclass")
	if err := store.MigrateTo(t.Context(), pool, 4); err != nil {
		t.Fatal(err)
	}
	// Cut off when some of the turns were in line, of which one has changed since.
	do("SELECT keep_turns(array_agg('p'::text), array_agg(turn_of(NULL, id))) FROM job_active WHERE id <= 120")
	do("DELETE FROM job_active WHERE id = 7")
	if err := store.Migrate(t.Context(), pool); err != nil {
		t.Fatal(err)
	}
	if turns, wrong := lineIsRight(t, pool); turns != 499 || len(wrong) > 0 {
		t.Errorf("%d turns, of which these are wrong: %v", turns, wrong)
	}
	var useless []string
	if err := pool.QueryRow(t.Context(), "SELECT coalesce(array_agg(indexrelid::regclass::text), '{}') FROM pg_index WHERE NOT indisvalid").Scan(&useless); err != nil {
		t.Fatal(err)
	}
	var definition string
	if err := pool.QueryRow(t.Context(), "SELECT pg_get_indexdef('job_holder_wish'::regclass)").Scan(&definition); err != nil {
		t.Fatal(err)
	}
	if len(useless) > 0 || !strings.Contains(definition, "(job_id, pool, since, holder)") {
		t.Errorf("of no use are %v, and there is %s", useless, definition)
	}
}

func TestPartitionsCoverTheMonthsAheadAcrossANewYear(t *testing.T) {
	pool := storetest.New(t)
	insert := func(at time.Time) error {
		_, err := pool.Exec(t.Context(), "INSERT INTO job_event (job_id, attempt, kind, at, data) VALUES (1, 0, 'x', $1, '{}')", at)
		return err
	}
	december := time.Date(2026, 12, 31, 23, 59, 59, 999_999_000, time.UTC)
	for range 2 { // the second time finds everything there
		if err := store.EnsurePartitions(t.Context(), pool, december); err != nil {
			t.Fatal(err)
		}
	}
	for _, at := range []time.Time{
		time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC), december, december.Add(time.Microsecond),
		time.Date(2027, 2, 28, 23, 0, 0, 0, time.UTC),
	} {
		if err := insert(at); err != nil {
			t.Errorf("%s: %v", at, err)
		}
	}
	if err := insert(time.Date(2027, 3, 1, 0, 0, 0, 0, time.UTC)); err == nil {
		t.Error("the third month ahead shouldn't exist yet, or this test proves nothing")
	}
}

func TestTimesComeBackAsTheyWereWritten(t *testing.T) {
	pool := storetest.New(t)
	written := time.Date(2026, 12, 24, 10, 0, 0, 123_456_000, time.UTC)
	queries := store.New(pool)
	if err := queries.SaveCredential(t.Context(), store.SaveCredentialParams{Name: "a", Role: "client", KeyHash: []byte{1}, CreatedAt: written}); err != nil {
		t.Fatal(err)
	}
	found, err := queries.FindCredential(t.Context(), []byte{1})
	if err != nil {
		t.Fatal(err)
	}
	if found.CreatedAt != written {
		t.Errorf("got %#v, want %#v", found.CreatedAt, written)
	}
}
