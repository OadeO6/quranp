package jobs_test

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/api/client"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/jobs"
	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

const settings = `
pools:
  slow: {dispatch: placed, unavailable_after: 2m}
  fast: {dispatch: placed, unavailable_after: 2m}
  built: {dispatch: placed, unavailable_after: 2m, build: b2}
  echo: {dispatch: direct}
  letters: {dispatch: direct, unavailable_after: 2m}
kinds:
  render:
    pools: [slow, fast]
    moves: [{from: slow, to: fast}]
    tries: 2
    limits: {run: 10m}
  built: {pools: [built], tries: 1, limits: {run: 1m}}
  echo: {pools: [echo], tries: 1, limits: {run: 1m}}
  mail: {pools: [echo], tries: 1, same_key: join, limits: {run: 1m}}
  letter: {pools: [letters], tries: 1, limits: {run: 1m}}
`

// bench is a Service on a database of its own, with a clock the test moves.
type bench struct {
	*jobs.Service
	t     *testing.T
	db    *pgxpool.Pool
	clock *clock.Simulated
	woken signals
	// timers are those of a server that was active from the beginning.
	timers *jobs.Timers
}

type signals struct {
	mu     sync.Mutex
	pools  []string
	events int
}

func (s *signals) JobsWaiting(pool string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.pools = append(s.pools, pool)
}

func (s *signals) EventsWaiting() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.events++
}

// newBench also lets the test run beside the others: nothing is shared.
func newBench(t *testing.T) *bench {
	t.Helper()
	t.Parallel()
	parsed, err := config.Parse([]byte(settings))
	if err != nil {
		t.Fatal(err)
	}
	b := &bench{t: t, db: storetest.New(t), clock: clock.NewSimulated(time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC))}
	if err := insist(func() error { return store.EnsurePartitions(t.Context(), b.db, b.clock.Now()) }); err != nil {
		t.Fatal(err)
	}
	b.Service = jobs.NewService(b.db, b.db, parsed, b.clock, &b.woken)
	b.timers = b.NewTimers()
	return b
}

func ask(kind, key, holder string) client.NewJob {
	return client.NewJob{Kind: kind, Key: key, Holder: holder, Input: json.RawMessage(`{"n": 9007199254740993}`)}
}

// insist repeats a call while the database can't be asked. Over HTTP that is a 503,
// and whoever gets one asks again: on a busy machine it is a right answer.
func insist(call func() error) error {
	for {
		if err := call(); err == nil || !store.Unavailable(err) {
			return err
		}
	}
}

func insistOn[T any](call func() (T, error)) (answer T, err error) {
	err = insist(func() (err error) { answer, err = call(); return err })
	return answer, err
}

func (b *bench) enqueue(wanted client.NewJob) (client.Job, bool) {
	b.t.Helper()
	made := false
	job, err := insistOn(func() (client.Job, error) {
		job, first, err := b.Enqueue(b.t.Context(), wanted)
		made = made || first
		return job, err
	})
	if err != nil {
		b.t.Fatal(err)
	}
	return job, made
}

func (b *bench) get(id string) client.Job {
	b.t.Helper()
	job, err := insistOn(func() (client.Job, error) { return b.Get(b.t.Context(), id) })
	if err != nil {
		b.t.Fatal(err)
	}
	return job
}

func (b *bench) release(id, holder string) client.Job {
	b.t.Helper()
	job, err := insistOn(func() (client.Job, error) { return b.Release(b.t.Context(), id, holder) })
	if err != nil {
		b.t.Fatal(err)
	}
	return job
}

// told returns the events waiting in the outbox, oldest first.
func (b *bench) told() []client.JobChanged {
	b.t.Helper()
	rows, err := b.db.Query(b.t.Context(), "SELECT body FROM outbox ORDER BY id")
	if err != nil {
		b.t.Fatal(err)
	}
	defer rows.Close()
	var all []client.JobChanged
	for rows.Next() {
		var body []byte
		if err := rows.Scan(&body); err != nil {
			b.t.Fatal(err)
		}
		var event client.JobChangedEvent
		if err := json.Unmarshal(body, &event); err != nil {
			b.t.Fatal(err)
		}
		all = append(all, event.Data)
	}
	if err := rows.Err(); err != nil {
		b.t.Fatal(err)
	}
	return all
}

func (b *bench) lastTold() client.JobChanged {
	b.t.Helper()
	all := b.told()
	if len(all) == 0 {
		b.t.Fatal("nobody was told anything")
	}
	return all[len(all)-1]
}

func TestANewJobIsSavedWholeAndItsHolderIsTold(t *testing.T) {
	b := newBench(t)
	wanted := ask("render", "a", "h1")
	wanted.Pool, wanted.FairnessKey, wanted.Size = new("slow"), new("customer"), new(12.5)
	job, made := b.enqueue(wanted)
	if !made || job.State != client.Waiting || job.Pool != "slow" || *job.FairnessKey != "customer" || *job.Size != 12.5 {
		t.Errorf("got %+v, made %v", job, made)
	}
	if string(job.Input) != `{"n": 9007199254740993}` {
		t.Errorf("the input was changed: %s", job.Input)
	}
	told := b.lastTold()
	if told.Job != job.Id || told.From != nil || told.To != client.Waiting || !slices.Equal(told.Holders, []string{"h1"}) || told.Sequence != 1 {
		t.Errorf("told %+v", told)
	}
	if !slices.Equal(b.woken.pools, []string{"slow"}) || b.woken.events != 1 {
		t.Errorf("signalled %v and %d times for events", b.woken.pools, b.woken.events)
	}
}

func TestTheSameKeyAtTheSameInstantIsOneJob(t *testing.T) {
	b := newBench(t)
	const callers = 40
	var (
		wait  sync.WaitGroup
		mu    sync.Mutex
		ids   = make(map[string]bool)
		makes int
	)
	start := make(chan struct{})
	for i := range callers {
		wait.Go(func() {
			<-start
			// Every holder asks twice, as a relay does after a lost answer.
			for range 2 {
				made := false
				job, err := insistOn(func() (job client.Job, err error) {
					job, made, err = b.Enqueue(t.Context(), ask("echo", "same", fmt.Sprintf("h%d", i)))
					return job, err
				})
				if err != nil {
					t.Error(err)
					return
				}
				mu.Lock()
				ids[job.Id] = true
				if made {
					makes++
				}
				mu.Unlock()
			}
		})
	}
	close(start)
	wait.Wait()
	if len(ids) != 1 || makes != 1 {
		t.Errorf("%d jobs, made %d times", len(ids), makes)
	}
	told := b.told()
	if len(told) != callers {
		t.Errorf("%d holders were told %d times", callers, len(told))
	}
	for i, event := range told {
		if event.Sequence != i+1 {
			t.Errorf("event %d has the sequence %d", i, event.Sequence)
		}
	}
}

func TestARepeatByTheSameHolderChangesNothing(t *testing.T) {
	b := newBench(t)
	first, _ := b.enqueue(ask("echo", "a", "h1"))
	before := len(b.told())
	again := ask("echo", "a", "h1")
	again.ExpiresAt = new(b.clock.Now().Add(time.Minute))
	second, made := b.enqueue(again)
	if made || second.Id != first.Id || len(b.told()) != before {
		t.Errorf("made %v, job %s, %d new events", made, second.Id, len(b.told())-before)
	}
}

func TestAHolderThatLetGoIsStillRecognised(t *testing.T) {
	b := newBench(t)
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	if got := b.release(job.Id, "h1"); got.State != client.Cancelled || got.Failure.Reason != "released" {
		t.Fatalf("got %+v", got)
	}
	if told := b.lastTold(); told.To != client.Cancelled || !slices.Equal(told.Holders, []string{"h1"}) {
		t.Errorf("the last to let go should be told, but it was %+v", told)
	}
	late, made := b.enqueue(ask("echo", "a", "h1"))
	if made || late.Id != job.Id {
		t.Error("a late repeat started a job nobody wants")
	}
	fresh, made := b.enqueue(ask("echo", "a", "h2"))
	if !made || fresh.Id == job.Id {
		t.Error("a new holder should get a new job, since the old one was cancelled")
	}
}

// Two let go at almost the same moment. Whoever came second is the last, also by a
// clock that says the same for both, or that of a transaction which began earlier.
func TestOnlyTheLastToLetGoHearsTheEnd(t *testing.T) {
	for name, later := range map[string]time.Duration{"at the same instant": 0, "having begun before the other": -time.Second} {
		t.Run(name, func(t *testing.T) {
			b := newBench(t)
			job, _ := b.enqueue(ask("echo", "a", "h1"))
			b.enqueue(ask("echo", "a", "h2"))
			b.release(job.Id, "h1")
			b.clock.Advance(later)
			b.release(job.Id, "h2")
			if told := b.lastTold(); told.To != client.Cancelled || !slices.Equal(told.Holders, []string{"h2"}) {
				t.Errorf("told %+v", told)
			}
		})
	}
}

func TestAJobGoesOnWhileSomebodyNeedsIt(t *testing.T) {
	b := newBench(t)
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	b.enqueue(ask("echo", "a", "h2"))
	if got := b.release(job.Id, "h1"); got.State != client.Waiting || !slices.Equal(got.Holders, []string{"h2"}) {
		t.Errorf("after the first let go: %+v", got)
	}
	b.release(job.Id, "h1") // again
	b.release(job.Id, "stranger")
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Errorf("it is %s", got.State)
	}
	if got := b.release(job.Id, "h2"); got.State != client.Cancelled {
		t.Errorf("after the last let go: %s", got.State)
	}
}

func TestTheLaterExpiryCounts(t *testing.T) {
	b := newBench(t)
	at := func(d time.Duration) *time.Time { return new(b.clock.Now().Add(d)) }
	tests := []struct {
		name                 string
		first, second, after *time.Time
	}{
		{"later", at(time.Minute), at(time.Hour), at(time.Hour)},
		{"earlier", at(time.Hour), at(time.Minute), at(time.Hour)},
		{"none", at(time.Minute), nil, nil},
		{"none before", nil, at(time.Minute), nil},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			first, second := ask("echo", test.name, "h1"), ask("echo", test.name, "h2")
			first.ExpiresAt, second.ExpiresAt = test.first, test.second
			job, _ := b.enqueue(first)
			b.enqueue(second)
			var got *time.Time
			err := b.db.QueryRow(t.Context(), "SELECT expires_at FROM job_active WHERE public_id = $1", job.Id).Scan(&got)
			if err != nil {
				t.Fatal(err)
			}
			if (got == nil) != (test.after == nil) || got != nil && !got.Equal(*test.after) {
				t.Errorf("got %v, want %v", got, test.after)
			}
		})
	}
}

func TestAWaitingJobMovesOnlyWhereItsKindAllows(t *testing.T) {
	b := newBench(t)
	in := func(pool, holder string) client.NewJob {
		wanted := ask("render", "a", holder)
		wanted.Pool = &pool
		return wanted
	}
	b.worker("w", "slow", "fast")
	job, _ := b.enqueue(in("slow", "h1"))
	if moved, _ := b.enqueue(in("fast", "h2")); moved.Id != job.Id || moved.Pool != "fast" {
		t.Errorf("it should have moved: %+v", moved)
	}
	if got := b.woken.pools[len(b.woken.pools)-1]; got != "fast" {
		t.Errorf("the pool %s was woken", got)
	}
	if stays, _ := b.enqueue(in("slow", "h3")); stays.Pool != "fast" {
		t.Error("it moved back")
	}
	if repeat, _ := b.enqueue(in("slow", "h1")); repeat.Pool != "fast" {
		t.Error("a repeat moved it back")
	}
}

func TestCallsThatDontFitTheConfiguration(t *testing.T) {
	b := newBench(t)
	elsewhere := ask("render", "a", "h")
	elsewhere.Pool = new("echo")
	large := ask("echo", "a", "h")
	large.Input = json.RawMessage(`"` + string(make([]byte, 64<<10)) + `"`)
	for name, wanted := range map[string]client.NewJob{
		"unknown kind": ask("nothing", "a", "h"), "no pool named": ask("render", "a", "h"),
		"wrong pool": elsewhere, "large input": large,
	} {
		t.Run(name, func(t *testing.T) {
			_, _, err := b.Enqueue(t.Context(), wanted)
			if _, invalid := errors.AsType[*jobs.InvalidError](err); !invalid {
				t.Errorf("got %v", err)
			}
		})
	}
	if _, err := b.Get(t.Context(), "j_none"); !errors.Is(err, jobs.ErrNotFound) {
		t.Errorf("got %v", err)
	}
	if _, err := b.Release(t.Context(), "j_none", "h"); !errors.Is(err, jobs.ErrNotFound) {
		t.Errorf("got %v", err)
	}
	if _, err := b.Rerun(t.Context(), "j_none", client.Rerun{By: "ada", FailedUntil: b.clock.Now()}); !errors.Is(err, jobs.ErrNotFound) {
		t.Errorf("got %v", err)
	}
}
