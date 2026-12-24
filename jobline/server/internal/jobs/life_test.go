package jobs

import (
	"testing"
	"time"

	"jobline/server/internal/config"
	"jobline/server/internal/store"
)

var noon = time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)

func after(d time.Duration) time.Time { return noon.Add(d) }

func rules() config.Kind {
	return config.Kind{
		Pools: []string{"p"}, SameKey: config.Reuse, Tries: 3, LostFree: new(1),
		Waits: []config.Duration{config.Duration(10 * time.Second), config.Duration(time.Minute)},
		Limits: config.Limits{
			Start:     config.Duration(30 * time.Second),
			Run:       config.Duration(10 * time.Minute),
			Stop:      config.Duration(20 * time.Second),
			FirstMark: config.Duration(time.Minute),
			Mark:      config.Duration(2 * time.Minute),
		},
	}
}

func waiting() *store.JobActive {
	return &store.JobActive{ID: 1, Kind: "k", Key: "a", State: store.Waiting, Pool: "p", CreatedAt: noon, QueuedAt: noon}
}

func given() *store.JobActive {
	job := waiting()
	give(job, 7, noon)
	return job
}

func running() *store.JobActive {
	job := given()
	start(job, noon)
	return job
}

func broke(retry bool) Ending {
	return Ending{How: Broke, Failure: Failure{"bad", "very"}, Retry: retry}
}

func lost() Ending { return Ending{How: Lost, Failure: Failure{Reason: ReasonLost}} }

func TestAFailedTryWaitsLongerEachTimeUntilTheLast(t *testing.T) {
	job := running()
	for _, want := range []time.Duration{10 * time.Second, time.Minute} {
		outcome := end(job, rules(), broke(true), true, noon)
		if outcome.Job != store.Waiting || outcome.Attempt != store.AttemptFailed || outcome.Failure.Reason != "bad" {
			t.Fatalf("got %+v", outcome)
		}
		if job.NextTryAt == nil || !job.NextTryAt.Equal(after(want)) {
			t.Errorf("next try at %v, want %v", job.NextTryAt, after(want))
		}
		give(job, 7, noon)
		start(job, noon)
	}
	if outcome := end(job, rules(), broke(true), true, noon); outcome.Job != store.Failed {
		t.Errorf("after the last try the job is %s", outcome.Job)
	}
}

func TestAWorkerCanSayThatAnotherTryIsPointless(t *testing.T) {
	if outcome := end(running(), rules(), broke(false), true, noon); outcome.Job != store.Failed {
		t.Errorf("the job is %s", outcome.Job)
	}
}

func TestTheFirstLostAttemptIsFreeAndGoesBackAtOnce(t *testing.T) {
	job := running()
	outcome := end(job, rules(), lost(), true, noon)
	if outcome.Job != store.Waiting || outcome.Attempt != store.AttemptLost {
		t.Fatalf("got %+v", outcome)
	}
	if job.Tries != 0 || job.NextTryAt != nil || !job.QueuedAt.Equal(noon) {
		t.Errorf("it should keep its place in the queue and all its tries: %+v", job)
	}
	for range 2 {
		give(job, 7, noon)
		if outcome = end(job, rules(), lost(), true, noon); outcome.Job != store.Waiting {
			t.Fatalf("got %+v", outcome)
		}
	}
	give(job, 7, noon)
	if outcome = end(job, rules(), lost(), true, noon); outcome.Job != store.Failed {
		t.Errorf("a job that keeps losing its workers must end, but is %s", outcome.Job)
	}
}

func TestAJobGoesBackToTheQueueWithNothingLeftOfItsAttempt(t *testing.T) {
	job := running()
	job.LastMarkAt, job.LastMarkNumber, job.Progress = &noon, 4, []byte(`{}`)
	askToStop(job, store.StopStuck, noon)
	end(job, rules(), Ending{How: Stopped}, true, noon)
	if job.SessionID != nil || job.GivenAt != nil || job.StartedAt != nil || job.LastMarkAt != nil ||
		job.LastMarkNumber != 0 || job.Progress != nil || job.StopReason != nil || job.StopAskedAt != nil {
		t.Errorf("something was left: %+v", job)
	}
	if job.Attempt != 1 {
		t.Errorf("the attempt number must never go back, but is %d", job.Attempt)
	}
}

// The table of the workers' contract, line by line.
func TestWhatAnAttemptsEndMeans(t *testing.T) {
	stuck, tooLong, released := store.StopStuck, store.StopTimeLimit, store.StopReleased
	finished, stopped := Ending{How: Finished}, Ending{How: Stopped}
	tests := []struct {
		name    string
		asked   *store.StopReason
		ending  Ending
		attempt store.AttemptState
		job     store.State
		reason  string
		tries   int
		free    int
	}{
		{"done", nil, finished, store.AttemptDone, store.Done, "", 0, 0},
		{"failed", nil, broke(true), store.AttemptFailed, store.Waiting, "bad", 1, 0},
		{"failed for good", nil, broke(false), store.AttemptFailed, store.Failed, "bad", 0, 0},
		{"handed back", nil, stopped, store.AttemptHandedBack, store.Waiting, ReasonHandedBack, 0, 0},
		{"lost", nil, lost(), store.AttemptLost, store.Waiting, ReasonLost, 0, 1},

		{"stuck, but done", &stuck, finished, store.AttemptDone, store.Done, "", 0, 0},
		{"stuck, failed", &stuck, broke(true), store.AttemptStuck, store.Waiting, "stuck", 1, 0},
		{"stuck, failed for good", &stuck, broke(false), store.AttemptStuck, store.Waiting, "stuck", 1, 0},
		{"stuck, stopped", &stuck, stopped, store.AttemptStuck, store.Waiting, "stuck", 1, 0},
		{"stuck, didn't stop", &stuck, lost(), store.AttemptLost, store.Waiting, "stuck", 1, 0},
		{"too long, stopped", &tooLong, stopped, store.AttemptStuck, store.Waiting, "time_limit", 1, 0},

		{"released, done", &released, finished, store.AttemptCancelled, store.Cancelled, ReasonReleased, 0, 0},
		{"released, failed", &released, broke(true), store.AttemptCancelled, store.Cancelled, ReasonReleased, 0, 0},
		{"released, stopped", &released, stopped, store.AttemptCancelled, store.Cancelled, ReasonReleased, 0, 0},
		{"released, didn't stop", &released, lost(), store.AttemptLost, store.Cancelled, ReasonReleased, 0, 0},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			job := running()
			if test.asked != nil {
				askToStop(job, *test.asked, noon)
			}
			needed := test.asked == nil || *test.asked != released
			outcome := end(job, rules(), test.ending, needed, noon)
			if outcome.Attempt != test.attempt || outcome.Job != test.job {
				t.Errorf("attempt %s, job %s; want %s, %s", outcome.Attempt, outcome.Job, test.attempt, test.job)
			}
			if reason := reasonOf(outcome); reason != test.reason {
				t.Errorf("reason %q, want %q", reason, test.reason)
			}
			if job.Tries != test.tries || job.LostFreeUsed != test.free {
				t.Errorf("tries %d and %d free ones, want %d and %d", job.Tries, job.LostFreeUsed, test.tries, test.free)
			}
			if waits := job.NextTryAt != nil; waits != (test.tries > 0) {
				t.Errorf("waits before the next try: %v", waits)
			}
		})
	}
}

func reasonOf(outcome Outcome) string {
	if outcome.Failure == nil {
		return ""
	}
	return outcome.Failure.Reason
}

func TestAJobWantedAgainGoesOnAsIfNothingHappened(t *testing.T) {
	job := running()
	askToStop(job, store.StopReleased, noon)
	wantAgain(job)
	if outcome := end(job, rules(), Ending{How: Stopped}, true, noon); outcome.Job != store.Waiting || job.Tries != 0 {
		t.Errorf("a worker that had stopped already: %+v with %d tries", outcome, job.Tries)
	}
	stuck := running()
	askToStop(stuck, store.StopStuck, noon)
	wantAgain(stuck)
	if stuck.StopReason == nil {
		t.Error("a stuck job isn't healed by another holder")
	}
}

func TestTheFirstReasonToStopStays(t *testing.T) {
	job := running()
	askToStop(job, store.StopTimeLimit, noon)
	askToStop(job, store.StopReleased, after(time.Hour))
	if !job.StopAskedAt.Equal(noon) || *job.StopReason != store.StopTimeLimit {
		t.Fatalf("got %s at %s", *job.StopReason, job.StopAskedAt)
	}
	// Released and wanted again, it is still over its time.
	wantAgain(job)
	outcome := end(job, rules(), Ending{How: Stopped}, true, noon)
	if outcome.Attempt != store.AttemptStuck || job.Tries != 1 {
		t.Errorf("got %+v after %d tries", outcome, job.Tries)
	}
}

func TestTimeLimits(t *testing.T) {
	expiring := waiting()
	expiring.ExpiresAt = new(after(time.Hour))
	marked := running()
	marked.LastMarkAt = new(after(time.Minute))
	stopping := running()
	askToStop(stopping, store.StopStuck, noon)
	silent := rules()
	silent.Limits.FirstMark, silent.Limits.Mark = 0, 0

	tests := map[string]struct {
		job   *store.JobActive
		rules config.Kind
		limit time.Duration
		want  Overdue
	}{
		"expired":              {expiring, rules(), time.Hour, DropExpired},
		"never started":        {given(), rules(), 30 * time.Second, EndNotStarted},
		"no first mark":        {running(), rules(), time.Minute, StopStuck},
		"no mark for too long": {marked, rules(), 3 * time.Minute, StopStuck},
		"over its time limit":  {running(), silent, 10 * time.Minute, StopTooLong},
		"didn't stop":          {stopping, rules(), 20 * time.Second, EndNotStopped},
	}
	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			if got := overdue(test.job, test.rules, after(test.limit-time.Microsecond), noon); got != NothingDue {
				t.Errorf("a moment before the limit: %v", got)
			}
			if got := overdue(test.job, test.rules, after(test.limit), noon); got != test.want {
				t.Errorf("at the limit: got %v, want %v", got, test.want)
			}
		})
	}
	if got := overdue(waiting(), rules(), after(1000*time.Hour), noon); got != NothingDue {
		t.Errorf("a job without expiry waits as long as it takes, not %v", got)
	}
}

func TestAWorkerIsntBlamedForTheTimeWithoutAServer(t *testing.T) {
	restarted := after(5 * time.Minute)
	for name, job := range map[string]*store.JobActive{"given": given(), "running": running()} {
		if got := overdue(job, rules(), restarted.Add(29*time.Second), restarted); got != NothingDue {
			t.Errorf("%s: %v right after the server came back", name, got)
		}
		if got := overdue(job, rules(), restarted.Add(time.Minute), restarted); got == NothingDue {
			t.Errorf("%s: still not overdue a minute later", name)
		}
	}
}
