// Package jobs holds the life of a job: every change it can go through, and the
// transactions that save those changes.
//
// The rules are the plain functions of this file: no database, no clock of their
// own. The Service around them loads a job, applies a rule and saves the result
// in one transaction.
package jobs

import (
	"encoding/json"
	"time"

	"jobline/server/internal/config"
	"jobline/server/internal/store"
)

// Reasons Jobline itself gives for a failure. A worker's own reasons are its
// own words.
const (
	ReasonLost       = "lost"
	ReasonNotStarted = "not_started"
	ReasonHandedBack = "handed_back"
	ReasonExpired    = "expired"
	ReasonReleased   = string(store.StopReleased)
)

// Failure is why an attempt or a job ended without a result.
type Failure struct {
	Reason  string
	Message string
}

// How an attempt came to its end.
type How int

// The ways an attempt ends.
const (
	// Finished: the worker did the job.
	Finished How = iota
	// Broke: the worker couldn't do it.
	Broke
	// Stopped: the worker ended it early, because it was asked to or is going away.
	Stopped
	// Lost: the worker is gone, never started, or didn't stop when asked.
	Lost
)

// Ending is what is known when an attempt ends.
type Ending struct {
	How     How
	Result  json.RawMessage // with Finished
	Failure Failure         // with Broke and Lost
	// Retry is false when the worker knows that another try can't help.
	Retry bool // with Broke
}

// Outcome is what an ending means.
type Outcome struct {
	Attempt store.AttemptState
	Job     store.State
	Failure *Failure
	// wait says that the next try, if there is one, comes after a wait.
	wait bool
}

// give hands a waiting job to a session as a new attempt.
func give(job *store.JobActive, session int64, now time.Time) {
	job.State = store.Given
	job.Attempt++
	job.SessionID = &session
	job.GivenAt = &now
	job.NextTryAt = nil
}

// start notes that the worker runs the job.
func start(job *store.JobActive, now time.Time) {
	job.State = store.Running
	job.StartedAt = &now
}

// askToStop asks the worker to end the job. The attempt stays its own until it
// has stopped, or the time to stop is over; only then can the job go on. A
// worker that was asked before gets no more time, and the first reason stays.
func askToStop(job *store.JobActive, reason store.StopReason, now time.Time) {
	if job.StopReason == nil {
		job.StopReason, job.StopAskedAt = &reason, &now
	}
}

// wantAgain takes back a stop that was asked for because nobody needed the job.
// If the worker has stopped already, it hands the job back.
func wantAgain(job *store.JobActive) {
	if job.StopReason != nil && *job.StopReason == store.StopReleased {
		job.StopReason, job.StopAskedAt = nil, nil
	}
}

// end closes the current attempt and decides what becomes of the job. The table
// it follows is in the workers' contract. needed says whether anybody still
// needs the job.
func end(job *store.JobActive, rules config.Kind, ending Ending, needed bool, now time.Time) Outcome {
	outcome := judge(job, rules, ending, needed)
	if ending.How == Lost {
		outcome.Attempt = store.AttemptLost
	}
	if outcome.Job != store.Waiting {
		return outcome
	}
	job.State = store.Waiting
	job.SessionID = nil
	job.GivenAt, job.StartedAt = nil, nil
	job.LastMarkAt, job.LastMarkNumber, job.Progress = nil, 0, nil
	job.StopReason, job.StopAskedAt = nil, nil
	if outcome.wait {
		next := now.Add(rules.WaitAfter(job.Tries))
		job.NextTryAt = &next
	}
	return outcome
}

func judge(job *store.JobActive, rules config.Kind, ending Ending, needed bool) Outcome {
	failure := ending.Failure
	switch {
	case !needed:
		// Whatever the worker brought, nobody is waiting for it.
		return Outcome{Attempt: store.AttemptCancelled, Job: store.Cancelled, Failure: &Failure{Reason: ReasonReleased}}
	case ending.How == Finished:
		// Also when it was thought to be stuck: the work is done after all.
		return Outcome{Attempt: store.AttemptDone, Job: store.Done}
	case job.StopReason != nil:
		failure.Reason = string(*job.StopReason)
		return Outcome{Attempt: store.AttemptStuck, Job: countTry(job, rules), Failure: &failure, wait: true}
	case ending.How == Broke && !ending.Retry:
		return Outcome{Attempt: store.AttemptFailed, Job: store.Failed, Failure: &failure}
	case ending.How == Broke:
		return Outcome{Attempt: store.AttemptFailed, Job: countTry(job, rules), Failure: &failure, wait: true}
	case ending.How == Stopped:
		return Outcome{Attempt: store.AttemptHandedBack, Job: store.Waiting, Failure: &Failure{Reason: ReasonHandedBack}}
	case job.LostFreeUsed < *rules.LostFree:
		// Losing its worker isn't the job's own fault, the first times.
		job.LostFreeUsed++
		return Outcome{Attempt: store.AttemptLost, Job: store.Waiting, Failure: &failure}
	default:
		return Outcome{Attempt: store.AttemptLost, Job: countTry(job, rules), Failure: &failure}
	}
}

func countTry(job *store.JobActive, rules config.Kind) store.State {
	job.Tries++
	if job.Tries >= rules.Tries {
		return store.Failed
	}
	return store.Waiting
}

// Overdue is what a passed time limit calls for.
type Overdue int

// What a time limit can call for.
const (
	// NothingDue: the job is within all its limits.
	NothingDue Overdue = iota
	// StopStuck: no progress mark for too long; ask the worker to stop.
	StopStuck
	// StopTooLong: over its time limit; ask the worker to stop.
	StopTooLong
	// EndNotStarted: given to a worker that never started it.
	EndNotStarted
	// EndNotStopped: asked to stop, and it didn't.
	EndNotStopped
	// DropExpired: nobody started it in time.
	DropExpired
)

// overdue says which time limit of a job has passed, if any.
//
// The limits on a worker's silence count from hearing at the earliest, since when
// workers can be heard: before that, their silence isn't their fault.
func overdue(job *store.JobActive, rules config.Kind, now, hearing time.Time) Overdue {
	limits := rules.Limits
	passed := func(since *time.Time, limit config.Duration) bool {
		return since != nil && !now.Before(since.Add(limit.Std()))
	}
	silent := func(since *time.Time, limit config.Duration) bool {
		return passed(since, limit) && passed(&hearing, limit)
	}
	switch {
	case job.State == store.Waiting:
		if passed(job.ExpiresAt, 0) {
			return DropExpired
		}
	case job.StopReason != nil:
		if silent(job.StopAskedAt, limits.Stop) {
			return EndNotStopped
		}
	case job.State == store.Given:
		if silent(job.GivenAt, limits.Start) {
			return EndNotStarted
		}
	case passed(job.StartedAt, limits.Run):
		return StopTooLong
	case limits.Mark == 0:
		// This kind doesn't report progress.
	case job.LastMarkAt == nil && silent(job.StartedAt, limits.FirstMark),
		silent(job.LastMarkAt, limits.Mark):
		return StopStuck
	}
	return NothingDue
}
