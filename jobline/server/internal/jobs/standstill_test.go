package jobs

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
)

// standstill is a clock that leaps ahead when somebody looks at it for the nth time, as if
// the program had been stopped right before.
type standstill struct {
	*clock.Simulated
	nth, looks int
	leap       time.Duration
}

func (s *standstill) Now() time.Time {
	if s.looks++; s.looks == s.nth {
		s.Advance(s.leap)
	}
	return s.Simulated.Now()
}

// The program stands still for three minutes, and its worker is well all the time. Each of
// the timers' loops may be the first to go on after that, or be in the middle of its look.
// None may blame the worker for the silence, or those who wait for its pool.
func TestNobodyIsBlamedForAStandstill(t *testing.T) {
	settings, err := config.Parse([]byte(`
pools:
  slow: {dispatch: placed, unavailable_after: 2m}
  fast: {dispatch: placed, unavailable_after: 2m}
kinds:
  render: {pools: [slow, fast], tries: 2, limits: {run: 1h, start: 30s, stop: 30s, first_mark: 30s, mark: 2m}}
`))
	if err != nil {
		t.Fatal(err)
	}
	for name, look := range map[string]func(*Timers, context.Context) error{
		"listen": (*Timers).Listen, "watch": (*Timers).Watch, "settle": (*Timers).Settle,
	} {
		t.Run(name, func(t *testing.T) {
			_, db := manyService(t, clock.NewSimulated(manyBegan))
			session(t, db, "w", []string{"slow"}, nil, 4)
			do := func(statement string, values ...any) {
				t.Helper()
				if _, err := db.Exec(t.Context(), statement, values...); err != nil {
					t.Fatalf("%s: %v", statement, err)
				}
			}
			for nth := 1; ; nth++ {
				if nth > 50 {
					t.Fatal("the look doesn't end")
				}
				at := manyBegan.Add(time.Duration(nth) * time.Hour)
				c := &standstill{Simulated: clock.NewSimulated(at), nth: nth, leap: 3 * time.Minute}
				do("TRUNCATE job_active, turn_waiting, outbox CASCADE")
				do("UPDATE worker_session SET state = 'live', last_seen_at = $1", at)
				do(`INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at, attempt, session_id, given_at, started_at, last_mark_at, stop_reason, stop_asked_at)
					SELECT id, 'render', id, state, 'slow', '{}', $1, $1, CASE WHEN session THEN 1 ELSE 0 END, CASE WHEN session THEN (SELECT id FROM worker_session) END,
						CASE WHEN session THEN $1::timestamptz END, CASE WHEN state = 'running' THEN $1::timestamptz END, CASE WHEN id = 'marked' THEN $1::timestamptz END,
						CASE WHEN id = 'asked to stop' THEN 'time_limit' END, CASE WHEN id = 'asked to stop' THEN $1::timestamptz END
					FROM (VALUES ('waiting', 'waiting', false), ('given', 'given', true), ('not marked', 'running', true), ('marked', 'running', true), ('asked to stop', 'running', true)) AS job (id, state, session)`, at)
				do("INSERT INTO job_attempt (job_id, number, worker, state, given_at) SELECT id, 1, 'w', 'given', $1 FROM job_active WHERE state <> 'waiting'", at)
				// One who waits for the fast pool, which has no worker, leads the look to this job.
				do(`INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
					SELECT id, wanted, $1, wanted, 'slow', 'render', 0 FROM job_active, unnest(ARRAY['slow', 'fast']) AS wanted`, at)
				timers := &Timers{
					service: NewService(db, db, settings, c, nobody{}), lost: make(chan struct{}, 1),
					hearing: at.Add(-time.Hour), last: at,
				}
				if err := look(timers, t.Context()); err != nil {
					t.Fatal(err)
				}
				if c.looks < nth {
					return // it was through before
				}
				var blamed []string
				if err := db.QueryRow(t.Context(), `
					SELECT array_agg(what) FROM (
						SELECT 'the worker is ' || state FROM worker_session WHERE state <> 'live'
						UNION ALL SELECT public_id || ' was asked to stop' FROM job_active WHERE stop_reason IS NOT NULL AND public_id <> 'asked to stop'
						UNION ALL SELECT public_id || ' was taken from its worker' FROM job_active WHERE session_id IS NULL AND public_id <> 'waiting'
						UNION ALL SELECT public_id || ' failed for who waits for the worker' FROM job_holder JOIN job_active ON job_active.id = job_id WHERE holder = 'slow' AND released_at IS NOT NULL
						UNION ALL SELECT (5 - count(*)) || ' jobs ended' FROM job_active HAVING count(*) < 5
					) AS blame (what)`).Scan(&blamed); err != nil {
					t.Fatal(err)
				}
				if len(blamed) > 0 {
					t.Errorf("after a standstill before look %d at the clock: %v", nth, blamed)
				}
			}
		})
	}
}

// One job takes longer than a look each time it is tried, and never comes to an end. The
// others that are handled alone have their turn with the next looks.
func TestAJobThatNeverFitsLetsTheOthersHaveTheirTurn(t *testing.T) {
	c := clock.NewSimulated(manyBegan)
	service, db := manyService(t, c)
	ids := []string{"never", "second", "third"}
	for _, id := range ids {
		popular(t, db, id, 1, aFew+1)
	}
	tried := make(map[string]int)
	for range ids {
		err := service.workOff(t.Context(), waitingWork{
			limit: settleFor, pace: &service.settling,
			look: func(context.Context) ([]string, error) { return ids, nil },
			do: func(context.Context, *unit, *store.JobActive) error {
				t.Error("many hold it, and it was handled together with others")
				return nil
			},
			alone: func(_ context.Context, id string) (more bool, err error) {
				tried[id]++
				c.Advance(2 * settleFor)
				return true, nil
			},
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	for _, id := range ids {
		if tried[id] != 1 {
			t.Errorf("in %d looks they were tried %v times", len(ids), tried)
			break
		}
	}
}

// To settle a job costs the same however many people hold it, but for one thing: if it
// moves to another pool, a row for each of them says where it waits now (0102).
func TestOnlyAMoveCostsARowForEachHolder(t *testing.T) {
	t.Parallel()
	const few, many = 600, 5000 // both are more than one step tells
	pages := make(map[string]map[int]int)
	for _, here := range []string{"slow", "fast"} {
		pages[here] = make(map[int]int)
		for _, crowd := range []int{few, many} {
			service, db := manyServiceIn(t, clock.NewSimulated(manyBegan))
			session(t, db, "w", []string{"slow"}, nil, 1)
			fill(t, db, fmt.Sprintf(`
				WITH job AS (
					INSERT INTO job_active (public_id, kind, key, state, pool, size, input, created_at, queued_at)
					VALUES ('popular', 'render', 'popular', 'waiting', '%[2]s', 1, '{}', '2026-12-24 11:00Z', '2026-12-24 11:00Z') RETURNING id
				)
				INSERT INTO job_holder (job_id, holder, since, pool, waits_in, kind, size)
				SELECT id, 'slow', timestamptz '2026-12-24 11:00Z', 'slow', '%[2]s', 'render', 1 FROM job
				UNION ALL SELECT id, 'fast' || n, '2026-12-24 11:00Z', 'fast', '%[2]s', 'render', 1 FROM job, generate_series(1, %[1]d) AS n`, crowd, here))
			read := &pagesRead{t: t, db: db}
			for done, tries := false, 1; !done; tries++ {
				var more bool
				var err error
				pages[here][crowd] = read.of(func(conn *pgxpool.Pool) error {
					more, err = NewService(conn, conn, service.config, service.clock, nobody{}).settleJob(t.Context(), "popular", always(manyBegan.Add(-time.Hour)))
					return nil
				})
				switch {
				case err == nil && more:
					done = true
				case store.Unavailable(err) && tries < 20: // a busy machine was too slow for a step; the next look tries again
					vacuum(t, db)
				default:
					t.Fatalf("one step told them all (%t), or it failed %d times: %v", !more, tries, err)
				}
			}
			t.Logf("%d hold it, it waits in %s: %d pages, %v", crowd, here, pages[here][crowd], read.where)
			var pool string
			if err := db.QueryRow(t.Context(), "SELECT pool FROM job_active").Scan(&pool); err != nil || pool != "slow" {
				t.Errorf("it waits in %s, %v", pool, err)
			}
		}
	}
	if stays := pages["slow"]; stays[many] > stays[few]+500 {
		t.Errorf("a job that stays costs %d pages with %d holders, and %d with %d", stays[few], few, stays[many], many)
	}
	// Measured were 11 for each.
	if moves := pages["fast"]; moves[many]-moves[few] > 20*(many-few) {
		t.Errorf("a move costs %d pages with %d holders, and %d with %d: that is more than a row for each", moves[few], few, moves[many], many)
	}
}
