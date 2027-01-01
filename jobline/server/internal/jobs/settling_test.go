package jobs

import (
	"fmt"
	"math"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/api/client"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

type nobody struct{}

func (nobody) JobsWaiting(string) {}
func (nobody) EventsWaiting()     {}

// The database looks for the jobs that settle would do something about. The two say
// the same in different languages, and this holds them together.
func TestTheSearchFindsExactlyWhatSettleWouldChange(t *testing.T) {
	t.Parallel()
	settings, err := config.Parse([]byte(`
pools:
  slow: {dispatch: placed, unavailable_after: 2m}
  fast: {dispatch: placed, unavailable_after: 2m}
kinds:
  render:
    pools: [slow, fast]
    moves: [{from: slow, to: fast}]
    tries: 1
    limits: {run: 1m}
`))
	if err != nil {
		t.Fatal(err)
	}
	db := storetest.New(t)
	now := time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)
	if err := store.EnsurePartitions(t.Context(), db, now); err != nil {
		t.Fatal(err)
	}
	service := NewService(db, db, settings, clock.NewSimulated(now), nobody{})

	type waiting struct {
		pool   string
		size   float64
		wished []string
	}
	waits := make(map[string]waiting)
	for number, pool := range []string{"slow", "fast", "slow", "fast"} {
		size := []float64{0, 3600}[number/2]
		// Somebody always wants a job where it waits: TestWhateverHappens holds that.
		other := map[string]string{"slow": "fast", "fast": "slow"}[pool]
		for _, wanted := range [][]string{{pool}, {pool, other}, {other, pool}, {""}, {"", other}, {pool, ""}} {
			key := fmt.Sprintf("%s %g %q", pool, size, wanted)
			job := waiting{pool: pool, size: size}
			var id string
			for number, asked := range wanted {
				holder := fmt.Sprintf("h%d", number)
				made, _, err := service.Enqueue(t.Context(), client.NewJob{Kind: "render", Key: key, Holder: holder, Pool: &pool, Size: &size, Input: []byte("{}")})
				if err != nil {
					t.Fatal(err)
				}
				id = made.Id
				// An empty wish is that of a holder from before they were kept.
				_, err = db.Exec(t.Context(), "UPDATE job_holder SET pool = nullif($1, '') WHERE holder = $2 AND job_id = (SELECT id FROM job_active WHERE public_id = $3)", asked, holder, id)
				if err != nil {
					t.Fatal(err)
				}
				if asked == "" {
					asked = pool
				}
				job.wished = append(job.wished, asked)
			}
			waits[id] = job
		}
	}

	everything, nothing := math.Inf(1), math.Inf(-1)
	reaches := []reach{
		{able: everything, hoped: everything},
		{able: nothing, hoped: everything},
		{able: nothing, hoped: nothing},
		// Its workers take short jobs only; and the same, but one for long ones has just gone.
		{able: 1200, hoped: 1200},
		{able: 1200, hoped: everything},
	}
	rules := settings.Kinds["render"]
	changes := 0
	for _, slow := range reaches {
		for _, fast := range reaches {
			found, err := service.toSettle(t.Context(), store.New(db), map[string]reach{"slow": slow, "fast": fast}, 100)
			if err != nil {
				t.Fatal(err)
			}
			for id, job := range waits {
				decided := settle(job.pool, job.wished, rules, map[string]Ability{"slow": slow.ability(job.size), "fast": fast.ability(job.size)})
				change := len(decided.failing) > 0 || decided.pool != job.pool
				if change {
					changes++
				}
				if slices.Contains(found, id) != change {
					t.Errorf("%+v with slow %v and fast %v: found %t, but settle says %+v", job, slow, fast, !change, decided)
				}
			}
		}
	}
	if changes == 0 {
		t.Error("nothing was ever to be changed, so this showed nothing")
	}
}

// The look for these jobs comes every second. However many wait, it may only read
// what something is to be done about.
func TestTheSearchCostsTheSameHoweverManyWait(t *testing.T) {
	t.Parallel()
	settings, err := config.Parse([]byte(`
pools:
  slow: {dispatch: placed, unavailable_after: 2m}
  fast: {dispatch: placed, unavailable_after: 2m}
kinds:
  render:
    pools: [slow, fast]
    moves: [{from: slow, to: fast}]
    tries: 1
    limits: {run: 1m}
`))
	if err != nil {
		t.Fatal(err)
	}
	db := storetest.New(t)
	service := NewService(db, db, settings, clock.NewSimulated(time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)), nobody{})
	read := &pagesRead{t: t, db: db}

	// Thousands wait in the fast pool, for somebody there and for somebody who would
	// rather have them in the slow one. Of their sizes, 1 to 1000, three are too large.
	const many = 20_000
	filling, err := db.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer filling.Release()
	for _, statement := range []string{
		// Filling isn't what this is about, nor what the database does for each job then.
		"SET statement_timeout = 0", "SET session_replication_role = replica",
		fmt.Sprintf(`INSERT INTO job_active (public_id, kind, key, state, pool, size, input, created_at, queued_at)
			SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'fast', CASE WHEN n <= 3 THEN 5000 ELSE n %% 1000 END, '{}', now(), now()
			FROM generate_series(1, %d) AS n`, many),
		`INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
			SELECT id, 'fast', now(), 'fast', 'fast', kind, size FROM job_active`,
		"VACUUM ANALYZE job_active", "VACUUM ANALYZE job_holder",
	} {
		if _, err := filling.Exec(t.Context(), statement); err != nil {
			t.Fatal(err)
		}
	}
	// The look at the start goes over all jobs and their holders, but only once.
	var all int
	if err := filling.QueryRow(t.Context(), "SELECT (pg_relation_size('job_active') + pg_relation_size('job_holder')) / 8192").Scan(&all); err != nil {
		t.Fatal(err)
	}
	if pages := read.during(func(queries *store.Queries) error {
		_, err := queries.ActiveKindsAndPools(t.Context())
		return err
	}); pages > all+20 {
		t.Errorf("%d pages were read to check the configuration, for %d pages of jobs and holders", pages, all)
	}
	for _, statement := range []string{
		// Two people want each in the slow pool, and very many the first.
		`INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
			SELECT id, 'slow' || n, now(), 'slow', 'fast', kind, size FROM job_active, generate_series(1, 2) AS n`,
		`INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
			SELECT id, 'crowd' || n, now(), 'slow', 'fast', kind, size
			FROM (SELECT * FROM job_active ORDER BY coalesce(size, 0), id LIMIT 1) AS popular, generate_series(1, 5000) AS n`,
		// A few are with workers, among all the sessions of the last weeks.
		`INSERT INTO worker_session (worker, session, pools, slots, state, hello_at, last_seen_at)
			SELECT 'w' || n, 's' || n, '{fast}', 4, CASE WHEN n <= 3 THEN 'live' ELSE 'gone' END, now(), now() FROM generate_series(1, 500) AS n`,
		`INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at, session_id, given_at)
			SELECT 'given' || id, 'render', 'given' || id, 'given', 'fast', '{}', now(), now(), id, now() FROM worker_session WHERE state = 'live'`,
		"VACUUM ANALYZE job_active", "VACUUM ANALYZE job_holder", "VACUUM ANALYZE worker_session",
	} {
		if _, err := filling.Exec(t.Context(), statement); err != nil {
			t.Fatal(err)
		}
	}

	everything, nothing := math.Inf(1), math.Inf(-1)
	for name, test := range map[string]struct {
		slow, fast reach
		found      int
	}{
		"every pool works":           {reach{everything, everything}, reach{everything, everything}, 0},
		"no worker, for a moment":    {reach{nothing, everything}, reach{nothing, everything}, 0},
		"workers take short ones":    {reach{2000, 2000}, reach{2000, 2000}, 3},
		"the fast pool can't work":   {reach{everything, everything}, reach{nothing, nothing}, 100},
		"the slow pool can't work":   {reach{nothing, nothing}, reach{everything, everything}, 100},
		"no pool can work":           {reach{nothing, nothing}, reach{nothing, nothing}, 100},
		"the fast pool's have gone":  {reach{everything, everything}, reach{nothing, everything}, 100},
		"long ones wait for a while": {reach{2000, everything}, reach{2000, everything}, 0},
	} {
		var found []string
		pages := read.during(func(queries *store.Queries) (err error) {
			found, err = service.toSettle(t.Context(), queries, map[string]reach{"slow": test.slow, "fast": test.fast}, 100)
			return err
		})
		t.Logf("%s: %d found, %d pages read", name, len(found), pages)
		if len(found) != test.found {
			t.Errorf("%s: %d found, not %d", name, len(found), test.found)
		}
		// A few for each index, and a few for each job found. Reading all that wait takes
		// over 1,000.
		if most := 150 + 8*len(found); pages > most {
			t.Errorf("%s: %d pages were read for %d jobs, more than %d", name, pages, len(found), most)
		}
	}
	if pages := read.during(func(queries *store.Queries) error {
		_, err := queries.JobsWithoutLiveWorker(t.Context())
		return err
	}); pages > 60 { // the sessions and the few jobs they have; all that wait are over 500
		t.Errorf("%d pages were read to look for jobs without a worker", pages)
	}
	if pages := read.during(func(*store.Queries) error {
		_, err := db.Exec(t.Context(), "SELECT 1") // on a connection of its own, which isn't counted
		return err
	}); pages != 0 {
		t.Errorf("%d pages were counted that others read", pages)
	}
	if pages := read.during(func(queries *store.Queries) error {
		_, err := queries.CountJobs(t.Context()) // it does read all of them
		return err
	}); pages < 300 {
		t.Errorf("only %d pages were counted for a look at every job, so this shows nothing", pages)
	}
}

// hasty is a clock on which every look at it costs some time.
type hasty struct {
	*clock.Simulated
	costs time.Duration
}

func (h hasty) Now() time.Time { h.Advance(h.costs); return h.Simulated.Now() }

// However many have to be told that their pool can't work, one look of the timers
// stays short, and saves what it did after every few hundred. The rest is told with the
// next looks.
func TestOneLookSettlesOnlySoMany(t *testing.T) {
	settings, err := config.Parse([]byte(`
pools: {fast: {dispatch: placed, unavailable_after: 2m}}
kinds: {render: {pools: [fast], tries: 1, limits: {run: 1m}}}
`))
	if err != nil {
		t.Fatal(err)
	}
	for name, test := range map[string]struct {
		costs time.Duration
		told  int
	}{
		"while time stands still":   {0, 2*settleAtOnce + 5},
		"when a step takes so long": {settleFor, settleAtOnce},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			db := storetest.New(t)
			now := time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)
			if err := store.EnsurePartitions(t.Context(), db, now); err != nil {
				t.Fatal(err)
			}
			if _, err := db.Exec(t.Context(), `
				WITH job AS (
					INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at)
					SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'fast', '{}', $1, $1 FROM generate_series(1, $2::integer) AS n RETURNING id
				)
				INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h', $1, 'fast', 'fast', 'render', 0 FROM job`,
				now, 2*settleAtOnce+5); err != nil {
				t.Fatal(err)
			}
			service := NewService(db, db, settings, hasty{clock.NewSimulated(now), test.costs}, nobody{})
			if found, err := service.lookToSettle(t.Context(), always(now.Add(-time.Hour))); err != nil || len(found) != settleAtOnce {
				t.Errorf("one look finds %d, not %d: %v", len(found), settleAtOnce, err)
			}
			if err := service.settleWaiting(t.Context(), always(now.Add(-time.Hour))); err != nil {
				t.Fatal(err)
			}
			var told int
			if err := db.QueryRow(t.Context(), "SELECT count(*) FROM job_history").Scan(&told); err != nil {
				t.Fatal(err)
			}
			if told != test.told {
				t.Errorf("one look settled %d, not %d", told, test.told)
			}
		})
	}
}

// pagesRead counts the pages of tables and indexes that a query reads. Unlike a
// time, that doesn't depend on how busy the machine is.
type pagesRead struct {
	t  *testing.T
	db *pgxpool.Pool
	// where says after a call of `of` what was read of each table and index.
	where map[string]int
}

// of counts what a whole service reads, on the one connection it is given.
func (p *pagesRead) of(do func(*pgxpool.Pool) error) int {
	p.t.Helper()
	settings := p.db.Config()
	settings.MaxConns = 1
	pool, err := pgxpool.NewWithConfig(p.t.Context(), settings)
	if err != nil {
		p.t.Fatal(err)
	}
	defer pool.Close()
	// What was read of this database's own tables, once the last transaction is counted in.
	// Postgres's own vacuum counts too, so how often it ran is among it.
	count := func() map[string]int {
		p.t.Helper()
		if _, err := pool.Exec(p.t.Context(), "SELECT pg_stat_force_next_flush()"); err != nil {
			p.t.Fatal(err)
		}
		rows, err := pool.Query(p.t.Context(), `
			SELECT relname::text, pg_stat_get_blocks_fetched(oid)::integer FROM pg_class
			WHERE relkind IN ('r', 'i') AND relnamespace = 'public'::regnamespace
			UNION ALL SELECT 'autovacuum of ' || relname, (autovacuum_count + autoanalyze_count)::integer FROM pg_stat_user_tables`)
		if err != nil {
			p.t.Fatal(err)
		}
		found := make(map[string]int)
		var name string
		var number int
		if _, err := pgx.ForEachRow(rows, []any{&name, &number}, func() error { found[name] = number; return nil }); err != nil {
			p.t.Fatal(err)
		}
		return found
	}
	before := count()
	if err := do(pool); err != nil {
		p.t.Fatal(err)
	}
	pages := 0
	p.where = make(map[string]int)
	for name, after := range count() {
		if read := after - before[name]; read > 0 {
			p.where[name] = read
			if !strings.HasPrefix(name, "autovacuum") {
				pages += read
			}
		}
	}
	return pages
}

func (p *pagesRead) during(do func(*store.Queries) error) int {
	p.t.Helper()
	conn, err := p.db.Acquire(p.t.Context())
	if err != nil {
		p.t.Fatal(err)
	}
	defer conn.Release()
	// The statistics of one's own transaction, as Postgres keeps them.
	count := func() (pages int) {
		p.t.Helper()
		err := conn.QueryRow(p.t.Context(), `
			SELECT coalesce(sum(pg_stat_get_xact_blocks_fetched(oid)), 0) FROM pg_class
			WHERE relkind IN ('r', 'i') AND relnamespace = 'public'::regnamespace`).Scan(&pages)
		if err != nil {
			p.t.Fatal(err)
		}
		return pages
	}
	tx, err := conn.Begin(p.t.Context())
	if err != nil {
		p.t.Fatal(err)
	}
	defer tx.Rollback(p.t.Context()) //nolint:errcheck // it only read
	before := count()
	if err := do(store.New(tx)); err != nil {
		p.t.Fatal(err)
	}
	return count() - before
}
