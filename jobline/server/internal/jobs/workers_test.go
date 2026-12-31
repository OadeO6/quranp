package jobs_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
)

// hand is a worker as the server sees it: a name and a session.
type hand struct {
	b       *bench
	name    string
	session string
	pools   []string
	build   string
	// largest is the largest job it takes; nil takes any.
	largest *float64
}

func (b *bench) worker(name string, pools ...string) *hand {
	b.t.Helper()
	h := &hand{b: b, name: name, session: "session-of-" + name + "-0001", pools: pools}
	h.hello()
	return h
}

func (h *hand) hello() {
	h.b.t.Helper()
	hello := worker.Hello{Session: h.session, Pools: h.pools, Slots: 10, MaxSize: h.largest}
	if h.build != "" {
		hello.Build = &h.build
	}
	if _, err := insistOn(func() (worker.Welcome, error) { return h.b.Hello(h.b.t.Context(), h.name, hello) }); err != nil {
		h.b.t.Fatal(err)
	}
}

// workerFor is a worker that takes jobs up to a size.
func (b *bench) workerFor(name string, largest float64, pools ...string) *hand {
	b.t.Helper()
	h := &hand{b: b, name: name, session: "session-of-" + name + "-0001", pools: pools, largest: &largest}
	h.hello()
	return h
}

// take asks for work the way the HTTP side and the dispatcher do together.
func (h *hand) take(free int, holding ...worker.AttemptRef) []worker.GivenJob {
	h.b.t.Helper()
	given, err := insistOn(func() ([]worker.GivenJob, error) {
		session, err := h.b.Asking(h.b.t.Context(), h.name, h.session)
		if err != nil {
			return nil, err
		}
		asking := []jobs.Slots{{Session: *session, Free: free, Holding: holding}}
		// What an ask before was given without hearing of it is among these.
		missed, err := h.b.Missed(h.b.t.Context(), asking)
		if given := missed[session.ID]; err != nil || len(given) > 0 {
			return given, err
		}
		for _, pool := range h.pools {
			handout, err := h.b.HandOut(h.b.t.Context(), pool, asking)
			if given := handout[session.ID]; err != nil || len(given) > 0 {
				return given, err
			}
		}
		return nil, nil
	})
	if err != nil {
		h.b.t.Fatal(err)
	}
	return given
}

func (h *hand) takeOne() worker.GivenJob {
	h.b.t.Helper()
	given := h.take(1)
	if len(given) != 1 {
		h.b.t.Fatalf("%s got %d jobs, not one", h.name, len(given))
	}
	return given[0]
}

func (h *hand) start(job worker.GivenJob) worker.Verdict {
	h.b.t.Helper()
	answer, err := insistOn(func() (worker.AttemptVerdict, error) {
		return h.b.Started(h.b.t.Context(), h.name, worker.Started{Session: h.session, Job: job.Job, Attempt: job.Attempt})
	})
	if err != nil {
		h.b.t.Fatal(err)
	}
	return answer.Verdict
}

func (h *hand) report(job worker.GivenJob, marks ...worker.Mark) worker.Verdict {
	h.b.t.Helper()
	answer, err := insistOn(func() (worker.Verdicts, error) {
		return h.b.Report(h.b.t.Context(), h.name, worker.Report{
			Session: h.session, Attempts: []worker.AttemptReport{{Job: job.Job, Attempt: job.Attempt, Marks: marks}},
		})
	})
	if err != nil {
		h.b.t.Fatal(err)
	}
	return answer.Attempts[0].Verdict
}

func (h *hand) finish(job worker.GivenJob, outcome worker.FinishOutcome) error {
	call := worker.Finish{Session: h.session, Job: job.Job, Attempt: job.Attempt, Outcome: outcome}
	switch outcome {
	case worker.Done:
		call.Result = new(json.RawMessage(fmt.Sprintf(`{"by": %q, "attempt": %d}`, h.name, job.Attempt)))
	case worker.Failed:
		call.Failure = &common.Failure{Reason: "broken", Message: new("in two")}
	case worker.Stopped:
	}
	return insist(func() error { return h.b.Finish(h.b.t.Context(), h.name, call) })
}

func (h *hand) mustFinish(job worker.GivenJob, outcome worker.FinishOutcome) {
	h.b.t.Helper()
	if err := h.finish(job, outcome); err != nil {
		h.b.t.Fatal(err)
	}
}

// pass lets time go by, second by second, with the timers at work and the given
// workers giving signs of life.
func (b *bench) pass(d time.Duration, alive ...*hand) {
	b.t.Helper()
	// A long time passes in larger steps, still short enough for the timers to have
	// listened all along.
	step := time.Second
	if d > 30*time.Second {
		step = 4 * time.Second
	}
	for ; d > 0; d -= step {
		step = min(step, d)
		b.clock.Advance(step)
		for _, h := range alive {
			if _, err := insistOn(func() (worker.Verdicts, error) {
				return b.Report(b.t.Context(), h.name, worker.Report{Session: h.session})
			}); err != nil {
				b.t.Fatal(err)
			}
		}
		if err := insist(func() error { return b.timers.Sweep(b.t.Context()) }); err != nil {
			b.t.Fatal(err)
		}
	}
}

func TestAJobRunsAndItsHoldersHearEachStep(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	given := h.takeOne()
	if given.Job != job.Id || given.Attempt != 1 || string(given.Input) != `{"n": 9007199254740993}` {
		t.Errorf("given %+v", given)
	}
	if got := h.start(given); got != worker.GoOn {
		t.Errorf("started: %s", got)
	}
	h.mustFinish(given, worker.Done)

	done := b.get(job.Id)
	if done.State != client.Done || string(*done.Result) != `{"by": "w", "attempt": 1}` || done.Times.FinishedAt == nil {
		t.Errorf("got %+v", done)
	}
	if len(done.Attempts) != 1 || done.Attempts[0].State != "done" || done.Attempts[0].Worker != "w" {
		t.Errorf("attempts %+v", done.Attempts)
	}
	var steps []client.JobState
	for i, told := range b.told() {
		steps = append(steps, told.To)
		if told.Sequence != i+1 {
			t.Errorf("event %d has the sequence %d", i, told.Sequence)
		}
	}
	if want := []client.JobState{client.Waiting, client.Given, client.Running, client.Done}; !slices.Equal(steps, want) {
		t.Errorf("told %v, want %v", steps, want)
	}
	if last := b.lastTold(); last.Result == nil || string(*last.Result) != `{"by":"w","attempt":1}` {
		t.Errorf("the result wasn't told: %+v", last)
	}
}

// Many workers ask at the same moment, again and again: each job goes to
// exactly one live attempt.
func TestManyWorkersNeverGetTheSameJob(t *testing.T) {
	for _, pool := range []string{"echo", "slow"} {
		t.Run(pool, func(t *testing.T) {
			b := newBench(t)
			const workers, count = 12, 120
			kind := map[string]string{"echo": "echo", "slow": "render"}[pool]
			for i := range count {
				wanted := ask(kind, fmt.Sprintf("k%d", i), "h")
				wanted.Pool, wanted.FairnessKey = &pool, new(fmt.Sprintf("user%d", i%7))
				b.enqueue(wanted)
			}
			hands := make([]*hand, workers)
			for i := range hands {
				hands[i] = b.worker(fmt.Sprintf("w%d", i), pool)
			}
			var (
				wait sync.WaitGroup
				mu   sync.Mutex
				got  = make(map[string][]string)
			)
			start := make(chan struct{})
			for _, h := range hands {
				wait.Go(func() {
					<-start
					for idle := 0; idle < 3; {
						given := h.take(3)
						if len(given) == 0 {
							idle++
							continue
						}
						for _, job := range given {
							if h.start(job) != worker.GoOn {
								t.Errorf("%s can't start %s", h.name, job.Job)
							}
							mu.Lock()
							got[job.Job] = append(got[job.Job], h.name)
							mu.Unlock()
							h.mustFinish(job, worker.Done)
						}
					}
				})
			}
			close(start)
			wait.Wait()
			if len(got) != count {
				t.Errorf("%d of %d jobs ran", len(got), count)
			}
			for job, names := range got {
				if len(names) != 1 {
					t.Errorf("job %s went to %v", job, names)
				}
			}
		})
	}
}

// Fencing: a worker that was only slow comes back after its attempt was declared
// lost, before and after somebody else has the job.
func TestALostAttemptCantStartReportOrFinish(t *testing.T) {
	refused := func(t *testing.T, slow *hand, old worker.GivenJob) {
		t.Helper()
		if got := slow.report(old, worker.Mark{Number: 1, Doing: "x", Done: 1, Total: 2}); got != worker.Over {
			t.Errorf("its report was answered %s", got)
		}
		if got := slow.start(old); got != worker.Over {
			t.Errorf("its start was answered %s", got)
		}
		if err := slow.finish(old, worker.Done); !errors.Is(err, jobs.ErrAttemptOver) {
			t.Errorf("its finish was answered %v", err)
		}
	}
	b := newBench(t)
	slow, quick := b.worker("slow", "echo"), b.worker("quick", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h"))
	old := slow.takeOne()
	slow.start(old)

	b.pass(29*time.Second, quick)
	if got := b.get(job.Id); got.State != client.Running {
		t.Fatalf("a second before the limit it is %s", got.State)
	}
	if given := quick.take(1); len(given) != 0 {
		t.Fatal("the job was given to another worker while its own was still trusted")
	}
	b.pass(time.Second, quick)
	if got := b.get(job.Id); got.State != client.Waiting || got.Attempts[0].State != "lost" || got.Attempts[0].Failure.Reason != "lost" {
		t.Fatalf("after 30 seconds of silence: %+v", got)
	}
	refused(t, slow, old)

	next := quick.takeOne()
	if next.Attempt != 2 {
		t.Errorf("the next attempt has the number %d", next.Attempt)
	}
	quick.start(next)
	refused(t, slow, old)
	if got := b.get(job.Id); got.State != client.Running || got.Progress != nil {
		t.Errorf("the slow worker changed the new attempt: %+v", got)
	}

	quick.mustFinish(next, worker.Done)
	refused(t, slow, old)
	if got := b.get(job.Id); string(*got.Result) != `{"by": "quick", "attempt": 2}` {
		t.Errorf("the wrong result counts: %s", *got.Result)
	}
	// It lost its attempt, not its place: it can work again.
	b.enqueue(ask("echo", "b", "h"))
	slow.mustFinish(slow.takeOne(), worker.Done)
}

// The same worker, in the same session, loses a job and then gets it again: only
// the attempt's number tells its old calls from its new ones.
func TestAWorkersOwnOldAttemptIsOverToo(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h"))
	old := h.takeOne()
	h.start(old)
	b.pass(30 * time.Second)
	next := h.takeOne()
	if next.Job != old.Job || next.Attempt != 2 {
		t.Fatalf("got %+v", next)
	}
	if got := h.start(old); got != worker.Over {
		t.Errorf("starting the old attempt was answered %s", got)
	}
	h.start(next)
	if got := h.report(old, worker.Mark{Number: 1, Doing: "x", Done: 1, Total: 2}); got != worker.Over {
		t.Errorf("reporting the old attempt was answered %s", got)
	}
	if err := h.finish(old, worker.Done); !errors.Is(err, jobs.ErrAttemptOver) {
		t.Errorf("finishing the old attempt was answered %v", err)
	}
	if got := b.get(job.Id); got.State != client.Running || got.Progress != nil {
		t.Errorf("the old attempt changed the new one: %+v", got)
	}
	h.mustFinish(next, worker.Done)
}

// A worker is only silent if somebody listened.
func TestNoWorkerIsLostWhileNobodyListened(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	wanted := ask("render", "a", "h")
	wanted.Pool = new("slow")
	job, _ := b.enqueue(wanted)
	h.start(h.takeOne())
	still := func(when string) {
		t.Helper()
		if got := b.get(job.Id); got.State != client.Running {
			t.Fatalf("%s the job is %s", when, got.State)
		}
	}
	// Another copy becomes active, long after the last sign of life.
	b.clock.Advance(20 * time.Second)
	b.timers = b.NewTimers()
	b.pass(29 * time.Second)
	still("29 seconds after the start")
	// This one stands still for a while, as a stopped process does.
	b.clock.Advance(20 * time.Second)
	b.pass(29 * time.Second)
	still("29 seconds after it woke up")
	b.pass(2 * time.Second)
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Errorf("after 30 seconds of silence it is %s", got.State)
	}
}

func TestAWorkerThatComesBackAtTheLastMomentKeepsItsJob(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h"))
	given := h.takeOne()
	h.start(given)
	// The timers saw it lost, and it reports before they come to its job.
	if _, err := b.db.Exec(t.Context(), "UPDATE worker_session SET state = 'lost'"); err != nil {
		t.Fatal(err)
	}
	h.report(given)
	if err := jobs.LoseWithoutWorker(b.Service, t.Context(), job.Id); err != nil {
		t.Fatal(err)
	}
	if got := b.get(job.Id); got.State != client.Running {
		t.Errorf("it is %s", got.State)
	}
	h.mustFinish(given, worker.Done)
}

// The two changes meet at the same job at the same moment. One of them has to
// see what the other did.
func TestChangesOfOneJobDontOverwriteEachOther(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	at := func(do ...func()) {
		var together sync.WaitGroup
		for _, one := range do {
			together.Go(one)
		}
		together.Wait()
	}
	for i := range 60 {
		job, _ := b.enqueue(ask("echo", fmt.Sprintf("start%d", i), "h"))
		given := h.takeOne()
		b.pass(29*time.Second, h)
		b.clock.Advance(time.Second)
		var verdict worker.Verdict
		at(func() { verdict = h.start(given) }, func() {
			if err := b.timers.Sweep(t.Context()); err != nil {
				t.Error(err)
			}
		})
		got := b.get(job.Id)
		if started := got.State == client.Running; started != (verdict == worker.GoOn) {
			t.Fatalf("the worker was told %s, and the job is %s", verdict, got.State)
		}
		b.release(job.Id, "h")
		if verdict == worker.GoOn {
			h.mustFinish(given, worker.Stopped)
		}
	}
	for i := range 60 {
		job, _ := b.enqueue(ask("echo", fmt.Sprintf("mark%d", i), "h"))
		given := h.takeOne()
		h.start(given)
		at(
			func() { h.report(given, worker.Mark{Number: 1, Doing: "x", Done: 1, Total: 2}) },
			func() { b.release(job.Id, "h") },
		)
		if got := b.get(job.Id); !got.Stopping || got.Progress == nil {
			t.Fatalf("a release and a mark at once left %+v", got)
		}
		h.mustFinish(given, worker.Stopped)
	}
}

func TestAReportOfSeveralJobsSavesTheMarksOfEach(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	report := worker.Report{Session: h.session}
	want := make(map[string]float64)
	for i := range 3 {
		job, _ := b.enqueue(ask("echo", fmt.Sprintf("k%d", i), "h"))
		h.start(h.takeOne())
		var marks []worker.Mark
		for n := range i + 1 {
			marks = append(marks, worker.Mark{Number: n + 1, Doing: "x", Done: float64(10*i + n), Total: 100})
		}
		slices.Reverse(marks)
		report.Attempts = append(report.Attempts, worker.AttemptReport{Job: job.Id, Attempt: 1, Marks: marks})
		want[job.Id] = float64(10*i + i)
	}
	for range 2 {
		if _, err := b.Report(t.Context(), h.name, report); err != nil {
			t.Fatal(err)
		}
	}
	for id, done := range want {
		if got := b.get(id); got.Progress == nil || got.Progress.Done != done {
			t.Errorf("%s: %+v, and not %v done", id, got.Progress, done)
		}
	}
	var saved int
	if err := b.db.QueryRow(t.Context(), "SELECT count(*) FROM job_event WHERE kind = 'progress'").Scan(&saved); err != nil || saved != 6 {
		t.Errorf("%d marks saved, %v", saved, err)
	}
}

func TestAnotherWorkerCantTouchAnAttempt(t *testing.T) {
	b := newBench(t)
	owner, other := b.worker("owner", "echo"), b.worker("other", "echo")
	b.enqueue(ask("echo", "a", "h"))
	job := owner.takeOne()
	owner.start(job)
	if got := other.report(job); got != worker.Over {
		t.Errorf("report: %s", got)
	}
	if err := other.finish(job, worker.Done); !errors.Is(err, jobs.ErrAttemptOver) {
		t.Errorf("finish: %v", err)
	}
	// The same worker after a restart is another one, too.
	restarted := &hand{b: b, name: "owner", session: "session-of-owner-0002", pools: owner.pools}
	restarted.hello()
	if err := restarted.finish(job, worker.Done); !errors.Is(err, jobs.ErrAttemptOver) {
		t.Errorf("finish after a restart: %v", err)
	}
	owner.mustFinish(job, worker.Done)
}

func TestEveryCallCanBeRepeated(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h"))
	h.hello()
	first := h.takeOne()
	// The answer got lost: the worker doesn't know the attempt and asks again.
	again := h.takeOne()
	if again.Job != first.Job || again.Attempt != 1 {
		t.Errorf("asked again, got %+v", again)
	}
	if more := h.take(1, worker.AttemptRef{Job: first.Job, Attempt: 1}); len(more) != 0 {
		t.Errorf("an attempt it has was given again: %+v", more)
	}
	mark := worker.Mark{Number: 1, Doing: "x", Done: 1, Total: 2}
	for range 2 {
		if h.start(first) != worker.GoOn || h.report(first, mark) != worker.GoOn {
			t.Error("a repeat was refused")
		}
	}
	events := len(b.told())
	for range 2 {
		h.mustFinish(first, worker.Done)
	}
	h.mustFinish(first, worker.Failed) // the first one counts
	if got := b.get(job.Id); got.State != client.Done {
		t.Errorf("it is %s", got.State)
	}
	if got := len(b.told()) - events; got != 1 {
		t.Errorf("finishing three times told the holders %d times", got)
	}
	var progress int
	if err := b.db.QueryRow(t.Context(), "SELECT count(*) FROM job_event WHERE kind = 'progress'").Scan(&progress); err != nil {
		t.Fatal(err)
	}
	if progress != 1 {
		t.Errorf("one mark was stored %d times", progress)
	}
}

func TestAGivenJobThatNeverStartsIsGivenAgain(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h"))
	h.takeOne()
	b.pass(30*time.Second, h)
	if got := b.get(job.Id); got.State != client.Waiting || got.Attempts[0].Failure.Reason != "not_started" {
		t.Errorf("got %+v", got)
	}
}

func TestAJobOverItsTimeIsStoppedBeforeItRunsAgain(t *testing.T) {
	b := newBench(t)
	h, other := b.worker("w", "slow"), b.worker("other", "slow")
	wanted := ask("render", "a", "h")
	wanted.Pool = new("slow")
	job, _ := b.enqueue(wanted)
	given := h.takeOne()
	h.start(given)
	b.pass(10*time.Minute, h, other)
	if got := b.get(job.Id); got.State != client.Running || !got.Stopping {
		t.Fatalf("after its time: %+v", got)
	}
	if len(other.take(1)) != 0 {
		t.Fatal("it was given out again while its worker still had it")
	}
	if got := h.report(given); got != worker.Stop {
		t.Errorf("the worker was told %s", got)
	}
	b.pass(29*time.Second, h, other)
	if len(other.take(1)) != 0 {
		t.Fatal("it was given out again before the time to stop was over")
	}
	b.pass(time.Second, h, other)
	if got := b.get(job.Id); got.State != client.Waiting || got.Attempts[0].State != "lost" || got.Attempts[0].Failure.Reason != "time_limit" {
		t.Errorf("a worker that didn't stop: %+v", got)
	}
	second := other.takeOne()
	other.start(second)
	b.pass(10*time.Minute, h, other)
	other.mustFinish(second, worker.Stopped)
	if got := b.get(job.Id); got.State != client.Failed || got.Failure.Reason != "time_limit" || got.Attempts[1].State != "stuck" {
		t.Errorf("after the second time: %+v", got)
	}
}

func TestAWorkerThatSaysByeLosesItsJobsAtOnce(t *testing.T) {
	b := newBench(t)
	h, other := b.worker("w", "echo"), b.worker("other", "echo")
	b.enqueue(ask("echo", "a", "h"))
	h.start(h.takeOne())
	for range 2 {
		if err := b.Bye(t.Context(), h.name, worker.Bye{Session: h.session}); err != nil {
			t.Fatal(err)
		}
	}
	if got := other.takeOne(); got.Attempt != 2 {
		t.Errorf("got %+v", got)
	}
	_, err := b.Asking(t.Context(), h.name, h.session)
	if !errors.Is(err, jobs.ErrSessionOver) {
		t.Errorf("asking after bye: %v", err)
	}
	if _, err := b.Hello(t.Context(), h.name, worker.Hello{Session: h.session, Pools: h.pools, Slots: 1}); !errors.Is(err, jobs.ErrSessionOver) {
		t.Errorf("hello after bye: %v", err)
	}
}

func TestReleaseStopsARunningJobUnlessSomebodyWantsItAgain(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	given := h.takeOne()
	h.start(given)
	if got := b.release(job.Id, "h1"); got.State != client.Running || !got.Stopping {
		t.Fatalf("got %+v", got)
	}
	if h.report(given) != worker.Stop {
		t.Error("the worker wasn't asked to stop")
	}
	if wanted, made := b.enqueue(ask("echo", "a", "h2")); made || wanted.Id != job.Id || wanted.Stopping {
		t.Errorf("wanted again: %+v", wanted)
	}
	h.mustFinish(given, worker.Stopped) // it had stopped already
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Fatalf("the new holder lost its job: %+v", got)
	}
	second := h.takeOne()
	h.start(second)
	b.clock.Advance(time.Second)
	b.release(job.Id, "h2")
	h.mustFinish(second, worker.Done)
	if got := b.get(job.Id); got.State != client.Cancelled {
		t.Errorf("nobody needed it, but it is %s", got.State)
	}
	if told := b.lastTold(); !slices.Equal(told.Holders, []string{"h2"}) || told.Result != nil {
		t.Errorf("told %+v", told)
	}
}

// An ask is still open when its session says bye.
func TestASessionThatSaidByeGetsNothing(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	session, err := b.Asking(t.Context(), h.name, h.session)
	if err != nil {
		t.Fatal(err)
	}
	if err := b.Bye(t.Context(), h.name, worker.Bye{Session: h.session}); err != nil {
		t.Fatal(err)
	}
	b.enqueue(ask("echo", "a", "h"))
	handout, err := b.HandOut(t.Context(), "echo", []jobs.Slots{{Session: *session, Free: 1}})
	if err != nil || len(handout) != 0 {
		t.Errorf("got %+v, %v", handout, err)
	}
}

// The first holder's repeat comes late, when somebody else's job has the key.
func TestALateRepeatDoesntJoinSomebodyElsesJob(t *testing.T) {
	ends := map[string]func(b *bench, h *hand, job client.Job){
		"failed":   func(_ *bench, h *hand, _ client.Job) { h.mustFinish(h.takeOne(), worker.Failed) },
		"done":     func(_ *bench, h *hand, _ client.Job) { h.mustFinish(h.takeOne(), worker.Done) },
		"released": func(b *bench, _ *hand, job client.Job) { b.release(job.Id, "h1") },
	}
	for name, end := range ends {
		t.Run(name, func(t *testing.T) {
			b := newBench(t)
			h := b.worker("w", "echo")
			first, _ := b.enqueue(ask("mail", "a", "h1"))
			end(b, h, first)
			second, made := b.enqueue(ask("mail", "a", "h2"))
			if !made {
				t.Fatal("the second holder should get a job of its own")
			}
			if late, made := b.enqueue(ask("mail", "a", "h1")); made || late.Id != first.Id {
				t.Errorf("the late repeat got %s, not %s", late.Id, first.Id)
			}
			if got := b.get(second.Id); !slices.Equal(got.Holders, []string{"h2"}) {
				t.Errorf("the second job is held by %v", got.Holders)
			}
		})
	}
}

func TestAFailedJobNobodyHoldsIsntRerun(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	failed := fail(b, h, "a")
	for range 2 {
		if got := b.release(failed.Id, "h1"); len(got.Holders) != 0 || got.State != client.Failed {
			t.Errorf("after letting go: %+v", got)
		}
	}
	if again, made := b.enqueue(ask("echo", "a", "h1")); made || again.Id != failed.Id {
		t.Error("a holder that let go of a finished job was forgotten")
	}
	answer, err := b.RerunFailed(t.Context(), client.RerunMany{By: "ada", FailedUntil: b.clock.Now()})
	if err != nil || len(answer.Jobs) != 0 || !slices.Equal(answer.Left, []string{failed.Id}) {
		t.Errorf("got %+v, %v", answer, err)
	}
}

func TestAWaitingJobExpires(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	wanted := ask("echo", "a", "h")
	wanted.ExpiresAt = new(b.clock.Now().Add(10 * time.Second))
	job, _ := b.enqueue(wanted)
	b.clock.Advance(10 * time.Second)
	if len(h.take(1)) != 0 {
		t.Error("an expired job was given out before the timers saw it")
	}
	b.pass(time.Second, h)
	if got := b.get(job.Id); got.State != client.Cancelled || got.Failure.Reason != "expired" {
		t.Errorf("got %+v", got)
	}
}

func TestADoneJobIsReusedAndItsNewHolderHearsTheResult(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	h.mustFinish(h.takeOne(), worker.Done)
	before := len(b.told())

	reused, made := b.enqueue(ask("echo", "a", "h2"))
	if made || reused.Id != job.Id || reused.State != client.Done || reused.Result == nil {
		t.Errorf("got %+v", reused)
	}
	told := b.lastTold()
	if told.From != nil || told.To != client.Done || told.Result == nil || !slices.Equal(told.Holders, []string{"h2"}) {
		t.Errorf("told %+v", told)
	}
	b.enqueue(ask("echo", "a", "h2"))
	b.enqueue(ask("echo", "a", "h1"))
	if got := len(b.told()) - before; got != 1 {
		t.Errorf("repeats told %d more events", got-1)
	}

	first, _ := b.enqueue(ask("mail", "a", "h1"))
	h.mustFinish(h.takeOne(), worker.Done)
	if repeat, made := b.enqueue(ask("mail", "a", "h1")); made || repeat.Id != first.Id {
		t.Error("a repeat by its holder started a job of a kind that doesn't reuse")
	}
	if fresh, made := b.enqueue(ask("mail", "a", "h2")); !made || fresh.Id == first.Id {
		t.Error("a kind that doesn't reuse should make a new job")
	}
}

func fail(b *bench, h *hand, key string) client.Job {
	b.t.Helper()
	job, _ := b.enqueue(ask("echo", key, "h1"))
	h.mustFinish(h.takeOne(), worker.Failed)
	got := b.get(job.Id)
	if got.State != client.Failed || got.Failure.Reason != "broken" || *got.Failure.Message != "in two" {
		b.t.Fatalf("got %+v", got)
	}
	return got
}

func TestAFailedJobIsRerunOnceForEachFailure(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	failed := fail(b, h, "a")
	rerun := func() client.Job {
		t.Helper()
		job, err := b.Rerun(t.Context(), failed.Id, client.Rerun{By: "ada", FailedUntil: *failed.Times.FinishedAt})
		if err != nil {
			t.Fatal(err)
		}
		return job
	}
	if again, made := b.enqueue(ask("echo", "a", "h1")); made || again.State != client.Failed {
		t.Error("a repeat of the enqueue isn't a rerun")
	}
	b.clock.Advance(time.Minute)
	if got := rerun(); got.State != client.Waiting || len(got.Attempts) != 1 || !slices.Equal(got.Holders, []string{"h1"}) {
		t.Errorf("rerun: %+v", got)
	}
	if got := rerun(); got.State != client.Waiting || len(got.Attempts) != 1 {
		t.Errorf("rerun again: %+v", got)
	}
	second := h.takeOne()
	if second.Attempt != 2 {
		t.Errorf("attempt numbers must go on after a rerun, got %d", second.Attempt)
	}
	h.mustFinish(second, worker.Failed)
	if got := rerun(); got.State != client.Failed {
		t.Error("a late repeat reran a failure its caller never saw")
	}
}

func TestARerunLeavesTheKeyToAJobThatHasIt(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	failed := fail(b, h, "a")
	fresh, made := b.enqueue(ask("echo", "a", "h2"))
	if !made {
		t.Fatal("a key whose job failed starts afresh for a new holder")
	}
	got, err := b.Rerun(t.Context(), failed.Id, client.Rerun{By: "ada", FailedUntil: b.clock.Now()})
	if err != nil || got.State != client.Failed {
		t.Errorf("got %+v, %v", got, err)
	}
	if got := b.get(fresh.Id); got.State != client.Waiting {
		t.Errorf("the other job is %s", got.State)
	}
}

func TestRerunningManyEndsAlsoWhenSomeCantBeRerun(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	const count = 230
	for i := range count {
		fail(b, h, fmt.Sprintf("k%03d", i))
	}
	// The oldest hundred can't be rerun, and mustn't hide the others.
	for i := range 100 {
		b.enqueue(ask("echo", fmt.Sprintf("k%03d", i), "h2"))
	}
	call := client.RerunMany{By: "ada", FailedUntil: b.clock.Now(), Kind: new("echo")}
	var reran, left, calls int
	for more := true; more; calls++ {
		answer, err := b.RerunFailed(t.Context(), call)
		if err != nil {
			t.Fatal(err)
		}
		reran, left = reran+len(answer.Jobs), left+len(answer.Left)
		call.Cursor, more = answer.Next, answer.Next != nil
	}
	if reran != 130 || left != 100 || calls != 3 {
		t.Errorf("%d rerun and %d left in %d calls", reran, left, calls)
	}
}

func TestTheFailedListIsWholeAcrossPages(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	var want []string
	for i := range 7 {
		want = append(want, fail(b, h, fmt.Sprintf("k%d", i)).Id)
		if i%3 == 0 { // so that some failed at the same instant
			b.clock.Advance(time.Second)
		}
	}
	slices.Reverse(want)
	var got []string
	filter := client.ListFailedParams{Limit: new(2), Reason: new("broken")}
	for {
		page, err := b.Failed(t.Context(), filter)
		if err != nil {
			t.Fatal(err)
		}
		for _, job := range page.Jobs {
			got = append(got, job.Id)
		}
		if page.Next == nil {
			break
		}
		filter.Cursor = page.Next
	}
	if !slices.Equal(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
	if none, err := b.Failed(t.Context(), client.ListFailedParams{Reason: new("other")}); err != nil || len(none.Jobs) != 0 {
		t.Errorf("another reason: %+v, %v", none, err)
	}
}

func TestPlacedPoolsTakeTurnsAcrossRounds(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	put := func(key, turn string) {
		wanted := ask("render", key, "h")
		wanted.Pool, wanted.FairnessKey = new("slow"), &turn
		b.enqueue(wanted)
		b.clock.Advance(time.Millisecond)
	}
	for i := range 4 {
		put(fmt.Sprintf("many%d", i), "many")
	}
	keyOf := func(job worker.GivenJob) string { return b.get(job.Job).Key }
	var order []string
	order = append(order, keyOf(h.takeOne()))
	b.clock.Advance(time.Millisecond)
	put("one0", "one")
	put("one1", "one")
	for range 5 {
		order = append(order, keyOf(h.take(1, h.holding()...)[0]))
	}
	// "one" came after "many" had its first turn: one more for "many", then turns.
	want := []string{"many0", "many1", "one0", "many2", "one1", "many3"}
	if !slices.Equal(order, want) {
		t.Errorf("got %v, want %v", order, want)
	}
}

// A turn that came to nothing doesn't count: the key goes before those who came
// after it.
func TestATurnThatCameToNothingIsGivenBack(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	for _, turn := range []string{"first", "second", "third"} {
		wanted := ask("render", turn, "h")
		wanted.Pool, wanted.FairnessKey = new("slow"), &turn
		b.enqueue(wanted)
		b.clock.Advance(time.Millisecond)
	}
	next := func() (string, worker.GivenJob) {
		t.Helper()
		given := h.takeOne()
		b.clock.Advance(time.Millisecond)
		return b.get(given.Job).Key, given
	}
	_, given := next()
	h.start(given)
	h.mustFinish(given, worker.Stopped) // as when its worker is replaced
	key, given := next()
	if key != "first" {
		t.Errorf("after the first was handed back, %s was next", key)
	}
	h.mustFinish(given, worker.Failed) // a try that counts
	if key, _ := next(); key != "second" {
		t.Errorf("after the first had its turn, %s was next", key)
	}
}

// A session says bye in the middle of a hand-out. The job may go to it or not,
// but it mustn't stay with a session that is gone.
func TestByeWaitsForAHandOut(t *testing.T) {
	b := newBench(t)
	// On a slow machine one of the two may give up before the other has come so far. Then
	// it begins again, with another worker and another job.
	for try := 0; ; try++ {
		h := b.worker(fmt.Sprintf("w%d", try), "echo")
		job, _ := b.enqueue(ask("echo", fmt.Sprintf("k%d", try), "h"))
		if !b.byeDuringAHandOut(h) {
			t.Log("one of them gave up; again")
			b.release(job.Id, "h")
			continue
		}
		if got := b.get(job.Id); got.State != client.Waiting || len(got.Attempts) != 1 {
			t.Errorf("after the bye the job is %s with %d attempts", got.State, len(got.Attempts))
		}
		return
	}
}

// byeDuringAHandOut lets a worker say bye while a hand-out has seen that it is there and
// waits for a lock. It says whether both came so far, and then both have ended.
func (b *bench) byeDuringAHandOut(h *hand) bool {
	b.t.Helper()
	session, err := insistOn(func() (*store.WorkerSession, error) { return b.Asking(b.t.Context(), h.name, h.session) })
	if err != nil {
		b.t.Fatal(err)
	}
	hold, err := b.db.Begin(b.t.Context())
	if err != nil {
		b.t.Fatal(err)
	}
	defer hold.Rollback(context.WithoutCancel(b.t.Context())) //nolint:errcheck // done already when all goes well
	if err := insist(func() error {
		_, err := hold.Exec(b.t.Context(), "LOCK TABLE job_attempt IN ACCESS EXCLUSIVE MODE")
		return err
	}); err != nil {
		b.t.Fatal(err)
	}
	ended := make(chan error, 2)
	// blocked waits until so many wait for a lock, or one of them has given up.
	blocked := func(count int) bool {
		b.t.Helper()
		for waiting := 0; ; time.Sleep(time.Millisecond) {
			if err := b.db.QueryRow(b.t.Context(), "SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted AND pid IN (SELECT pid FROM pg_stat_activity WHERE datname = current_database())").Scan(&waiting); err != nil {
				b.t.Fatal(err)
			}
			if waiting >= count {
				return true
			}
			if len(ended) > 0 {
				return false
			}
		}
	}
	finish := func(count int) (gaveUp bool) {
		b.t.Helper()
		if err := hold.Rollback(b.t.Context()); err != nil {
			b.t.Fatal(err)
		}
		for range count {
			if err := <-ended; store.Unavailable(err) {
				gaveUp = true
			} else if err != nil {
				b.t.Fatal(err)
			}
		}
		return gaveUp
	}
	go func() {
		_, err := b.HandOut(b.t.Context(), "echo", []jobs.Slots{{Session: *session, Free: 1}})
		ended <- err
	}()
	if !blocked(1) {
		finish(1)
		return false
	}
	go func() { ended <- b.Bye(b.t.Context(), h.name, worker.Bye{Session: h.session}) }()
	both := blocked(2)
	return !finish(2) && both
}

// holding names every attempt the server thinks the worker has.
func (h *hand) holding() []worker.AttemptRef {
	h.b.t.Helper()
	rows, err := h.b.db.Query(h.b.t.Context(), "SELECT public_id, attempt FROM job_active WHERE state <> 'waiting'")
	if err != nil {
		h.b.t.Fatal(err)
	}
	defer rows.Close()
	var refs []worker.AttemptRef
	for rows.Next() {
		var ref worker.AttemptRef
		if err := rows.Scan(&ref.Job, &ref.Attempt); err != nil {
			h.b.t.Fatal(err)
		}
		refs = append(refs, ref)
	}
	if err := rows.Err(); err != nil {
		h.b.t.Fatal(err)
	}
	return refs
}

func TestTheConfigurationMustKnowTheActiveJobs(t *testing.T) {
	b := newBench(t)
	b.enqueue(ask("echo", "a", "h"))
	if err := b.CheckConfig(t.Context()); err != nil {
		t.Errorf("got %v", err)
	}
	if _, err := b.db.Exec(t.Context(), "UPDATE job_active SET kind = 'gone'"); err != nil {
		t.Fatal(err)
	}
	if err := b.CheckConfig(t.Context()); err == nil {
		t.Error("a job of an unknown kind went unnoticed")
	}
}

// A result that is reused often mustn't grow with every holder, and still knows
// each of them.
func TestLateHoldersAreKnownButNotListed(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	job, _ := b.enqueue(ask("echo", "a", "h1"))
	h.mustFinish(h.takeOne(), worker.Done)
	for _, news := range []int{5, 0} { // the second time they are known
		before := len(b.told())
		for i := range 5 {
			got, made := b.enqueue(ask("echo", "a", fmt.Sprintf("late%d", i)))
			if made || got.Id != job.Id || !slices.Equal(got.Holders, []string{"h1"}) {
				t.Fatalf("got %+v", got)
			}
		}
		if told := len(b.told()) - before; told != news {
			t.Errorf("%d events, want %d", told, news)
		}
	}
	if last := b.lastTold(); last.Sequence != 8 || !slices.Equal(last.Holders, []string{"late4"}) {
		t.Errorf("told %+v", last)
	}
}

// While a job goes in and out of the history, everybody who looks for it finds
// it, and a release isn't lost.
func TestAJobIsFoundWhileItMoves(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	failed := fail(b, h, "a")
	b.enqueue(ask("echo", "b", "h1"))
	h.mustFinish(h.takeOne(), worker.Failed)

	stop := make(chan struct{})
	var looking sync.WaitGroup
	var looks atomic.Int64
	for range 4 {
		looking.Go(func() {
			for {
				select {
				case <-stop:
					return
				default:
				}
				if _, err := insistOn(func() (client.Job, error) { return b.Get(t.Context(), failed.Id) }); err != nil {
					t.Errorf("get: %v", err)
					return
				}
				if _, err := insistOn(func() (client.Job, error) { return b.Release(t.Context(), failed.Id, "stranger") }); err != nil {
					t.Errorf("release: %v", err)
					return
				}
				looks.Add(1)
			}
		})
	}
	for range 60 {
		if _, err := insistOn(func() (client.Job, error) {
			return b.Rerun(t.Context(), failed.Id, client.Rerun{By: "ada", FailedUntil: b.clock.Now()})
		}); err != nil {
			t.Fatal(err)
		}
		// A claim passes over a job that somebody has locked at that moment, and
		// the dispatcher asks again.
		given := h.take(1)
		for ; len(given) == 0; given = h.take(1) {
			time.Sleep(time.Millisecond)
		}
		h.mustFinish(given[0], worker.Failed)
	}
	close(stop)
	looking.Wait()
	if got := b.get(failed.Id); len(got.Attempts) != 61 || looks.Load() < 60 {
		t.Errorf("%d attempts, looked %d times", len(got.Attempts), looks.Load())
	}
}

// A read looks among the active jobs first and then in the history. Here the job
// goes from the history to the active ones exactly in between.
func TestAReadIsOneMomentInTime(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	failed := fail(b, h, "a")
	move, err := b.db.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer move.Rollback(context.WithoutCancel(t.Context())) //nolint:errcheck // done already when all goes well
	do := func(statement string) {
		t.Helper()
		if _, err := move.Exec(t.Context(), statement); err != nil {
			t.Fatal(err)
		}
	}
	do("LOCK TABLE job_history IN ACCESS EXCLUSIVE MODE")
	read := make(chan error, 1)
	go func() {
		_, err := b.Get(t.Context(), failed.Id)
		read <- err
	}()
	for waiting := false; !waiting; time.Sleep(time.Millisecond) {
		err := b.db.QueryRow(t.Context(), "SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND relation = 'job_history'::regclass)").Scan(&waiting)
		if err != nil {
			t.Fatal(err)
		}
	}
	do(`INSERT INTO job_active (public_id, kind, key, state, pool, input, created_at, queued_at)
		SELECT public_id, kind, key, 'waiting', pool, input, created_at, queued_at FROM job_history`)
	do("DELETE FROM job_history")
	if err := move.Commit(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := <-read; err != nil {
		t.Errorf("a job that exists all the time: %v", err)
	}
}

func traceIDOf(traceparent string) string {
	return trace.SpanContextFromContext(telemetry.Continue(context.Background(), traceparent)).TraceID().String()
}

func TestEventsStayInTheTraceOfWhoeverAsked(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "echo")
	tracer := sdktrace.NewTracerProvider().Tracer("test")
	asking, span := tracer.Start(t.Context(), "a request")
	asked := span.SpanContext().TraceID().String()
	job, _, err := b.Enqueue(asking, ask("echo", "a", "h1"))
	if err != nil {
		t.Fatal(err)
	}
	given := h.takeOne()
	if given.Traceparent == nil || traceIDOf(*given.Traceparent) != asked {
		t.Errorf("the worker was given the trace %v", given.Traceparent)
	}
	h.start(given)           // by a worker without tracing
	b.pass(30 * time.Second) // and ended by a timer
	other, _ := tracer.Start(t.Context(), "another request")
	if _, _, err := b.Enqueue(other, ask("echo", "a", "h2")); err != nil {
		t.Fatal(err)
	}
	h.mustFinish(h.takeOne(), worker.Done)

	rows, err := b.db.Query(t.Context(), "SELECT body FROM outbox ORDER BY id")
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	seen := 0
	for rows.Next() {
		var body []byte
		if err := rows.Scan(&body); err != nil {
			t.Fatal(err)
		}
		var event client.JobChangedEvent
		if err := json.Unmarshal(body, &event); err != nil {
			t.Fatal(err)
		}
		want := asked
		if slices.Equal(event.Data.Holders, []string{"h2"}) {
			want = trace.SpanContextFromContext(other).TraceID().String()
		}
		if event.Traceparent == nil || traceIDOf(*event.Traceparent) != want {
			t.Errorf("the event %s for %v is in the trace %v, not %s", event.Data.To, event.Data.Holders, event.Traceparent, want)
		}
		seen++
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	if got := b.get(job.Id); seen != 7 || got.State != client.Done {
		t.Errorf("%d events of a job that is %s", seen, got.State)
	}
}
