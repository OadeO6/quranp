package jobs_test

import (
	"slices"
	"strings"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
)

func render(pool, key, holder string) client.NewJob {
	wanted := ask("render", key, holder)
	wanted.Pool = &pool
	return wanted
}

// toldTo returns the states a holder heard of, in order.
func (b *bench) toldTo(holder string) []client.JobState {
	b.t.Helper()
	var heard []client.JobState
	for _, told := range b.told() {
		if slices.Contains(told.Holders, holder) {
			heard = append(heard, told.To)
		}
	}
	return heard
}

func TestAPoolWithoutAWorkerFailsItsJobsAfterAWhile(t *testing.T) {
	b := newBench(t)
	first, _ := b.enqueue(render("fast", "a", "h1"))
	b.pass(119 * time.Second)
	if got := b.get(first.Id); got.State != client.Waiting {
		t.Fatalf("it gave up too early: %+v", got)
	}
	b.pass(time.Second)
	got := b.get(first.Id)
	if got.State != client.Failed || got.Failure.Reason != jobs.ReasonPoolUnavailable {
		t.Fatalf("got %+v", got)
	}
	if last := b.lastTold(); last.To != client.Failed || last.Failure.Reason != jobs.ReasonPoolUnavailable {
		t.Errorf("told %+v", last)
	}
	// From now on nobody has to wait for that answer.
	second, _ := b.enqueue(render("fast", "b", "h2"))
	b.pass(time.Second)
	if got := b.get(second.Id); got.State != client.Failed {
		t.Errorf("a new job still waits: %+v", got)
	}
	// A worker comes back, and with it a rerun works.
	h := b.worker("w", "fast")
	if _, err := b.Rerun(t.Context(), first.Id, client.Rerun{By: "ada", FailedUntil: b.clock.Now()}); err != nil {
		t.Fatal(err)
	}
	b.pass(3*time.Second, h)
	if given := h.takeOne(); given.Job != first.Id {
		t.Errorf("given %+v", given)
	}
}

func TestABusyPoolLetsItsJobsWait(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.pass(10*time.Minute, h)
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Errorf("got %+v", got)
	}
}

func TestRunningJobsGoOnWhenTheirPoolCantTakeMore(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	b.enqueue(render("slow", "a", "h1"))
	given := h.takeOne()
	h.start(given)
	b.pass(5*time.Minute, h)
	h.mustFinish(given, worker.Done)
	if got := b.get(given.Job); got.State != client.Done {
		t.Errorf("got %+v", got)
	}
}

func TestAServerThatJustTookOverWaitsForTheWorkers(t *testing.T) {
	b := newBench(t)
	job, _ := b.enqueue(render("fast", "a", "h1"))
	b.clock.Advance(time.Hour) // nobody was active
	b.timers = b.NewTimers()
	b.pass(119 * time.Second)
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Fatalf("the workers had no time to come back: %+v", got)
	}
	b.pass(time.Second)
	if got := b.get(job.Id); got.State != client.Failed {
		t.Errorf("got %+v", got)
	}
}

// The rule nobody may be hurt by: whoever asks for a pool that can't work fails
// alone, and the job they joined goes on for the others.
func TestWhoAsksForAPoolThatCantWorkFailsAlone(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	joined, made := b.enqueue(render("fast", "a", "h2"))
	if made || joined.Id != job.Id || joined.Pool != "slow" {
		t.Fatalf("got %+v", joined)
	}
	b.pass(119*time.Second, h)
	if got := b.toldTo("h2"); !slices.Equal(got, []client.JobState{client.Waiting}) {
		t.Fatalf("h2 heard %v", got)
	}
	b.pass(2*time.Second, h)
	if last := b.lastTold(); !slices.Equal(last.Holders, []string{"h2"}) || last.To != client.Failed ||
		last.Failure.Reason != jobs.ReasonPoolUnavailable {
		t.Fatalf("told %+v", last)
	}
	if got := b.get(job.Id); got.State != client.Waiting || got.Pool != "slow" || !slices.Equal(got.Holders, []string{"h1"}) {
		t.Fatalf("the others' job is now %+v", got)
	}

	// A late repeat by h2 doesn't bring it back, and its release changes nothing.
	b.enqueue(render("fast", "a", "h2"))
	if err := b.ReleaseByKey(t.Context(), client.ReleaseByKey{Kind: "render", Key: "a", Holder: "h2"}); err != nil {
		t.Fatal(err)
	}
	given := h.takeOne()
	h.start(given)
	h.mustFinish(given, worker.Done)
	if got := b.toldTo("h2"); !slices.Equal(got, []client.JobState{client.Waiting, client.Failed}) {
		t.Errorf("h2 heard %v", got)
	}
	if got := b.toldTo("h1"); got[len(got)-1] != client.Done || slices.Contains(got, client.Failed) {
		t.Errorf("h1 heard %v", got)
	}
	for i, told := range b.told() {
		if told.Sequence != i+1 {
			t.Errorf("event %d has the sequence %d", i, told.Sequence)
		}
	}
}

func TestAJobMovesWhenTheOtherPoolGetsAWorker(t *testing.T) {
	b := newBench(t)
	h := b.worker("w1", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	b.pass(time.Minute, h)
	if got := b.get(job.Id); got.Pool != "slow" {
		t.Fatalf("it moved to a pool without a worker: %+v", got)
	}
	quick := b.worker("w2", "fast")
	b.pass(time.Second, h, quick)
	if given := quick.takeOne(); given.Job != job.Id {
		t.Errorf("given %+v", given)
	}
}

func TestAMovedJobGoesBackWhenItsNewPoolStopsWorking(t *testing.T) {
	b := newBench(t)
	h, quick := b.worker("w1", "slow"), b.worker("w2", "fast")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	if moved, _ := b.enqueue(render("fast", "a", "h2")); moved.Pool != "fast" {
		t.Fatalf("it should have moved: %+v", moved)
	}
	b.pass(time.Second, h, quick)
	b.pass(2*time.Minute, h) // the quick one is silent from here on
	got := b.get(job.Id)
	if got.State != client.Waiting || got.Pool != "slow" || !slices.Equal(got.Holders, []string{"h1"}) {
		t.Fatalf("got %+v", got)
	}
	if heard := b.toldTo("h2"); heard[len(heard)-1] != client.Failed {
		t.Errorf("h2 heard %v", heard)
	}
	if given := h.takeOne(); given.Job != job.Id {
		t.Errorf("given %+v", given)
	}
}

// large asks for a job that not every worker takes.
func large(pool, key, holder string) client.NewJob {
	wanted := render(pool, key, holder)
	wanted.Size = new(3600.0)
	return wanted
}

func TestAJobDoesntMoveToWorkersThatCantTakeIt(t *testing.T) {
	b := newBench(t)
	h := b.worker("w1", "slow")
	small := b.workerFor("w2", 1200, "fast")
	job, _ := b.enqueue(large("slow", "a", "h1"))
	if joined, _ := b.enqueue(large("fast", "a", "h2")); joined.Pool != "slow" {
		t.Fatalf("it moved: %+v", joined)
	}
	b.pass(2*time.Minute, h, small)
	if got := b.toldTo("h2"); !slices.Equal(got, []client.JobState{client.Waiting, client.Failed}) {
		t.Errorf("h2 heard %v", got)
	}
	if given := h.takeOne(); given.Job != job.Id {
		t.Errorf("given %+v", given)
	}
}

func TestAJobTooLargeForEveryWorkerDoesntWaitForEver(t *testing.T) {
	b := newBench(t)
	small := b.workerFor("w", 1200, "fast")
	b.pass(2*time.Minute, small)
	tooLarge, _ := b.enqueue(large("fast", "a", "h1"))
	fits, _ := b.enqueue(render("fast", "b", "h1"))
	b.pass(time.Second, small)
	if got := b.get(tooLarge.Id); got.State != client.Failed || got.Failure.Reason != jobs.ReasonPoolUnavailable {
		t.Errorf("got %+v", got)
	}
	if got := b.get(fits.Id); got.State != client.Waiting {
		t.Errorf("got %+v", got)
	}
}

func TestOnlyWorkersOfThePoolsBuildCount(t *testing.T) {
	b := newBench(t)
	old := b.worker("w1", "built")
	old.build = "b1"
	old.hello()
	wanted := ask("built", "a", "h1")
	job, _ := b.enqueue(wanted)
	b.pass(2*time.Minute, old)
	if got := b.get(job.Id); got.State != client.Failed {
		t.Fatalf("it waits for workers of another build: %+v", got)
	}
	right := b.worker("w2", "built")
	right.build = "b2"
	right.hello()
	wanted.Key = "b"
	job, _ = b.enqueue(wanted)
	b.pass(2*time.Minute, old, right)
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Errorf("got %+v", got)
	}
}

// Each hears about the pool they asked for, and the job is found under one that
// somebody did ask for.
func TestWhoFailsHearsAboutTheirOwnPool(t *testing.T) {
	b := newBench(t)
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	b.pass(2 * time.Minute)
	reasons := make(map[string]string)
	for _, told := range b.told() {
		if told.To == client.Failed {
			for _, holder := range told.Holders {
				reasons[holder] = *told.Failure.Message
			}
		}
	}
	if !strings.Contains(reasons["h1"], "pool slow") || !strings.Contains(reasons["h2"], "pool fast") {
		t.Errorf("they heard %v", reasons)
	}
	if got := b.get(job.Id); got.State != client.Failed || got.Pool != "slow" {
		t.Errorf("got %+v", got)
	}
}

func TestAJobFollowsThoseWhoAreLeft(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	b.release(job.Id, "h1")
	if got := b.get(job.Id); got.Pool != "fast" {
		t.Fatalf("it would run where nobody asked for it: %+v", got)
	}
	if given := h.take(1); len(given) > 0 {
		t.Fatalf("given %+v", given)
	}
	b.pass(2*time.Minute, h)
	last := b.lastTold()
	if last.To != client.Failed || !strings.Contains(*last.Failure.Message, "pool fast") {
		t.Errorf("told %+v", last)
	}
	if got := b.get(job.Id); got.Pool != "fast" {
		t.Errorf("filed as %+v", got)
	}
}

// The same when a worker had the job while the wishes changed.
func TestAJobThatComesBackWaitsWhereItIsWanted(t *testing.T) {
	for name, test := range map[string]struct {
		leaves bool // whether the one who wanted it slow lets go
		quick  bool // whether the fast pool has a worker
		want   string
	}{
		"only the fast one is left":          {leaves: true, want: "fast"},
		"both are left and it may move":      {quick: true, want: "fast"},
		"both are left and nobody is there":  {want: "slow"},
		"the fast one is left with a worker": {leaves: true, quick: true, want: "fast"},
	} {
		t.Run(name, func(t *testing.T) {
			b := newBench(t)
			h := b.worker("w1", "slow")
			job, _ := b.enqueue(render("slow", "a", "h1"))
			h.start(h.takeOne())
			if test.quick {
				b.worker("w2", "fast")
			}
			b.enqueue(render("fast", "a", "h2"))
			if test.leaves {
				b.release(job.Id, "h1")
			}
			if got := b.get(job.Id); got.State != client.Running || got.Pool != "slow" {
				t.Fatalf("a running job was moved: %+v", got)
			}
			if err := b.Bye(t.Context(), h.name, worker.Bye{Session: h.session}); err != nil {
				t.Fatal(err)
			}
			if got := b.get(job.Id); got.State != client.Waiting || got.Pool != test.want {
				t.Errorf("got %+v", got)
			}
		})
	}
}

// A direct pool hands out its jobs without looking at their sizes.
func TestADirectPoolTakesAnySize(t *testing.T) {
	b := newBench(t)
	small := b.workerFor("w", 1200, "letters")
	wanted := ask("letter", "a", "h1")
	wanted.Size = new(3600.0)
	job, _ := b.enqueue(wanted)
	b.pass(3*time.Minute, small)
	if got := b.get(job.Id); got.State != client.Waiting {
		t.Errorf("got %+v", got)
	}
}

// Whoever asked for the slow pool doesn't wait beside an idle worker because
// somebody else wanted it quicker.
func TestAMovedJobDoesntWaitForAWorkerThatHasGone(t *testing.T) {
	b := newBench(t)
	h, quick := b.worker("w1", "slow"), b.worker("w2", "fast")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	if err := b.Bye(t.Context(), quick.name, worker.Bye{Session: quick.session}); err != nil {
		t.Fatal(err)
	}
	b.pass(time.Second, h)
	if given := h.takeOne(); given.Job != job.Id {
		t.Errorf("given %+v", given)
	}
	if got := b.toldTo("h2"); slices.Contains(got, client.Failed) {
		t.Errorf("h2 heard %v", got)
	}
}

// Holders from before their wishes were kept want the job where it was then.
func TestAJobOfAnOlderVersionMovesWithoutItsHolder(t *testing.T) {
	b := newBench(t)
	b.worker("w", "fast")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	if _, err := b.db.Exec(t.Context(), "UPDATE job_holder SET pool = NULL"); err != nil {
		t.Fatal(err)
	}
	if moved, _ := b.enqueue(render("fast", "a", "h2")); moved.Pool != "fast" {
		t.Fatalf("got %+v", moved)
	}
	b.release(job.Id, "h2")
	if got := b.get(job.Id); got.Pool != "slow" {
		t.Errorf("got %+v", got)
	}
}

// During an update the version before may take over once more. It moves a job without
// a word to its holders' rows, by which the timers find it.
func TestHoldersFollowTheirJobWhoeverMovesIt(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	if _, err := b.db.Exec(t.Context(), "UPDATE job_active SET pool = 'fast'"); err != nil {
		t.Fatal(err)
	}
	b.checkWaiting("a move by the older program")
	b.pass(time.Second, h)
	if got := b.get(job.Id); got.Pool != "slow" {
		t.Errorf("it stays where no worker is: %+v", got)
	}
}

func TestAConfigurationMustKnowWhereSomebodyWantsAJob(t *testing.T) {
	b := newBench(t)
	b.enqueue(render("slow", "a", "h1"))
	b.enqueue(render("fast", "a", "h2"))
	if err := b.CheckConfig(t.Context()); err != nil {
		t.Fatal(err)
	}
	if _, err := b.db.Exec(t.Context(), "UPDATE job_holder SET pool = 'gone' WHERE holder = 'h2'"); err != nil {
		t.Fatal(err)
	}
	if err := b.CheckConfig(t.Context()); err == nil {
		t.Error("a pool that somebody waits for went unnoticed")
	}
}

func TestLettingGoByKey(t *testing.T) {
	b := newBench(t)
	letGo := func(key, holder string) {
		t.Helper()
		for range 2 { // a repeat changes nothing
			if err := b.ReleaseByKey(t.Context(), client.ReleaseByKey{Kind: "echo", Key: key, Holder: holder}); err != nil {
				t.Fatal(err)
			}
		}
	}
	shared, _ := b.enqueue(ask("echo", "a", "h1"))
	b.enqueue(ask("echo", "a", "h2"))
	letGo("a", "a stranger")
	if got := b.get(shared.Id); len(got.Holders) != 2 {
		t.Fatalf("got %+v", got)
	}
	letGo("a", "h1")
	if got := b.get(shared.Id); got.State != client.Waiting || !slices.Equal(got.Holders, []string{"h2"}) {
		t.Fatalf("got %+v", got)
	}
	letGo("a", "h2")
	if got := b.get(shared.Id); got.State != client.Cancelled {
		t.Errorf("got %+v", got)
	}

	// A finished job is let go of too, so that nobody runs it again for them.
	h := b.worker("w", "echo")
	job := fail(b, h, "b")
	letGo("b", job.Holders[0])
	if got := b.get(job.Id); got.State != client.Failed || len(got.Holders) != 0 {
		t.Errorf("got %+v", got)
	}
	letGo("never asked for", "h1")

	// Somebody else has asked for it again since. Whoever lets go only had the job that failed.
	job = fail(b, h, "c")
	again, _ := b.enqueue(ask("echo", "c", "h2"))
	letGo("c", job.Holders[0])
	if got := b.get(job.Id); len(got.Holders) != 0 {
		t.Errorf("got %+v", got)
	}
	if got := b.get(again.Id); again.Id == job.Id || got.State != client.Waiting || !slices.Equal(got.Holders, []string{"h2"}) {
		t.Errorf("got %+v", got)
	}
}

// After a takeover a session may still be written down as live that nobody has
// heard of for an hour.
func TestAWorkerFromBeforeTheTakeoverIsNoReasonToMove(t *testing.T) {
	b := newBench(t)
	b.worker("w1", "fast")
	b.clock.Advance(time.Hour) // nobody was active
	b.timers = b.NewTimers()
	h := b.worker("w2", "slow")
	job, _ := b.enqueue(render("slow", "a", "h1"))
	if joined, _ := b.enqueue(render("fast", "a", "h2")); joined.Id != job.Id || joined.Pool != "slow" {
		t.Fatalf("got %+v", joined)
	}
	if given := h.takeOne(); given.Job != job.Id {
		t.Errorf("given %+v", given)
	}
}

// The turn was taken in the pool where the job ran, and is given back there, also
// when the job goes on waiting in another.
func TestATurnThatCameToNothingIsGivenBackWhereItWasTaken(t *testing.T) {
	b := newBench(t)
	h := b.worker("w", "slow")
	wanted := render("slow", "a", "h1")
	wanted.FairnessKey = new("customer")
	job, _ := b.enqueue(wanted)
	h.start(h.takeOne())
	turns := func() (pools []string) {
		t.Helper()
		err := b.db.QueryRow(t.Context(), "SELECT coalesce(array_agg(pool), '{}') FROM turn").Scan(&pools)
		if err != nil {
			t.Fatal(err)
		}
		return pools
	}
	if got := turns(); !slices.Equal(got, []string{"slow"}) {
		t.Fatalf("turns taken in %v", got)
	}
	b.enqueue(render("fast", "a", "h2"))
	b.release(job.Id, "h1")
	if err := b.Bye(t.Context(), h.name, worker.Bye{Session: h.session}); err != nil {
		t.Fatal(err)
	}
	if got := b.get(job.Id); got.State != client.Waiting || got.Pool != "fast" {
		t.Fatalf("got %+v", got)
	}
	if got := turns(); len(got) != 0 {
		t.Errorf("a turn is still taken in %v", got)
	}
}
