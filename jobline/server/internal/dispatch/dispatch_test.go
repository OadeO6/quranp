package dispatch_test

import (
	"context"
	"errors"
	"log/slog"
	"slices"
	"sync"
	"testing"
	"testing/synctest"
	"time"

	"jobline/server/internal/api/worker"
	"jobline/server/internal/dispatch"
	"jobline/server/internal/jobs"
	"jobline/server/internal/store"
)

// queue is a source with jobs in memory. It notes what each session has, as the
// database does.
type queue struct {
	mu      sync.Mutex
	waiting []string
	given   map[int64][]worker.AttemptRef
	broken  bool
	before  func() // called when a hand-out begins
}

func (q *queue) Missed(_ context.Context, asking []jobs.Slots) (jobs.Handout, error) {
	q.mu.Lock()
	defer q.mu.Unlock()
	missed := make(jobs.Handout)
	for _, a := range asking {
		for _, ref := range q.given[a.Session.ID] {
			if !slices.Contains(a.Holding, ref) {
				missed[a.Session.ID] = append(missed[a.Session.ID], worker.GivenJob{Job: ref.Job, Attempt: ref.Attempt})
			}
		}
	}
	return missed, nil
}

func (q *queue) HandOut(_ context.Context, _ string, asking []jobs.Slots) (jobs.Handout, error) {
	if q.before != nil {
		q.before()
	}
	q.mu.Lock()
	defer q.mu.Unlock()
	if q.broken {
		return nil, errors.New("broken")
	}
	handout := make(jobs.Handout)
	for _, a := range asking {
		for range min(a.Free, len(q.waiting)) {
			job := q.waiting[0]
			q.waiting = q.waiting[1:]
			handout[a.Session.ID] = append(handout[a.Session.ID], worker.GivenJob{Job: job, Attempt: 1})
			q.given[a.Session.ID] = append(q.given[a.Session.ID], worker.AttemptRef{Job: job, Attempt: 1})
		}
	}
	return handout, nil
}

func (q *queue) add(jobs ...string) {
	q.mu.Lock()
	defer q.mu.Unlock()
	q.waiting = append(q.waiting, jobs...)
}

// start runs a dispatcher over a queue until the test ends.
func start(t *testing.T, waiting ...string) (*dispatch.Dispatcher, *queue) {
	t.Helper()
	q := &queue{waiting: waiting, given: make(map[int64][]worker.AttemptRef)}
	d := dispatch.New(func(string, time.Duration) {}, slog.New(slog.DiscardHandler))
	ctx, stop := context.WithCancel(t.Context())
	stopped := make(chan struct{})
	go func() { defer close(stopped); d.Run(ctx, q) }()
	t.Cleanup(func() { stop(); <-stopped })
	return d, q
}

func slots(session int64, free int, holding ...worker.AttemptRef) jobs.Slots {
	return jobs.Slots{
		Session: store.WorkerSession{ID: session, Worker: "w", Session: string(rune('a' + session)), Pools: []string{"p"}},
		Free:    free, Holding: holding,
	}
}

func names(given []worker.GivenJob) []string {
	var all []string
	for _, job := range given {
		all = append(all, job.Job)
	}
	return all
}

// Inside synctest time stands still until everybody waits, so every duration is
// exact.

func TestAWaitingAskIsWokenAtOnce(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, q := start(t)
		go func() {
			time.Sleep(300 * time.Millisecond)
			q.add("a", "b")
			d.JobsWaiting("p")
		}()
		began := time.Now()
		if got := names(d.Ask(t.Context(), slots(1, 1), time.Minute)); !slices.Equal(got, []string{"a"}) {
			t.Errorf("got %v", got)
		}
		if took := time.Since(began); took != 300*time.Millisecond {
			t.Errorf("after %s", took)
		}
	})
}

func TestALostSignalCostsAtMostASecond(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, q := start(t)
		go func() {
			time.Sleep(300 * time.Millisecond)
			q.add("a")
		}()
		began := time.Now()
		if got := d.Ask(t.Context(), slots(1, 1), time.Minute); len(got) != 1 || time.Since(began) > time.Second {
			t.Errorf("got %v after %s", names(got), time.Since(began))
		}
	})
}

func TestAnAskEndsEmptyWhenItsTimeIsOver(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, q := start(t)
		began := time.Now()
		if got := d.Ask(t.Context(), slots(1, 1), 25*time.Second); got != nil || time.Since(began) != 25*time.Second {
			t.Errorf("got %v after %s", names(got), time.Since(began))
		}
		q.add("a")
		time.Sleep(5 * time.Second)
		if len(q.given[1]) != 0 {
			t.Error("a job was given to an ask that had ended")
		}
	})
}

func TestALostAnswerIsGivenAgainInsteadOfNewWork(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, _ := start(t, "a", "b")
		first := d.Ask(t.Context(), slots(1, 1), time.Minute)
		again := d.Ask(t.Context(), slots(1, 1), time.Minute)
		if !slices.Equal(names(first), []string{"a"}) || !slices.Equal(names(again), []string{"a"}) {
			t.Errorf("first %v, then %v", names(first), names(again))
		}
		known := worker.AttemptRef{Job: "a", Attempt: 1}
		if next := d.Ask(t.Context(), slots(1, 1, known), time.Minute); !slices.Equal(names(next), []string{"b"}) {
			t.Errorf("then %v", names(next))
		}
	})
}

// The old ask gets a job at the very moment the new one comes: one slot must not
// end up with two jobs. The new ask comes while the round for the old one is
// under way, and has to wait for it.
func TestTwoAsksOfOneSessionNeverGetMoreThanItsSlots(t *testing.T) {
	d, q := start(t)
	var answers sync.WaitGroup
	var second sync.Once
	ask := func() { d.Ask(t.Context(), slots(1, 1), 300*time.Millisecond) }
	q.before = func() {
		second.Do(func() {
			answers.Go(ask)
			time.Sleep(50 * time.Millisecond) // the new ask is waiting at the door now
		})
	}
	q.add("a", "b")
	answers.Go(ask)
	answers.Wait()
	if len(q.given[1]) != 1 {
		t.Errorf("one slot was given %v", q.given[1])
	}
}

func TestLeavingAndClosingEndOpenAsks(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, _ := start(t)
		for _, end := range []func(){func() { d.Leave("w", "b") }, d.Close} {
			began := time.Now()
			go func() { time.Sleep(time.Second); end() }()
			if got := d.Ask(t.Context(), slots(1, 1), time.Minute); got != nil || time.Since(began) != time.Second {
				t.Errorf("got %v after %s", names(got), time.Since(began))
			}
		}
		if began := time.Now(); d.Ask(t.Context(), slots(1, 1), time.Minute) != nil || time.Since(began) != 0 {
			t.Error("a closed dispatcher kept an ask waiting")
		}
	})
}

// When this copy isn't active any more, its workers must not wait here.
func TestAsksEndWithTheTermAndWorkAgainInTheNext(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		q := &queue{given: make(map[int64][]worker.AttemptRef)}
		d := dispatch.New(func(string, time.Duration) {}, slog.New(slog.DiscardHandler))
		term, lose := context.WithCancel(t.Context())
		go d.Run(term, q)
		began := time.Now()
		go func() { time.Sleep(time.Second); lose() }()
		if d.Ask(t.Context(), slots(1, 1), time.Minute) != nil || time.Since(began) != time.Second {
			t.Errorf("an open ask ended after %s", time.Since(began))
		}
		if d.Ask(t.Context(), slots(1, 1), time.Minute) != nil || time.Since(began) != time.Second {
			t.Error("a new ask had to wait")
		}
		next, stop := context.WithCancel(t.Context())
		defer stop()
		go d.Run(next, q)
		synctest.Wait()
		q.add("a")
		if got := d.Ask(t.Context(), slots(1, 1), time.Minute); len(got) != 1 {
			t.Errorf("in the next term it got %v", names(got))
		}
	})
}

func TestAWorkerOfSeveralPoolsGetsJobsOfEach(t *testing.T) {
	d := dispatch.New(func(string, time.Duration) {}, slog.New(slog.DiscardHandler))
	first := make(map[string]int)
	asked := false
	source := poolSource(func(pool string) {
		if !asked {
			first[pool]++
		}
		asked = true
	})
	both := slots(1, 1)
	both.Session.Pools = []string{"p", "q", "r"}
	ctx, stop := context.WithTimeout(t.Context(), 50*time.Millisecond)
	defer stop()
	var asking sync.WaitGroup
	asking.Go(func() { d.Ask(ctx, both, time.Minute) })
	time.Sleep(10 * time.Millisecond)
	for range 9 {
		asked = false
		d.Round(ctx, source)
	}
	asking.Wait()
	if first["p"] != 3 || first["q"] != 3 || first["r"] != 3 {
		t.Errorf("the pools came first %v times", first)
	}
}

// poolSource has no jobs, and says which pool it is asked for.
type poolSource func(pool string)

func (poolSource) Missed(context.Context, []jobs.Slots) (jobs.Handout, error) { return nil, nil }

func (s poolSource) HandOut(_ context.Context, pool string, _ []jobs.Slots) (jobs.Handout, error) {
	s(pool)
	return nil, nil
}

func TestTroubleWithTheSourceOnlyDelays(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		d, q := start(t, "a")
		q.broken = true
		go func() {
			time.Sleep(2500 * time.Millisecond)
			q.mu.Lock()
			defer q.mu.Unlock()
			q.broken = false
		}()
		if got := d.Ask(t.Context(), slots(1, 1), time.Minute); !slices.Equal(names(got), []string{"a"}) {
			t.Errorf("got %v", names(got))
		}
	})
}
