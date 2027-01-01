package jobs

import (
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/clock"
	"jobline/server/internal/store"
)

// everythingSaid is all that the database holds about its jobs, in one order, but for
// the random IDs of the events.
func everythingSaid(t *testing.T, db *pgxpool.Pool) []string {
	t.Helper()
	rows, err := db.Query(t.Context(), `
		SELECT 'active ' || to_jsonb(row)::text FROM job_active AS row
		UNION ALL SELECT 'holder ' || to_jsonb(row)::text FROM job_holder AS row
		UNION ALL SELECT 'attempt ' || to_jsonb(row)::text FROM job_attempt AS row
		UNION ALL SELECT 'history ' || to_jsonb(row)::text FROM job_history AS row
		UNION ALL SELECT 'line ' || to_jsonb(row)::text FROM turn_waiting AS row
		UNION ALL SELECT 'event ' || job_id || ' ' || row_number() OVER (PARTITION BY job_id ORDER BY id) || ' ' || (to_jsonb(row) - 'id')::text FROM job_event AS row
		UNION ALL SELECT 'outbox ' || job_id || ' ' || row_number() OVER (PARTITION BY job_id ORDER BY id) || ' ' || (to_jsonb(row) - 'id' - 'event_id' #- '{body,id}')::text FROM outbox AS row`)
	if err != nil {
		t.Fatal(err)
	}
	said, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	slices.Sort(said)
	return said
}

// manyDifferent makes statements for waiting jobs of every kind that settling meets.
func manyDifferent(chance *rand.Rand, count int) []string {
	at := func(minutes int) string {
		return "'" + manyBegan.Add(-time.Duration(minutes)*time.Minute).Format(time.RFC3339) + "'"
	}
	var statements []string
	for n := 1; n <= count; n++ {
		here := []string{"slow", "fast"}[chance.IntN(2)]
		size := []string{"NULL", "60", "3600"}[chance.IntN(3)]
		turn, trace := "NULL", "NULL"
		if chance.IntN(3) > 0 {
			turn = fmt.Sprintf("'guest%d'", chance.IntN(5))
		}
		if chance.IntN(2) > 0 {
			trace = fmt.Sprintf("'00-%032x-%016x-01'", n, n)
		}
		tried := chance.IntN(3)
		statements = append(statements, fmt.Sprintf(`INSERT INTO job_active (id, public_id, kind, key, state, pool, fairness_key, size, input, traceparent, created_at, queued_at, attempt, sequence, tries)
			OVERRIDING SYSTEM VALUE VALUES (%d, 'j%[1]d', 'render', 'k%[1]d', 'waiting', '%[2]s', %[3]s, %[4]s, '{"n": %[1]d}', %[5]s, %[6]s, %[6]s, %[7]d, %[8]d, %[7]d)`,
			n, here, turn, size, trace, at(60+n), tried, chance.IntN(9)))
		for number := 1; number <= tried; number++ {
			statements = append(statements, fmt.Sprintf(`INSERT INTO job_attempt (job_id, number, worker, state, given_at, started_at, ended_at, failure_reason)
				VALUES (%d, %d, 'w', 'failed', %[3]s, %[3]s, %[4]s, 'broke')`, n, number, at(50), at(40)))
		}
		for holder := range 1 + chance.IntN(5) {
			// The first still needs it where it waits; that is so for every waiting job.
			pool, released := here, "NULL"
			if holder > 0 {
				pool = []string{"slow", "fast"}[chance.IntN(2)]
				if chance.IntN(4) == 0 {
					released = at(chance.IntN(3) - 1) // for some, by another server's clock, in a minute
				}
			}
			wish := "'" + pool + "'"
			if chance.IntN(6) == 0 {
				wish = "NULL" // from before wishes were kept
			}
			statements = append(statements, fmt.Sprintf(`INSERT INTO job_holder (job_id, holder, since, released_at, pool, waits_in, kind, size)
				VALUES (%d, 'h%d', %s, %s, %s, '%s', 'render', coalesce(%s::double precision, 0))`, n, holder, at(30-chance.IntN(3)), released, wish, here, size))
		}
		if chance.IntN(3) == 0 {
			// News of it that couldn't be delivered so far, and is put off.
			statements = append(statements, fmt.Sprintf("INSERT INTO outbox (event_id, job_id, body, created_at, next_try_at) VALUES ('before%d', %[1]d, '{}', %[2]s, %[3]s)", n, at(5), at(-5)))
		}
	}
	return statements
}

// Many jobs handled in one transaction end up exactly as each by itself: the same is
// decided about them, the same is kept, and their holders are told the same.
func TestTogetherEndsAsAlone(t *testing.T) {
	const count = 60
	long := manyBegan.Add(-time.Hour)
	seen := make(map[string]int)
	for seed := range uint64(4) {
		// Which workers there are decides what becomes of the jobs.
		workers := []struct {
			pools   []string
			largest *float64
		}{{nil, nil}, {[]string{"slow"}, nil}, {[]string{"fast"}, new(1200.0)}, {[]string{"slow"}, new(1200.0)}}[seed]
		var ends [2][]string
		for way := range ends {
			service, db := manyServiceIn(t, clock.NewSimulated(manyBegan))
			takingItsTime(t, db, manyDifferent(rand.New(rand.NewPCG(seed, 1)), count)...)
			if workers.pools != nil {
				session(t, db, "w", workers.pools, workers.largest, 1)
			}
			var ids []string
			for n := range count {
				ids = append(ids, fmt.Sprintf("j%d", n+1))
			}
			if way == 0 {
				for _, id := range ids {
					if err := persist(func() error { _, err := service.settleJob(t.Context(), id, always(long)); return err }); err != nil {
						t.Fatal(err)
					}
				}
			} else if err := persist(func() error { return service.settleWaiting(t.Context(), always(long)) }); err != nil {
				t.Fatal(err)
			}
			ends[way] = everythingSaid(t, db)
		}
		for _, line := range ends[0] {
			for _, what := range []string{`"pool_unavailable", "at"`, `"kind": "moved"`, `"state": "failed", "failure_reason"`} {
				if strings.Contains(line, what) {
					seen[what]++
				}
			}
			kind, _, _ := strings.Cut(line, " ")
			seen[kind]++
		}
		for _, line := range ends[0] {
			if !slices.Contains(ends[1], line) {
				t.Errorf("seed %d: only alone: %s", seed, line)
			}
		}
		for _, line := range ends[1] {
			if !slices.Contains(ends[0], line) {
				t.Errorf("seed %d: only together: %s", seed, line)
			}
		}
	}
	for _, what := range []string{"active", "history", "event", "outbox", "line"} {
		if seen[what] == 0 {
			t.Errorf("nothing of %s was compared: %v", what, seen)
		}
	}
	t.Logf("compared %v", seen)
}

// During an update a job can wait where nobody who is left asked for it. When nobody can work
// for it, it still fails because of a pool that somebody did ask for.
func TestAJobFailsWhereSomebodyWantedIt(t *testing.T) {
	long := manyBegan.Add(-time.Hour)
	for name, settle := range map[string]func(*Service) error{
		"alone":    func(s *Service) error { _, err := s.settleJob(t.Context(), "j", always(long)); return err },
		"together": func(s *Service) error { return s.settleWaiting(t.Context(), always(long)) },
	} {
		t.Run(name, func(t *testing.T) {
			service, db := manyService(t, clock.NewSimulated(manyBegan))
			takingItsTime(t, db,
				"INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at) VALUES ('j', 'render', 'k', 'waiting', 'slow', '{}', '2026-12-24 11:00Z', '2026-12-24 11:00Z')",
				"INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h', created_at, 'fast', 'slow', kind, 0 FROM job_active")
			if err := persist(func() error { return settle(service) }); err != nil {
				t.Fatal(err)
			}
			var pool, message, told string
			if err := db.QueryRow(t.Context(), "SELECT pool, failure_message, (SELECT body -> 'data' -> 'failure' ->> 'message' FROM outbox) FROM job_history").Scan(&pool, &message, &told); err != nil {
				t.Fatal(err)
			}
			if want := service.unavailable("fast").Message; pool != "fast" || message != want || told != want {
				t.Errorf("it failed in %s: %q, and told %q", pool, message, told)
			}
		})
	}
}

// Very many jobs are settled, and dropped when they expired, a great many in each
// transaction, and each of these takes no more statements than one about a single job. On a
// busy machine it may be several transactions, some of them undone: each job ends once all
// the same, and its holders are told once.
func TestManyJobsAreSettledAsOne(t *testing.T) {
	const holders = 2
	for name, test := range map[string]struct {
		expires string
		work    func(*Service) func() error
	}{
		"settled": {"NULL", func(s *Service) func() error {
			return func() error { return s.settleWaiting(t.Context(), always(manyBegan.Add(-time.Hour))) }
		}},
		"expired": {"'2026-12-24 11:30Z'", func(s *Service) func() error {
			return func() error { return s.dropExpired(t.Context(), always(manyBegan.Add(-time.Hour))) }
		}},
	} {
		t.Run(name, func(t *testing.T) {
			service, db := manyService(t, clock.NewSimulated(manyBegan))
			service, count := counting(t, service, db)
			var forOne statements
			for _, many := range []int{1, settleAtOnce} {
				takingItsTime(t, db, "TRUNCATE job_active, job_history, job_event, outbox, turn_waiting CASCADE", fmt.Sprintf(`
					INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, input, created_at, queued_at, expires_at)
					SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'fast', 'guest' || n %% 7, '{}', '2026-12-24 11:00Z', '2026-12-24 11:00Z', %s FROM generate_series(1, %d) AS n`, test.expires, many),
					fmt.Sprintf("INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h' || n, created_at, 'fast', 'fast', kind, 0 FROM job_active, generate_series(1, %d) AS n", holders))
				if name == "expired" {
					session(t, db, "w", []string{"fast"}, nil, 1) // so that nobody has to be settled
				}
				*count = statements{}
				if err := persist(test.work(service)); err != nil {
					t.Fatal(err)
				}
				var ended, waiting, line, noted, told, named int
				if err := db.QueryRow(t.Context(), `
					SELECT (SELECT count(*) FROM job_history), (SELECT count(*) FROM job_active), (SELECT count(*) FROM turn_waiting),
						(SELECT count(DISTINCT job_id) FROM job_event WHERE kind = 'state_changed'), (SELECT count(DISTINCT job_id) FROM outbox),
						(SELECT sum(json_array_length(body -> 'data' -> 'holders')) FROM outbox)
					WHERE (SELECT count(*) FROM job_event) = (SELECT count(DISTINCT job_id) FROM job_event) AND (SELECT count(*) FROM outbox) = (SELECT count(DISTINCT job_id) FROM outbox)`,
				).Scan(&ended, &waiting, &line, &noted, &told, &named); err != nil {
					t.Fatalf("something was noted or told twice: %v", err)
				}
				if ended != many || waiting != 0 || line != 0 || noted != many || told != many || named != many*holders {
					t.Errorf("of %d jobs %d ended and %d wait, with %d turns in line; %d were noted, %d told, to %d", many, ended, waiting, line, noted, told, named)
				}
				if many == 1 {
					forOne = *count
					continue
				}
				t.Logf("%d jobs in %d transactions, %d of them undone; with one job each has %d statements, now %d", many, count.begun, count.undone, forOne.longest, count.longest)
				if count.longest > forOne.longest {
					t.Errorf("a transaction takes %d statements for one job, and %d for many", forOne.longest, count.longest)
				}
				// One that takes too long is halved, and nothing else is a reason for more.
				if most := 1 + 2*count.undone; count.begun > most {
					t.Errorf("%d transactions for %d jobs, although only %d were undone", count.begun, many, count.undone)
				}
			}
		})
	}
}

// Somebody else works on one of the jobs, or on its key, at this moment. The others don't
// wait for that, and this one is settled as soon as it is free.
func TestAJobInUseDoesntHoldUpTheOthers(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	for n := range 5 {
		popular(t, db, fmt.Sprintf("j%d", n), 1, 1)
	}
	session(t, db, "w", []string{"slow"}, nil, 1)
	inUse, err := db.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer inUse.Rollback(t.Context()) //nolint:errcheck // done already when all goes well
	queries := store.New(inUse)
	if err := queries.LockKey(t.Context(), store.LockKeyParams{Kind: "render", Key: "j1"}); err != nil {
		t.Fatal(err)
	}
	if _, err := queries.LockActive(t.Context(), "j2"); err != nil {
		t.Fatal(err)
	}
	ids := []string{"j0", "j1", "j2", "j3", "j4"}
	var handled []string
	done, alone, err := service.forEachWaiting(t.Context(), ids, func(_ context.Context, _ *unit, job *store.JobActive) error {
		handled = append(handled, job.PublicID)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if want := []string{"j0", "j3", "j4"}; done != 3 || !slices.Equal(handled, want) || !slices.Equal(alone, []string{"j1", "j2"}) {
		t.Errorf("handled %v (%d), and left %v", handled, done, alone)
	}
	if err := inUse.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := service.settleWaiting(t.Context(), always(manyBegan.Add(-time.Hour))); err != nil {
		t.Fatal(err)
	}
	for _, id := range ids {
		if left := stillWaitFor(t, db, id); left != 0 {
			t.Errorf("%s was never settled", id)
		}
	}
}

// One job that can't be handled doesn't keep the others from it, however many there are.
func TestOneBadJobIsLeftOut(t *testing.T) {
	broken := errors.New("broken")
	var ids, done []string
	for n := range 100 {
		ids = append(ids, strconv.Itoa(n))
	}
	calls := 0
	handle := func(part []string) error {
		calls++
		if slices.Contains(part, "33") {
			return broken
		}
		done = append(done, part...)
		return nil
	}
	if err := halving(ids, &pace{most: settleAtOnce}, func() bool { return false }, handle); !errors.Is(err, broken) {
		t.Errorf("got %v", err)
	}
	if slices.Sort(done); len(done) != 99 || len(slices.Compact(done)) != 99 || slices.Contains(done, "33") || calls > 15 {
		t.Errorf("after %d calls %d are done", calls, len(done))
	}
	// Even without time, something gets done each time.
	done = nil
	if err := halving(ids, &pace{most: settleAtOnce}, func() bool { return true }, handle); !errors.Is(err, broken) || len(done) == 0 {
		t.Errorf("without time %d were done: %v", len(done), err)
	}
}

// What took too long for one transaction isn't tried again and again: from then on fewer
// go into each, until there is time to spare. A job that fails for another reason changes
// nothing about that.
func TestTheNextLookKnowsWhatTookTooLong(t *testing.T) {
	ids := make([]string, 200)
	for n := range ids {
		ids[n] = strconv.Itoa(n)
	}
	forEver := func() bool { return false }
	p := &pace{most: len(ids)}
	tooMany := func(fit int, tried *[]int) func([]string) error {
		return func(part []string) error {
			*tried = append(*tried, len(part))
			if len(part) > fit {
				return fmt.Errorf("a statement: %w", &pgconn.PgError{Code: "57014"})
			}
			return nil
		}
	}
	var first, second []int
	if err := halving(ids, p, forEver, tooMany(60, &first)); !store.OutOfTime(err) {
		t.Errorf("got %v", err)
	}
	if err := halving(ids, p, forEver, tooMany(60, &second)); err != nil {
		t.Errorf("the second look still meets %v", err)
	}
	if want := []int{200, 100, 50, 50, 50, 50}; !slices.Equal(first, want) {
		t.Errorf("first tried %v, not %v", first, want)
	}
	if want := []int{50, 50, 50, 50}; !slices.Equal(second, want) {
		t.Errorf("then tried %v, not %v", second, want)
	}
	for _, step := range []struct {
		jobs int
		took time.Duration
		next int
	}{
		{50, store.StepTimeout / 2, 50}, // it fits, and twice as many might not
		{20, time.Millisecond, 50},      // fewer than so many show nothing
		{50, time.Millisecond, 100},
		{100, time.Millisecond, 200},
		{200, time.Millisecond, 200}, // and never more
	} {
		if p.took(step.jobs, step.took); p.atOnce() != step.next {
			t.Errorf("after %d in %s come %d, not %d", step.jobs, step.took, p.atOnce(), step.next)
		}
	}
	bad := func(part []string) error {
		if slices.Contains(part, "33") {
			return errors.New("broken")
		}
		return nil
	}
	if err := halving(ids, p, forEver, bad); err == nil || p.atOnce() != len(ids) {
		t.Errorf("after a job that can't be handled come %d: %v", p.atOnce(), err)
	}
	for range 10 {
		p.tookTooLong(p.atOnce())
	}
	if p.atOnce() != 1 {
		t.Errorf("at least one job is tried, not %d", p.atOnce())
	}
}

// While some jobs are settled, very many others may wait in the same pool, each a turn of
// its own. What is read for each settled job, with all that the database does by itself
// for it, stays the same.
func TestSettlingDoesntSeeThoseWhoGoOnWaiting(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	const settled, others = settleAtOnce, 20_000
	fill(t, db, fmt.Sprintf(`
		INSERT INTO job_active (public_id, kind, key, state, pool, size, input, created_at, queued_at)
		SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'fast', CASE WHEN n %% %d = 0 THEN 5000 ELSE 60 END, '{}', '2026-12-24 11:00Z', timestamptz '2026-12-24 11:00Z' + n * interval '1 microsecond'
		FROM generate_series(1, %d) AS n`, (settled+others)/settled, settled+others),
		"INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h', created_at, 'fast', 'fast', kind, size FROM job_active")
	session(t, db, "w", []string{"fast"}, new(1200.0), 1)
	read := &pagesRead{t: t, db: db}
	pages := read.of(func(conn *pgxpool.Pool) error {
		return NewService(conn, conn, service.config, service.clock, nobody{}).settleWaiting(t.Context(), always(manyBegan.Add(-time.Hour)))
	})
	var ended, waiting, line int
	if err := db.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM job_history), (SELECT count(*) FROM job_active), (SELECT count(*) FROM turn_waiting)").Scan(&ended, &waiting, &line); err != nil {
		t.Fatal(err)
	}
	if ended != settled || waiting != others || line != others {
		t.Errorf("%d jobs ended, %d wait, and %d turns are in line", ended, waiting, line)
	}
	t.Logf("%d pages for each job", pages/settled)
	// All that wait are over 700 pages.
	if pages/settled > 200 {
		t.Errorf("%d pages were read for each of %d jobs", pages/settled, settled)
	}
}

// Jobs that quite a few hold are handled together only so far that the transaction stays
// short. The others keep their turn, and one that a crowd holds is left for itself.
func TestATransactionTakesOnlySoManyHolders(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	const fit = holdersTogether / aFew
	var ids []string
	for n := range fit + 2 {
		id := fmt.Sprintf("j%d", n)
		popular(t, db, id, 1, aFew-1) // and the one who wants it where it is
		ids = append(ids, id)
	}
	popular(t, db, "crowd", 1, aFew)
	ids = append([]string{"crowd"}, ids...)
	nothing := func(context.Context, *unit, *store.JobActive) error { return nil }
	done, alone, err := service.forEachWaiting(t.Context(), ids, nothing)
	if err != nil {
		t.Fatal(err)
	}
	if done != fit || !slices.Equal(alone, []string{"crowd"}) {
		t.Errorf("%d were handled, not %d, and %v are left for themselves", done, fit, alone)
	}
}
