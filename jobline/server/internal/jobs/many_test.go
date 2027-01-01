package jobs

import (
	"context"
	"fmt"
	"math"
	"math/rand/v2"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/placer"
	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

const manySettings = `
pools:
  slow: {dispatch: placed, unavailable_after: 2m}
  fast: {dispatch: placed, unavailable_after: 2m}
  letters: {dispatch: direct}
kinds:
  render:
    pools: [slow, fast]
    moves: [{from: slow, to: fast}]
    tries: 2
    limits: {run: 1m}
  letter: {pools: [letters], tries: 2, limits: {run: 1m}}
`

var manyBegan = time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)

// manyService is a service whose database a test fills by itself.
func manyService(t *testing.T, c clock.Clock) (*Service, *pgxpool.Pool) {
	t.Helper()
	t.Parallel()
	return manyServiceIn(t, c)
}

// manyServiceIn is one of several such services in one test.
func manyServiceIn(t *testing.T, c clock.Clock) (*Service, *pgxpool.Pool) {
	t.Helper()
	settings, err := config.Parse([]byte(manySettings))
	if err != nil {
		t.Fatal(err)
	}
	db := storetest.New(t)
	for {
		err := store.EnsurePartitions(t.Context(), db, manyBegan)
		if err == nil {
			break
		} else if !store.Unavailable(err) {
			t.Fatal(err)
		}
	}
	return NewService(db, db, settings, c, nobody{}), db
}

// session is a worker that asks, with free slots.
func session(t *testing.T, db *pgxpool.Pool, name string, pools []string, largest *float64, free int) Slots {
	t.Helper()
	made, err := store.New(db).SaveSession(t.Context(), store.SaveSessionParams{
		Worker: name, Session: "session-of-" + name, Pools: pools, Slots: free, MaxSize: largest, HelloAt: manyBegan,
	})
	if err != nil {
		t.Fatal(err)
	}
	return Slots{Session: made, Free: free}
}

// lineOfAll makes the list of the turns for all jobs at once. That it says the same as
// what the database keeps for each job is held by checkLine and by the migration's test.
const lineOfAll = `
	INSERT INTO turn_waiting (pool, turn, since, served, first, smallest)
	SELECT
		job.pool, turn_of(job.fairness_key, job.id), coalesce(max(last.served_at), min(job.queued_at)),
		coalesce(max(last.served), 0), (array_agg(job.id ORDER BY job.queued_at, job.id))[1], min(coalesce(job.size, 0))
	FROM job_active AS job
	LEFT JOIN turn AS last ON last.pool = job.pool AND last.fairness_key = turn_of(job.fairness_key, job.id)
	WHERE job.state = 'waiting' AND job.next_try_at IS NULL
	GROUP BY 1, 2`

// fill brings very many jobs in at once, without what the database does for each. From then
// on Postgres doesn't clean these tables by itself: what it reads for that would be counted
// too.
func fill(t *testing.T, db *pgxpool.Pool, statements ...string) {
	t.Helper()
	for _, table := range []string{"job_active", "job_holder", "turn_waiting", "turn"} {
		takingItsTime(t, db, "ALTER TABLE "+table+" SET (autovacuum_enabled = false)")
	}
	takingItsTime(t, db, slices.Concat([]string{"SET session_replication_role = replica"}, statements, []string{
		"DELETE FROM turn_waiting", lineOfAll, "RESET session_replication_role",
	})...)
	vacuum(t, db)
}

// vacuum does what Postgres does by itself after a while.
func vacuum(t *testing.T, db *pgxpool.Pool) {
	t.Helper()
	for dead := -1; dead != 0; {
		if dead > 0 {
			t.Logf("the vacuum had to leave %d dead rows; again", dead)
			time.Sleep(100 * time.Millisecond)
		}
		// Without INDEX_CLEANUP it leaves dead rows that are few in the indexes, and they would
		// count as dead for ever.
		takingItsTime(t, db, "VACUUM (ANALYZE, INDEX_CLEANUP ON) job_active, job_holder, turn_waiting, turn")
		// It leaves them while anybody in this database may still see them, such as Postgres's
		// own vacuum at work on another table.
		err := db.QueryRow(t.Context(), "SELECT sum(n_dead_tup)::bigint FROM pg_stat_user_tables WHERE relname IN ('job_active', 'job_holder', 'turn_waiting', 'turn')").Scan(&dead)
		if err != nil {
			t.Fatal(err)
		}
	}
}

// takingItsTime sends statements that may take longer than those of the server.
func takingItsTime(t *testing.T, db *pgxpool.Pool, statements ...string) {
	t.Helper()
	conn, err := db.Acquire(t.Context())
	for ; store.Unavailable(err); conn, err = db.Acquire(t.Context()) {
		t.Logf("no connection yet: %v", err)
	}
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	for _, statement := range slices.Concat([]string{"SET statement_timeout = 0"}, statements, []string{"RESET statement_timeout"}) {
		if _, err := conn.Exec(t.Context(), statement); err != nil {
			t.Fatalf("%s: %v", statement, err)
		}
	}
}

// However many jobs wait, and whatever kind of them stands before those that a worker
// can have: a hand-out reads only so much, also the first.
func TestAHandOutCostsTheSameHoweverManyWait(t *testing.T) {
	const many = 20_000
	insert := func(pool, turn, size, more string) string {
		columns, values := "", ""
		if more != "" {
			name, value, _ := strings.Cut(more, "=")
			columns, values = ", "+name, ", "+value
		}
		return fmt.Sprintf(`INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at%s)
			SELECT 'j' || n, 'render', 'k' || n, 'waiting', '%s', %s, %s, '{}', '2026-12-24 11:00Z',
				timestamptz '2026-12-24 11:00Z' + n * interval '1 microsecond'%s
			FROM generate_series(1, %d) AS n`, columns, pool, turn, size, values, many)
	}
	small := 1200.0
	for name, test := range map[string]struct {
		pool    string
		largest *float64
		waiting []string
		// first is the key it is given.
		first string
	}{
		"each job is a turn":              {"slow", nil, []string{insert("slow", "NULL", "n", "")}, "k1"},
		"many share a turn":               {"slow", nil, []string{insert("slow", "'guest' || n % 5000", "n", "")}, "k1"},
		"all are of one":                  {"slow", nil, []string{insert("slow", "'guest'", "n", "")}, "k1"},
		"all but the last too large":      {"slow", &small, []string{insert("slow", "NULL", "CASE WHEN n = 20000 THEN 1 ELSE 1201 END", "")}, "k20000"},
		"too large, of every size":        {"slow", &small, []string{insert("slow", "NULL", "CASE WHEN n = 20000 THEN 1199.9 ELSE 1200 + n / 7.0 END", "")}, "k20000"},
		"small ones, of every size":       {"slow", &small, []string{insert("slow", "NULL", "n * 1200 / 20001.0", "")}, "k1"},
		"all just below the limit":        {"slow", &small, []string{insert("slow", "NULL", "1200 - n / 48000.0", "")}, "k1"},
		"all of one, the last not large":  {"slow", &small, []string{insert("slow", "'guest'", "CASE WHEN n = 20000 THEN 1 ELSE 1201 END", "")}, "k20000"},
		"all but the last have expired":   {"slow", nil, []string{insert("slow", "NULL", "1", "expires_at=CASE WHEN n < 20000 THEN timestamptz '2026-12-24 11:30Z' END")}, "k20000"},
		"all but the last wait for a try": {"slow", nil, []string{insert("slow", "'guest' || n", "1", "next_try_at=CASE WHEN n < 20000 THEN timestamptz '2026-12-24 13:00Z' END")}, "k20000"},
		"direct":                          {"letters", nil, []string{insert("letters", "NULL", "n", "")}, "k1"},
		"direct, the most have expired":   {"letters", nil, []string{insert("letters", "NULL", "1", "expires_at=CASE WHEN n < 20000 THEN timestamptz '2026-12-24 11:30Z' END")}, "k20000"},
		"direct, the most wait for a try": {"letters", nil, []string{insert("letters", "NULL", "1", "next_try_at=CASE WHEN n < 20000 THEN timestamptz '2026-12-24 13:00Z' END")}, "k20000"},
	} {
		t.Run(name, func(t *testing.T) {
			service, db := manyService(t, clock.NewSimulated(manyBegan))
			fill(t, db, test.waiting...)
			asking := []Slots{session(t, db, "w", []string{test.pool}, test.largest, 1)}

			// Taking what has expired out of the line takes many small steps. On this clock no
			// time passes, so the first look goes on until it is through.
			if err := service.keepLine(t.Context(), test.pool, manyBegan); err != nil {
				t.Fatal(err)
			}
			vacuum(t, db)

			// The same service on one connection, whose reading is counted.
			read := &pagesRead{t: t, db: db}
			var given Handout
			pages := read.of(func(conn *pgxpool.Pool) (err error) {
				counted := NewService(conn, conn, service.config, service.clock, nobody{})
				given, err = counted.HandOut(t.Context(), test.pool, asking)
				return err
			})
			got := given[asking[0].Session.ID]
			if len(got) != 1 {
				t.Fatalf("given %v", given)
			}
			job, err := store.New(db).FindActive(t.Context(), got[0].Job)
			if err != nil {
				t.Fatal(err)
			}
			t.Logf("%d pages were read", pages)
			if job.Key != test.first {
				t.Errorf("given %s, not %s", job.Key, test.first)
			}
			// Everything a hand-out reads and changes for one job. All that wait are over 700.
			if pages > 400 {
				t.Errorf("%d pages were read to hand out one job: %v", pages, read.where)
			}
		})
	}
}

// What the placer is shown is enough: it chooses as if it saw every job that waits.
func TestTheChoiceIsThatOfSeeingAllThatWait(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	queries := store.New(db)
	chance := rand.New(rand.NewPCG(1, 2))
	different := make(map[string]bool)
	for round := range 40 {
		var rows []string
		count := 1 + chance.IntN(60)
		for n := range count {
			turn, size := "NULL", "NULL"
			if chance.IntN(4) > 0 {
				turn = fmt.Sprintf("'guest%d'", chance.IntN(12))
			}
			if chance.IntN(4) > 0 {
				size = strconv.Itoa([]int{0, 60, 1200, 1201, 3600}[chance.IntN(5)])
			}
			rows = append(rows, fmt.Sprintf("('j%d-%d', 'render', 'k%[1]d-%[2]d', 'waiting', 'slow', %s, %s, '{}', $1, $1::timestamptz - %d * interval '1 minute' - %[2]d * interval '1 second')",
				round, n, turn, size, chance.IntN(30)))
		}
		if _, err := db.Exec(t.Context(), "TRUNCATE job_active, turn, turn_waiting CASCADE"); err != nil {
			t.Fatal(err)
		}
		for turn := range 12 {
			if chance.IntN(3) == 0 {
				_, err := db.Exec(t.Context(), "INSERT INTO turn (pool, fairness_key, served_at) VALUES ('slow', 'key:guest' || $1::text, $2)",
					strconv.Itoa(turn), manyBegan.Add(-time.Duration(chance.IntN(30))*time.Minute))
				if err != nil {
					t.Fatal(err)
				}
			}
		}
		if _, err := db.Exec(t.Context(), "INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at) VALUES "+strings.Join(rows, ", "), manyBegan); err != nil {
			t.Fatal(err)
		}
		var asking []Slots
		var places []placer.Place
		for n := range 1 + chance.IntN(4) {
			var largest *float64
			if chance.IntN(3) > 0 {
				largest = new([]float64{60, 1200}[chance.IntN(2)])
			}
			s := session(t, db, fmt.Sprintf("w%d-%d", round, n), []string{"slow"}, largest, 1+chance.IntN(8))
			asking = append(asking, s)
			places = append(places, placer.Place{Session: s.Session.ID, Free: s.Free, MaxSize: largest})
		}
		// More than once, so that some turns were passed over for some places before.
		for again := range 3 {
			all, served := everything(t, db, "slow")
			want := placer.Choose(all, places, served, manyBegan)
			want = want[:min(len(want), HandOutAtOnce)]
			got, err := service.choose(t.Context(), "slow", asking, manyBegan)
			if err != nil {
				t.Fatal(err)
			}
			if !slices.Equal(got, want) {
				t.Fatalf("round %d, look %d: chose %v, not %v\nplaces %+v\njobs %+v\nserved %v", round, again, got, want, places, all, served)
			}
			different[fmt.Sprint(len(want), len(places))] = true
			if len(want) == 0 {
				break
			}
			// One of the chosen goes, as when it is cancelled.
			if err := queries.DeleteActive(t.Context(), want[chance.IntN(len(want))].Job); err != nil {
				t.Fatal(err)
			}
		}
	}
	if len(different) < 10 {
		t.Errorf("only %d kinds of choices were seen", len(different))
	}
}

// The line for a worker that refuses large jobs is put together from groups of sizes, coarse
// and fine. It is the same as with a look at every turn, however close the sizes are to the
// limit and to each other.
func TestTheFrontForASizeIsThatOfSeeingAllTurns(t *testing.T) {
	_, db := manyService(t, clock.NewSimulated(manyBegan))
	queries := store.New(db)
	chance := rand.New(rand.NewPCG(3, 4))
	for _, largest := range []float64{1200, 1234.567, 3600, 0.1, 1 << 20, 7} {
		var sizes []float64
		for range 300 {
			// Off the limit by a half of it down to its last binary digits, and by nothing.
			off := math.Ldexp(largest*(0.5+chance.Float64()/2), -chance.IntN(56))
			sizes = append(sizes, largest+[]float64{-1, -1, 1, 0}[chance.IntN(4)]*off)
		}
		sizes = append(sizes, 0, math.Nextafter(largest, 0), largest, math.Nextafter(largest, math.Inf(1)))
		takingItsTime(t, db, "TRUNCATE turn_waiting")
		_, err := db.Exec(t.Context(), `
			INSERT INTO turn_waiting (pool, turn, since, served, first, smallest)
			SELECT 'slow', 'job:' || n, $2::timestamptz + (n * 7919 % 101) * interval '1 second', n * 31 % 3, n, size
			FROM unnest($1::double precision[]) WITH ORDINALITY AS all_of_them (size, n)`, sizes, manyBegan)
		if err != nil {
			t.Fatal(err)
		}
		for _, atMost := range []int{1, 10, 400} {
			rows, err := db.Query(t.Context(), "SELECT turn FROM turn_waiting WHERE smallest <= $1 ORDER BY since, served, first LIMIT $2", largest, atMost)
			if err != nil {
				t.Fatal(err)
			}
			want, err := pgx.CollectRows(rows, pgx.RowTo[string])
			if err != nil {
				t.Fatal(err)
			}
			found, err := queries.FrontOfLineUpTo(t.Context(), store.FrontOfLineUpToParams{Pool: "slow", Largest: largest, AtMost: atMost})
			if err != nil {
				t.Fatal(err)
			}
			var got []string
			for _, row := range found {
				got = append(got, row.Turn)
			}
			if !slices.Equal(got, want) {
				t.Errorf("up to %v, the first %d: got %d turns %v, not %d %v", largest, atMost, len(got), got, len(want), want)
			}
		}
	}
}

// everything reads all that waits in a pool, oldest first, and since when each turn does.
func everything(t *testing.T, db *pgxpool.Pool, pool string) ([]placer.Job, map[string]placer.Served) {
	t.Helper()
	rows, err := db.Query(t.Context(), `
		SELECT job.id, coalesce('key:' || job.fairness_key, 'job:' || job.id), job.queued_at, coalesce(job.size, 0)::double precision, last.served_at, coalesce(last.served, 0)
		FROM job_active AS job LEFT JOIN turn AS last ON last.pool = job.pool AND last.fairness_key = 'key:' || job.fairness_key
		WHERE job.pool = $1 AND job.state = 'waiting' AND job.next_try_at IS NULL ORDER BY job.queued_at, job.id`, pool)
	if err != nil {
		t.Fatal(err)
	}
	served := make(map[string]placer.Served)
	var all []placer.Job
	for rows.Next() {
		var job placer.Job
		var servedAt *time.Time
		var order int64
		if err := rows.Scan(&job.ID, &job.Turn, &job.QueuedAt, &job.Size, &servedAt, &order); err != nil {
			t.Fatal(err)
		}
		all = append(all, job)
		if _, known := served[job.Turn]; !known {
			since := job.QueuedAt // of its oldest job
			if servedAt != nil {
				since = *servedAt
			}
			served[job.Turn] = placer.Served{At: since, Order: order}
		}
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	return all, served
}

// popular makes a job that waits in the slow pool, for one there and for many who want it
// in the fast one, which can't work.
func popular(t *testing.T, db *pgxpool.Pool, id string, size float64, crowd int) {
	t.Helper()
	_, err := db.Exec(t.Context(), `
		WITH job AS (
			INSERT INTO job_active (public_id, kind, key, state, pool, size, input, created_at, queued_at)
			VALUES ($1, 'render', $1, 'waiting', 'slow', $2, '{}', $3, $3) RETURNING id
		)
		INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
		SELECT id, 'slow', $3::timestamptz, 'slow', 'slow', 'render', $2 FROM job
		UNION ALL SELECT id, 'fast' || n, $3, 'fast', 'slow', 'render', $2 FROM job, generate_series(1, $4::integer) AS n`, id, size, manyBegan, crowd)
	if err != nil {
		t.Fatal(err)
	}
}

func stillWaitFor(t *testing.T, db *pgxpool.Pool, id string) (count int) {
	t.Helper()
	err := db.QueryRow(t.Context(), "SELECT count(*) FROM job_holder WHERE released_at IS NULL AND holder <> 'slow' AND job_id = (SELECT id FROM job_active WHERE public_id = $1)", id).Scan(&count)
	if err != nil {
		t.Fatal(err)
	}
	return count
}

// statements counts what is sent to the database, which on a busy machine is what a step
// costs. For one that does one thing after another it also counts the transactions.
type statements struct {
	count int
	// begun is how many transactions there were, undone how many of them weren't saved, and
	// longest how many statements the one with the most had.
	begun, undone, longest int
	inThis                 int
}

func (s *statements) TraceQueryStart(ctx context.Context, _ *pgx.Conn, query pgx.TraceQueryStartData) context.Context {
	s.count++
	s.inThis++
	switch query.SQL {
	case "begin":
		s.begun++
		s.undone++ // until it is saved
		s.inThis = 0
	case "commit":
		s.longest = max(s.longest, s.inThis)
	}
	return ctx
}

func (s *statements) TraceQueryEnd(_ context.Context, _ *pgx.Conn, done pgx.TraceQueryEndData) {
	if done.CommandTag.String() == "COMMIT" {
		s.undone--
	}
}

// counting returns the same service on connections whose statements are counted.
func counting(t *testing.T, service *Service, db *pgxpool.Pool) (*Service, *statements) {
	t.Helper()
	counted := &statements{}
	settings := db.Config()
	settings.ConnConfig.Tracer = counted
	pool, err := pgxpool.NewWithConfig(t.Context(), settings)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return NewService(pool, pool, service.config, service.clock, nobody{}), counted
}

// A well-known recording is asked for by many. However many hold one job, to settle it,
// to hand it out and to end it takes as many statements as with one of them.
func TestAJobCostsTheSameHoweverManyHoldIt(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	service, counted := counting(t, service, db)
	asking := []Slots{session(t, db, "w", []string{"slow"}, nil, 1)}
	during := func(do func() error) int {
		t.Helper()
		before := counted.count
		if err := do(); err != nil {
			t.Fatal(err)
		}
		return counted.count - before
	}
	costs := make(map[int][3]int)
	for _, crowd := range []int{1, failAtOnce - 1} {
		id := fmt.Sprintf("held by %d", crowd)
		popular(t, db, id, 1, crowd)
		var cost [3]int
		cost[0] = during(func() error {
			more, err := service.settleJob(t.Context(), id, always(manyBegan.Add(-time.Hour)))
			if more {
				t.Error("it isn't done, with fewer than one step takes")
			}
			return err
		})
		if left := stillWaitFor(t, db, id); left > 0 {
			t.Errorf("%d of %d weren't told", left, crowd)
		}
		// All of these ask again, for the pool that works.
		if _, err := db.Exec(t.Context(), "UPDATE job_holder SET released_at = NULL, pool = 'slow'"); err != nil {
			t.Fatal(err)
		}
		var given Handout
		cost[1] = during(func() (err error) { given, err = service.HandOut(t.Context(), "slow", asking); return err })
		if got := given[asking[0].Session.ID]; len(got) != 1 || got[0].Job != id {
			t.Fatalf("given %v", given)
		}
		cost[2] = during(func() error { return service.loseForTest(t.Context(), id) })
		costs[crowd] = cost
		if _, err := db.Exec(t.Context(), "TRUNCATE job_active, turn_waiting CASCADE"); err != nil {
			t.Fatal(err)
		}
	}
	if few, many := costs[1], costs[failAtOnce-1]; few != many {
		t.Errorf("to settle, hand out and take back a job takes %v statements with 1 holder more, and %v with %d", few, many, failAtOnce-1)
	}
}

// loseForTest takes a job back from its worker, as when that is lost.
func (s *Service) loseForTest(ctx context.Context, id string) error {
	return s.change(ctx, func(ctx context.Context, u *unit) error {
		job, err := u.lockWithKey(ctx, id)
		if err != nil {
			return err
		}
		return s.lose(ctx, u, job, ReasonLost)
	})
}

// With more of them than one step takes, each step is saved by itself. Whoever comes
// behind them has a turn after the first.
func TestThoseBehindACrowdAreToldAfterItsFirstStep(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	_, db := manyService(t, c)
	settings, err := config.Parse([]byte(manySettings))
	if err != nil {
		t.Fatal(err)
	}
	const crowd = 2*failAtOnce + 1
	popular(t, db, "popular", 1, crowd)
	popular(t, db, "another", 2, aFew+1) // larger, so it is found later
	session(t, db, "w", []string{"slow"}, nil, 1)
	// On this clock every glance at it costs a seventh of the time for one look, so that it
	// is over after a few steps.
	service := NewService(db, db, settings, hasty{c, settleFor / 7}, nobody{})
	long := manyBegan.Add(-time.Hour)

	if err := service.settleWaiting(t.Context(), always(long)); err != nil {
		t.Fatal(err)
	}
	if left := stillWaitFor(t, db, "popular"); left == 0 || left > crowd-failAtOnce {
		t.Errorf("after one look %d of %d still wait", left, crowd)
	}
	if left := stillWaitFor(t, db, "another"); left != 0 {
		t.Errorf("%d behind them weren't told", left)
	}
	for range 5 {
		if err := service.settleWaiting(t.Context(), always(long)); err != nil {
			t.Fatal(err)
		}
	}
	if left := stillWaitFor(t, db, "popular"); left != 0 {
		t.Errorf("%d are never told", left)
	}
	var told, events, slow int
	if err := db.QueryRow(t.Context(), `
		SELECT sum(json_array_length(body -> 'data' -> 'holders')), count(*), count(*) FILTER (WHERE body::text LIKE '%"slow"%')
		FROM outbox WHERE body -> 'data' ->> 'job' = 'popular'`).Scan(&told, &events, &slow); err != nil {
		t.Fatal(err)
	}
	if told != crowd || events != 3 {
		t.Errorf("%d events told %d of %d", events, told, crowd)
	}
	if slow != 0 {
		t.Error("the one who can go on was told too")
	}
}

// A worker that fell silent is noticed while everything else stands still: nobody gets a
// connection for other work, and somebody holds its session.
func TestASilentWorkerIsNoticedWhateverElseGoesOn(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	_, db := manyService(t, c)
	busy, err := pgxpool.NewWithConfig(t.Context(), db.Config())
	if err != nil {
		t.Fatal(err)
	}
	defer busy.Close()
	settings, err := config.Parse([]byte(manySettings))
	if err != nil {
		t.Fatal(err)
	}
	service := NewService(busy, db, settings, c, nobody{})
	timers := service.NewTimers()
	silent := session(t, db, "silent", []string{"slow"}, nil, 1)
	held := session(t, db, "held", []string{"slow"}, nil, 1)
	alive := session(t, db, "alive", []string{"slow"}, nil, 1)
	for range busy.Config().MaxConns {
		conn, err := busy.Acquire(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Release()
	}
	// The hand-out holds a session like this for as long as it takes.
	hold, err := db.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer hold.Rollback(context.WithoutCancel(t.Context())) //nolint:errcheck // it only read
	if _, err := store.New(hold).LiveSessions(t.Context(), []int64{held.Session.ID}); err != nil {
		t.Fatal(err)
	}
	for range 30 {
		c.Advance(time.Second)
		if _, err := service.Asking(t.Context(), "alive", alive.Session.Session); err != nil {
			t.Fatalf("a sign of life didn't get through: %v", err)
		}
		if err := timers.Listen(t.Context()); err != nil {
			t.Fatalf("the look didn't get through: %v", err)
		}
	}
	states := make(map[string]string)
	rows, err := db.Query(t.Context(), "SELECT worker, state FROM worker_session")
	if err != nil {
		t.Fatal(err)
	}
	for rows.Next() {
		var name, state string
		if err := rows.Scan(&name, &state); err != nil {
			t.Fatal(err)
		}
		states[name] = state
	}
	if states[silent.Session.Worker] != "lost" || states["alive"] != "live" || states["held"] != "live" {
		t.Errorf("the workers are %v", states)
	}
	select {
	case <-timers.Lost():
	default:
		t.Error("nobody was told to take its jobs back")
	}
}

// While the look for silent workers couldn't be saved, no sign of life could either, and
// silence counts anew from when it can.
func TestSilenceDoesntCountWhileTheDatabaseIsAway(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	service, db := manyService(t, c)
	session(t, db, "w", []string{"slow"}, nil, 1)
	timers := service.NewTimers()
	away, stop := context.WithCancel(t.Context())
	stop()
	for range 40 {
		c.Advance(time.Second)
		if err := timers.Listen(away); err == nil {
			t.Fatal("the database answered")
		}
	}
	c.Advance(time.Second)
	for range 29 {
		if err := timers.Listen(t.Context()); err != nil {
			t.Fatal(err)
		}
		c.Advance(time.Second)
	}
	var state string
	look := func() string {
		if err := db.QueryRow(t.Context(), "SELECT state FROM worker_session").Scan(&state); err != nil {
			t.Fatal(err)
		}
		return state
	}
	if look() != "live" {
		t.Fatal("it was lost although nobody could hear it")
	}
	c.Advance(time.Second)
	if err := timers.Listen(t.Context()); err != nil {
		t.Fatal(err)
	}
	if look() != "lost" {
		t.Error("it is silent for 30 seconds and still counts as live")
	}
}

// Two programs give jobs of the same people at the same moment, and chose them in opposite
// orders. Neither may wait for the other in a circle.
func TestTurnsAreTakenInOneOrder(t *testing.T) {
	service, db := manyService(t, clock.NewSimulated(manyBegan))
	const people, rounds = 6, 8
	takingItsTime(t, db, fmt.Sprintf(`
		INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, input, created_at, queued_at)
		SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'slow', 'guest' || n %% %d, '{}', '2026-12-24 11:00Z', '2026-12-24 11:00Z' FROM generate_series(0, %d) AS n`, people, 2*people*rounds-1))
	var first int64
	if err := db.QueryRow(t.Context(), "SELECT min(id) FROM job_active").Scan(&first); err != nil {
		t.Fatal(err)
	}
	asking := [][]Slots{{session(t, db, "one", []string{"slow"}, nil, people)}, {session(t, db, "other", []string{"slow"}, nil, people)}}
	for round := range rounds {
		var together sync.WaitGroup
		for who := range asking {
			var choices []placer.Choice
			for person := range people {
				choices = append(choices, placer.Choice{
					Job: first + int64((2*round+who)*people+person), Turn: fmt.Sprintf("%sguest%d", turnPrefix, person), Session: asking[who][0].Session.ID,
				})
			}
			if who == 1 {
				slices.Reverse(choices)
			}
			together.Go(func() {
				err := persist(func() error {
					return service.change(t.Context(), func(ctx context.Context, u *unit) error {
						return service.place(ctx, u, "slow", choices, asking[who], make(Handout))
					})
				})
				if err != nil {
					t.Errorf("round %d: %v", round, err)
				}
			})
		}
		together.Wait()
	}
	var left int
	if err := db.QueryRow(t.Context(), "SELECT count(*) FROM job_active WHERE state = 'waiting'").Scan(&left); err != nil || left != 0 {
		t.Errorf("%d jobs weren't given: %v", left, err)
	}
}

// persist repeats a call that ran out of time, as a caller does. That two waited for each
// other in a circle, which Postgres ends for one of them, is no reason to try again here.
func persist(call func() error) error {
	for {
		if err := call(); err == nil || strings.Contains(err.Error(), "40P01") || !store.Unavailable(err) {
			return err
		}
	}
}

// For a moment two programs may lead, and both hand out jobs of the same people, while
// others are settled. No job is given twice, and nobody waits for the other in a circle:
// Postgres would have to end one of the two.
func TestTwoWhoLeadDontGetInEachOthersWay(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	service, db := manyService(t, c)
	const count = 300
	takingItsTime(t, db, fmt.Sprintf(`
		INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, size, input, created_at, queued_at)
		SELECT 'j' || n, 'render', 'k' || n, 'waiting', CASE WHEN n %% 5 = 0 THEN 'fast' ELSE 'slow' END, 'guest' || (n * 7) %% 12,
			CASE WHEN n %% 3 = 0 THEN 3600 ELSE 60 END, '{}', '2026-12-24 11:00Z', timestamptz '2026-12-24 11:00Z' + ((n * 31) %% 300) * interval '1 second'
		FROM generate_series(1, %d) AS n`, count),
		"INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h', created_at, pool, pool, kind, size FROM job_active")
	var together sync.WaitGroup
	problems := make(chan error, 1000)
	given := make(chan string, 2*count)
	for leader := range 4 {
		// Two sizes of workers, so that they choose the same turns in different orders.
		var largest *float64
		if leader%2 == 0 {
			largest = new(1200.0)
		}
		asking := []Slots{session(t, db, fmt.Sprintf("w%d", leader), []string{"slow"}, largest, 7)}
		together.Go(func() {
			for range 25 {
				var handout Handout
				err := persist(func() (err error) { handout, err = service.HandOut(t.Context(), "slow", asking); return err })
				if err != nil {
					problems <- err
				}
				for _, job := range handout[asking[0].Session.ID] {
					given <- job.Job
				}
			}
		})
	}
	together.Go(func() { // nobody works in the fast pool
		for range 10 {
			if err := persist(func() error { return service.settleWaiting(t.Context(), always(manyBegan.Add(-time.Hour))) }); err != nil {
				problems <- err
			}
		}
	})
	together.Wait()
	close(problems)
	close(given)
	for err := range problems {
		t.Errorf("one got in the other's way: %v", err)
	}
	seen := make(map[string]bool)
	for job := range given {
		if seen[job] {
			t.Errorf("%s was given twice", job)
		}
		seen[job] = true
	}
	if len(seen) < 100 {
		t.Errorf("only %d jobs were given, which shows little", len(seen))
	}
	var twice, failed int
	if err := db.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM job_attempt WHERE number > 1), (SELECT count(*) FROM job_history WHERE state = 'failed')").Scan(&twice, &failed); err != nil {
		t.Fatal(err)
	}
	if twice != 0 || failed != count/5 {
		t.Errorf("%d attempts are second ones, and %d jobs failed, not %d", twice, failed, count/5)
	}
}

// Every second the timers look for workers that fell silent, and for what they left
// behind. That reads the workers and the few jobs they have, however many jobs wait: so
// how soon silence is noticed doesn't depend on the backlog.
func TestTheLookForSilentWorkersDoesntSeeTheBacklog(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	service, db := manyService(t, c)
	cost := func(waiting int) int {
		t.Helper()
		fill(t, db, "TRUNCATE job_active, turn_waiting CASCADE", "TRUNCATE worker_session CASCADE",
			`INSERT INTO worker_session (worker, session, pools, slots, state, hello_at, last_seen_at)
				SELECT 'w' || n, 's' || n, '{slow}', 4, 'live', '2026-12-24 11:00Z', timestamptz '2026-12-24 12:00Z' - CASE WHEN n = 1 THEN interval '31 seconds' ELSE interval '0' END
				FROM generate_series(1, 20) AS n`,
			`INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at, session_id, given_at)
				SELECT 'given' || id, 'render', 'given' || id, 'given', 'slow', '{}', '2026-12-24 12:00Z', '2026-12-24 12:00Z', id, '2026-12-24 12:00Z' FROM worker_session`,
			"INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size) SELECT id, 'h', created_at, 'slow', 'slow', kind, 0 FROM job_active",
			"INSERT INTO job_attempt (job_id, number, worker, state, given_at) SELECT id, 0, 'w', 'given', given_at FROM job_active",
			fmt.Sprintf(`INSERT INTO job_active (public_id, kind, key, state, pool, fairness_key, input, created_at, queued_at)
				SELECT 'j' || n, 'render', 'k' || n, 'waiting', 'slow', 'guest' || n %% 5000, '{}', '2026-12-24 11:00Z', '2026-12-24 11:00Z' FROM generate_series(1, %d) AS n`, waiting))
		takingItsTime(t, db, "VACUUM ANALYZE worker_session", "VACUUM ANALYZE job_attempt")
		read := &pagesRead{t: t, db: db}
		pages := read.of(func(conn *pgxpool.Pool) error {
			counted := NewService(conn, conn, service.config, c, nobody{})
			timers := &Timers{service: counted, lost: make(chan struct{}, 1), hearing: manyBegan.Add(-time.Hour), last: manyBegan}
			if err := timers.Listen(t.Context()); err != nil {
				return err
			}
			return timers.Watch(t.Context())
		})
		var lost, back int
		if err := db.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM worker_session WHERE state = 'lost'), (SELECT count(*) FROM job_active WHERE public_id LIKE 'given%' AND state = 'waiting')").Scan(&lost, &back); err != nil {
			t.Fatal(err)
		}
		if lost != 1 || back != 1 {
			t.Errorf("with %d waiting, %d workers were lost and %d jobs taken back", waiting, lost, back)
		}
		return pages
	}
	few, many := cost(10), cost(20_000)
	t.Logf("%d pages with 10 waiting, %d with 20,000", few, many)
	// An index is a level or two deeper with more in it. All that wait are over 700 pages.
	if few == 0 || many > 2*few+20 {
		t.Errorf("it reads %d pages with 10 waiting, and %d with 20,000", few, many)
	}
}
