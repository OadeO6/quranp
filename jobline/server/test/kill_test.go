package test

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math/rand/v2"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/testcontainers/testcontainers-go/modules/postgres"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/store/storetest"
)

func TestReadinessFollowsTheDatabase(t *testing.T) {
	t.Parallel()
	container, url := storetest.StartPostgres(t)
	s := newSite(t, url)
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	job := enqueue(t, p.address, "echo", "before")
	if status, body := p.get("/readyz", clientKey); status != http.StatusOK || !strings.Contains(body, `"database":{"ok":true`) {
		t.Errorf("%d %s", status, body)
	}

	stop, start := control(t, container)
	stop()
	eventually(t, 2500*time.Millisecond, "readyz says no and names the database", func() bool {
		status, body := p.get("/readyz", clientKey)
		return status == http.StatusServiceUnavailable && strings.Contains(body, `"database":{"ok":false`)
	})
	if status, body := p.get("/readyz", ""); status != http.StatusServiceUnavailable || strings.Contains(body, "database") {
		t.Errorf("a stranger was told: %d %s", status, body)
	}
	began := time.Now()
	if status, _ := p.get("/healthz", ""); status != http.StatusOK || time.Since(began) > 100*time.Millisecond {
		t.Errorf("healthz: %d after %s", status, time.Since(began))
	}
	if status, _ := post(t.Context(), p.address, "/v1/jobs", clientKey, client.NewJob{Kind: "echo", Key: "k", Holder: "h", Input: json.RawMessage(`{}`)}, nil); status != http.StatusServiceUnavailable {
		t.Errorf("a call without a database was answered %d", status)
	}

	start()
	eventually(t, inTheEnd, "ready again", p.ready)
	if status, _ := p.get("/v1/jobs/"+job.Id, clientKey); status != http.StatusOK {
		t.Errorf("the job from before: %d", status)
	}
}

func control(t *testing.T, container *postgres.PostgresContainer) (stop, start func()) {
	t.Helper()
	return func() {
			if err := container.Stop(t.Context(), new(time.Duration)); err != nil {
				t.Fatal(err)
			}
		}, func() {
			if err := container.Start(t.Context()); err != nil {
				t.Fatal(err)
			}
		}
}

// silencer stands between Jobline and Postgres. Told to be silent, it passes
// nothing on any more and closes nothing: so does a machine that vanished.
type silencer struct {
	address string
	silent  atomic.Bool
	// only, if set, silences just the first connection on which it is said.
	only atomic.Pointer[string]
	// slow is how long everything the database says takes on its way.
	slow atomic.Int64
}

func newSilencer(t testing.TB, target string) *silencer {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { listener.Close() })
	s := &silencer{address: listener.Addr().String()}
	pass := func(to, from net.Conn, dead *atomic.Bool, slow *atomic.Int64) {
		buffer := make([]byte, 32<<10)
		for {
			n, err := from.Read(buffer)
			time.Sleep(time.Duration(slow.Load()))
			if word := s.only.Load(); word != nil && bytes.Contains(buffer[:n], []byte(*word)) && s.only.CompareAndSwap(word, nil) {
				dead.Store(true)
			}
			for s.silent.Load() || dead.Load() {
				if t.Context().Err() != nil {
					return
				}
				time.Sleep(50 * time.Millisecond)
			}
			if err != nil {
				to.Close()
				return
			}
			if _, err := to.Write(buffer[:n]); err != nil {
				return
			}
		}
	}
	go func() {
		for {
			from, err := listener.Accept()
			if err != nil {
				return
			}
			to, err := net.Dial("tcp", target)
			if err != nil {
				from.Close()
				continue
			}
			var dead atomic.Bool
			go pass(to, from, &dead, new(atomic.Int64))
			go pass(from, to, &dead, &s.slow)
		}
	}()
	return s
}

// silenceable puts a silencer between a site and its database.
func (s *site) silenceable() *silencer {
	s.t.Helper()
	database, err := url.Parse(s.database)
	if err != nil {
		s.t.Fatal(err)
	}
	between := newSilencer(s.t, database.Host)
	database.Host = between.address
	// Settings of the pool belong into the address, and mustn't confuse anybody.
	query := database.Query()
	query.Set("pool_max_conns", "3")
	database.RawQuery = query.Encode()
	s.database = database.String()
	return between
}

// One connection dies without a word while a loop waits for its answer; all
// others are fine, so nothing else notices.
func TestOneDeadConnectionDoesntStopALoop(t *testing.T) {
	for _, query := range []string{"name: ClaimOldest", "name: LoseSilentSessions", "name: JobsWithWorkers", "name: DueEvents"} {
		t.Run(query, func(t *testing.T) {
			s := newSiteOnSharedPostgres(t)
			between := s.silenceable()
			between.only.Store(&query)
			p := s.serve(freeAddress(t))
			eventually(t, inTheEnd, "ready", p.ready)
			hello(t, p.address, session, "echo")
			// One attempt that never starts, for the timers; then one that is done.
			job := enqueue(t, p.address, "echo", "a")
			began := time.Now()
			attempt := 0
			for attempt < 2 {
				var given worker.Given
				// A dead hand-out holds the session until Postgres gives it up. Who asks meanwhile
				// is told to come again, and does, as every worker.
				status, err := post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{{Job: job.Id, Attempt: 1}}}, &given)
				if err != nil && status != http.StatusServiceUnavailable {
					t.Fatal(err)
				}
				if len(given.Jobs) > 0 {
					attempt = given.Jobs[0].Attempt
				}
				if time.Since(began) > inTheEnd { // the network would notice after a quarter of an hour
					t.Fatalf("after %s only attempt %d was given out", time.Since(began), attempt)
				}
			}
			if _, err := post(t.Context(), p.address, "/v1/worker/finish", workerKey, worker.Finish{Session: session, Job: job.Id, Attempt: 2, Outcome: worker.Done}, nil); err != nil {
				t.Fatal(err)
			}
			eventually(t, inTheEnd, "the project hears the end", func() bool {
				told := s.project.of(job.Id)
				return len(told) > 0 && told[len(told)-1].To == client.Done
			})
			if between.only.Load() != nil {
				t.Error("no connection died: the server doesn't ask this any more")
			}
		})
	}
}

// After a long outage a worker may have thousands of marks to tell of. If they
// didn't get through in time, nor would its signs of life.
func TestAReportOfThousandsOfMarksGetsThrough(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	// With the race detector on a busy machine, a report this large may take longer
	// than the other tests let a worker be silent, or a job run.
	s.configure("lost_after: 2s", "lost_after: 5m")
	s.configure("run: 30s", "run: 5m")
	between := s.silenceable()
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	hello(t, p.address, session, "echo")
	job := enqueue(t, p.address, "echo", "a")
	var given worker.Given
	if _, err := post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{}}, &given); err != nil || len(given.Jobs) != 1 {
		t.Fatalf("asked and got %+v, %v", given, err)
	}
	if _, err := post(t.Context(), p.address, "/v1/worker/started", workerKey, worker.Started{Session: session, Job: job.Id, Attempt: 1}, nil); err != nil {
		t.Fatal(err)
	}
	// A statement for each mark would take 20 seconds on this line.
	between.slow.Store(int64(10 * time.Millisecond))
	const count = 2000
	marks := make([]worker.Mark, count)
	for i := range marks {
		marks[i] = worker.Mark{Number: i + 1, Doing: "counting", Done: float64(i + 1), Total: count}
	}
	report := worker.Report{Session: session, Attempts: []worker.AttemptReport{{Job: job.Id, Attempt: 1, Marks: marks}}}
	for range 2 { // the second time as if the first answer had been lost
		// Like a worker, it asks again when the server is too busy. A report that never
		// fits into the time of one step wouldn't get through that way either.
		eventually(t, inTheEnd, "the report gets through", func() bool {
			var verdicts worker.Verdicts
			status, err := post(t.Context(), p.address, "/v1/worker/report", workerKey, report, &verdicts)
			if status == http.StatusServiceUnavailable {
				return false
			}
			if err != nil || verdicts.Attempts[0].Verdict != worker.GoOn {
				t.Fatalf("%+v, %v", verdicts, err)
			}
			return true
		})
	}
	var saved, last, order int
	err := storetest.Open(t, s.database).QueryRow(t.Context(), `
		SELECT count(*), max((data->>'number')::int), count(*) FILTER (WHERE at_place <> (data->>'number')::int)
		FROM (SELECT data, row_number() OVER (ORDER BY id) AS at_place FROM job_event WHERE kind = 'progress') AS marks`).Scan(&saved, &last, &order)
	if err != nil || saved != count || last != count || order != 0 {
		t.Errorf("%d marks saved up to number %d, %d out of order, %v", saved, last, order, err)
	}
	if _, body := p.get("/v1/jobs/"+job.Id, clientKey); !strings.Contains(body, `"done":2000`) {
		t.Errorf("the job says %s", body)
	}
}

func TestADatabaseThatFallsSilentHoldsNobodyUp(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	between := s.silenceable()

	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	enqueue(t, p.address, "echo", "before")

	between.silent.Store(true)
	began := time.Now()
	var calls sync.WaitGroup
	for i := range 6 {
		calls.Go(func() {
			message := client.NewJob{Kind: "echo", Key: strconv.Itoa(i), Holder: "h", Input: json.RawMessage(`{}`)}
			if status, err := post(t.Context(), p.address, "/v1/jobs", clientKey, message, nil); status != http.StatusServiceUnavailable {
				t.Errorf("a call was answered %d, %v", status, err)
			}
		})
	}
	eventually(t, 5*time.Second, "readyz says no", func() bool {
		status, body := p.get("/readyz", clientKey)
		return status == http.StatusServiceUnavailable && strings.Contains(body, `"database":{"ok":false`)
	})
	calls.Wait()
	if took := time.Since(began); took > 15*time.Second {
		t.Errorf("the last call was held up for %s", took)
	}
	if took := p.stop(); took > 15*time.Second {
		t.Errorf("stopping took %s", took)
	}
}

func TestTheSpareTakesOverAndRunningJobsGoOn(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	s.configure("lost_after: 2s", "lost_after: 5m") // this worker gives no signs of life
	s.configure("run: 30s", "run: 5m")
	active := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "the first is ready", active.ready)
	spare := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "the spare says that it is one", func() bool {
		status, body := spare.get("/readyz", clientKey)
		return status == http.StatusServiceUnavailable && strings.Contains(body, "another copy is active") && strings.Contains(body, `"database":{"ok":true`)
	})
	if status, err := post(t.Context(), spare.address, "/v1/worker/hello", workerKey, worker.Hello{Session: session, Pools: []string{"echo"}, Slots: 1}, nil); status != http.StatusServiceUnavailable {
		t.Errorf("a spare took a call: %d, %v", status, err)
	}

	hello(t, active.address, session, "echo")
	job := enqueue(t, active.address, "echo", "a")
	var given worker.Given
	if _, err := post(t.Context(), active.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{}}, &given); err != nil || len(given.Jobs) != 1 {
		t.Fatalf("%+v, %v", given, err)
	}
	if _, err := post(t.Context(), active.address, "/v1/worker/started", workerKey, worker.Started{Session: session, Job: job.Id, Attempt: 1}, nil); err != nil {
		t.Fatal(err)
	}

	active.kill()
	eventually(t, 5*time.Second, "the spare is active", spare.ready)
	finish := worker.Finish{Session: session, Job: job.Id, Attempt: 1, Outcome: worker.Done}
	if _, err := post(t.Context(), spare.address, "/v1/worker/finish", workerKey, finish, nil); err != nil {
		t.Errorf("the job's end wasn't taken by the new active copy: %v", err)
	}
	eventually(t, inTheEnd, "the project hears of it", func() bool {
		told := s.project.of(job.Id)
		return len(told) > 0 && told[len(told)-1].To == client.Done
	})
}

func TestEventsAreRepeatedInOrderUntilTheyArrive(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	s.project.refuse = 4
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	job := enqueue(t, p.address, "echo", "a")
	release := client.Release{Holder: "h-a"}
	if _, err := post(t.Context(), p.address, "/v1/jobs/"+job.Id+"/release", clientKey, release, nil); err != nil {
		t.Fatal(err)
	}
	eventually(t, inTheEnd, "both events arrive", func() bool { return len(s.project.of(job.Id)) == 2 })
	if told := s.project.of(job.Id); told[0].Sequence != 1 || told[1].To != client.Cancelled {
		t.Errorf("told %+v", told)
	}
}

// ledger is what the workers of the kill test saw, to hold against what Jobline
// says happened.
type ledger struct {
	mu       sync.Mutex
	accepted map[string][]int // attempts whose end was taken as done, by job
	began    map[string]int   // how often the work of an attempt began
	refused  int
	// oneSilence makes the next worker that begins a job fall silent for long.
	oneSilence atomic.Bool
}

func (l *ledger) begin(job worker.GivenJob) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.began[fmt.Sprintf("%s/%d", job.Job, job.Attempt)]++
}

func (l *ledger) end(job worker.GivenJob, err error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err == nil {
		l.accepted[job.Job] = append(l.accepted[job.Job], job.Attempt)
	} else {
		l.refused++
	}
}

// chaosWorker runs jobs, one at a time, and is not to be relied on: now and then
// it dies in the middle of a job, or falls silent and comes back too late.
type chaosWorker struct {
	address func() string
	pool    string
	ledger  *ledger
	deaths  *atomic.Int32
	silent  *atomic.Int32
	repeats *atomic.Int32
}

// call makes a call until it is answered. Now and then the answer gets lost, so
// that the call is made once more.
func (w *chaosWorker) call(ctx context.Context, path string, message, into any) error {
	if rand.IntN(12) == 0 {
		w.repeats.Add(1)
		if err := insist(ctx, w.address, "/v1/worker/"+path, workerKey, message, nil); ctx.Err() != nil {
			return err
		}
	}
	return insist(ctx, w.address, "/v1/worker/"+path, workerKey, message, into)
}

// live is one life of the worker: a session, until it dies or asks is over. Every
// call it has begun by then still gets its answer.
func (w *chaosWorker) live(ctx, asks context.Context) {
	session := fmt.Sprintf("session-%016x", rand.Uint64())
	if w.call(ctx, "hello", worker.Hello{Session: session, Pools: []string{w.pool}, Slots: 1}, nil) != nil {
		return
	}
	var held atomic.Pointer[worker.GivenJob]
	var quiet atomic.Bool
	alive, die := context.WithCancel(ctx)
	defer die()
	go func() {
		for alive.Err() == nil {
			report := worker.Report{Session: session, Attempts: []worker.AttemptReport{}}
			if job := held.Load(); job != nil {
				report.Attempts = append(report.Attempts, worker.AttemptReport{Job: job.Job, Attempt: job.Attempt, Marks: []worker.Mark{}})
			}
			if !quiet.Load() {
				_, _ = post(alive, w.address(), "/v1/worker/report", workerKey, report, nil)
			}
			time.Sleep(200 * time.Millisecond)
		}
	}()

	for asks.Err() == nil {
		var given worker.Given
		if w.call(asks, "ask", worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{}}, &given) != nil {
			return
		}
		for _, job := range given.Jobs {
			var verdict worker.AttemptVerdict
			if w.call(ctx, "started", worker.Started{Session: session, Job: job.Job, Attempt: job.Attempt}, &verdict) != nil {
				return
			}
			if verdict.Verdict != worker.GoOn {
				continue
			}
			held.Store(&job)
			w.ledger.begin(job)
			time.Sleep(rand.N(30 * time.Millisecond))
			fate, silence := rand.IntN(25), 2500*time.Millisecond+rand.N(1500*time.Millisecond)
			if w.ledger.oneSilence.CompareAndSwap(true, false) {
				fate, silence = 1, 6*time.Second // three times as long as a worker may be silent
			}
			switch fate {
			case 0:
				w.deaths.Add(1)
				return
			case 1:
				w.silent.Add(1)
				quiet.Store(true)
				time.Sleep(silence)
			}
			result := json.RawMessage(fmt.Sprintf(`{"attempt":%d}`, job.Attempt))
			w.ledger.end(job, w.call(ctx, "finish", worker.Finish{
				Session: session, Job: job.Job, Attempt: job.Attempt, Outcome: worker.Done, Result: &result,
			}, nil))
			held.Store(nil)
			quiet.Store(false)
		}
	}
}

// Two copies of the server are killed at random, again and again, or lose the
// lock while they go on working, while jobs are asked for, run by unreliable
// workers, and told about. At the end every job is done exactly once, and the
// project knows it.
func TestKillingAtRandomLosesNothingAndRunsNothingTwice(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	addresses := []string{freeAddress(t), freeAddress(t)}
	var turn atomic.Int64
	var copies atomic.Int64
	copies.Store(2)
	address := func() string { return addresses[turn.Add(1)%copies.Load()] }
	// All of this takes a minute, and on a busy machine with the race detector over
	// ten. It has as long as go test allows, but for the time to say what is missing.
	limit := 30 * time.Minute
	if deadline, ok := t.Deadline(); ok {
		limit = min(limit, time.Until(deadline)-time.Minute)
	}
	ctx, cancel := context.WithTimeout(t.Context(), limit)
	defer cancel()

	db := storetest.Open(t, s.database)
	var kills, cuts atomic.Int32
	// The active copy loses the lock but not its life. Until it notices, it and the
	// spare are both at work.
	chaos, calm := context.WithCancel(ctx)
	defer calm()
	cutLock := func() {
		if chaos.Err() != nil {
			return // the last copy shall live in peace
		}
		tag, err := db.Exec(ctx, `SELECT pg_terminate_backend(pid) FROM pg_stat_activity
			WHERE application_name = 'jobline-leader' AND datname = current_database()`)
		if err == nil && tag.RowsAffected() > 0 {
			cuts.Add(1)
		}
	}
	var servers sync.WaitGroup
	for _, at := range addresses {
		servers.Go(func() {
			for chaos.Err() == nil {
				p := s.serve(at)
				if rand.IntN(4) > 0 {
					// Mostly it dies at work, and not while it still starts, which on a busy
					// machine takes longer than such a life.
					for chaos.Err() == nil && !p.answers() {
						time.Sleep(20 * time.Millisecond)
					}
				}
				life := 500*time.Millisecond + rand.N(2*time.Second)
				if rand.IntN(3) == 0 {
					life = 5 * time.Second // long enough to find workers silent
				}
				if rand.IntN(3) == 0 {
					time.AfterFunc(life/2, cutLock)
				}
				select {
				case <-time.After(life):
					kills.Add(1)
				case <-chaos.Done():
				}
				p.kill()
			}
		})
	}

	const callers, each = 4, 40
	var asking sync.WaitGroup
	var ids sync.Map
	for c := range callers {
		asking.Go(func() {
			for i := range each {
				key := fmt.Sprintf("c%d-%d", c, i)
				kind := []string{"echo", "render"}[i%2]
				message := client.NewJob{Kind: kind, Key: key, Holder: "h-" + key, Input: json.RawMessage(`{}`), FairnessKey: new(strconv.Itoa(c))}
				var job client.Job
				if err := insist(ctx, address, "/v1/jobs", clientKey, message, &job); err != nil {
					t.Errorf("enqueue %s: %v", key, err)
					return
				}
				ids.Store(key, job.Id)
				time.Sleep(rand.N(60 * time.Millisecond))
			}
		})
	}
	book := &ledger{accepted: make(map[string][]int), began: make(map[string]int)}
	var deaths, silent, repeats atomic.Int32
	asks, stopAsking := context.WithCancel(ctx)
	defer stopAsking()
	var working sync.WaitGroup
	for i := range 10 {
		w := &chaosWorker{address: address, pool: []string{"echo", "slow"}[i%2], ledger: book, deaths: &deaths, silent: &silent, repeats: &repeats}
		working.Go(func() {
			for asks.Err() == nil {
				w.live(ctx, asks)
			}
		})
	}

	asking.Wait()
	// The killing goes on until most is done; then one copy may finish the rest.
	time.Sleep(8 * time.Second)
	calm()
	servers.Wait()
	last := s.serve(addresses[0])
	copies.Store(1)
	eventually(t, inTheEnd, "the last copy is ready", last.ready)
	// This copy lives long enough to find a silent worker lost, for sure.
	book.oneSilence.Store(true)
	for i := range 3 {
		key := fmt.Sprintf("last%d", i)
		message := client.NewJob{Kind: "echo", Key: key, Holder: "h-" + key, Input: json.RawMessage(`{"say":"hi"}`)}
		var job client.Job
		if err := insist(ctx, address, "/v1/jobs", clientKey, message, &job); err != nil {
			t.Fatal(err)
		}
		ids.Store(key, job.Id)
	}

	total := 0
	ids.Range(func(key, id any) bool {
		total++
		eventually(t, inTheEnd, fmt.Sprintf("the project hears the end of %v", key), func() bool {
			told := s.project.of(id.(string)) //nolint:errcheck,forcetypeassert // only strings were stored
			return len(told) > 0 && told[len(told)-1].To == client.Done
		})
		return true
	})
	stopAsking()
	working.Wait()
	if total != callers*each+3 {
		t.Fatalf("%d of %d jobs were asked for", total, callers*each+3)
	}

	attempts := 0
	ids.Range(func(_, id any) bool {
		attempts += checkJob(t, last, s.project, book, id.(string)) //nolint:errcheck,forcetypeassert // only strings were stored
		return true
	})
	for attempt, times := range book.began {
		if times != 1 {
			t.Errorf("the work of %s began %d times", attempt, times)
		}
	}
	t.Logf("%d jobs in %d attempts; %d kills of a server and %d cut locks; %d deaths and %d long silences of workers; %d calls and %d events repeated; %d late ends refused",
		total, attempts, kills.Load(), cuts.Load(), deaths.Load(), silent.Load(), repeats.Load(), s.project.repeats, book.refused)
	if kills.Load() < 5 || cuts.Load() == 0 || deaths.Load() == 0 || silent.Load() == 0 || repeats.Load() < 10 || book.refused == 0 || attempts == total {
		t.Error("too little went wrong for this test to prove anything")
	}
}

// checkJob holds one job against the ledger and what the project was told, and
// returns its number of attempts.
func checkJob(t *testing.T, p *server, project *project, book *ledger, id string) int {
	t.Helper()
	status, body := p.get("/v1/jobs/"+id, clientKey)
	var job client.Job
	if err := json.Unmarshal([]byte(body), &job); err != nil || status != http.StatusOK {
		t.Fatalf("%d %s", status, body)
	}
	for i, attempt := range job.Attempts {
		if attempt.EndedAt == nil {
			t.Errorf("%s: attempt %d never ended", id, attempt.Number)
			continue
		}
		if i+1 < len(job.Attempts) && job.Attempts[i+1].GivenAt.Before(*attempt.EndedAt) {
			t.Errorf("%s: attempt %d was given out before attempt %d was over", id, attempt.Number+1, attempt.Number)
		}
	}
	last := job.Attempts[len(job.Attempts)-1]
	// An end that was taken while its answer got lost is repeated until answered,
	// so the ledger knows exactly one, and it is the one that counts.
	if accepted := book.accepted[id]; len(accepted) != 1 || accepted[0] != last.Number {
		t.Errorf("%s: the ends of attempts %v were taken, the last attempt is %d", id, accepted, last.Number)
	}

	done := 0
	for i, told := range project.of(id) {
		if told.Sequence != i+1 {
			t.Errorf("%s: event %d of the project has the sequence %d", id, i+1, told.Sequence)
		}
		if told.To == client.Done {
			done++
			if want := fmt.Sprintf(`{"attempt":%d}`, last.Number); string(*told.Result) != want {
				t.Errorf("%s: the project was told the result %s, not %s", id, *told.Result, want)
			}
		}
	}
	if done != 1 {
		t.Errorf("%s: the project was told %d times that it is done", id, done)
	}
	return len(job.Attempts)
}
