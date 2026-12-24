package jobs

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/store"
)

// ErrSessionOver says that a session said bye, or isn't known.
var ErrSessionOver = errors.New("this session is over: say hello with a new one")

// ErrAttemptOver says that an attempt was declared lost, so that nothing about
// it counts any more.
var ErrAttemptOver = errors.New("this attempt is over: its result doesn't count")

// Hello notes a worker that wants to run jobs.
func (s *Service) Hello(ctx context.Context, name string, hello worker.Hello) (worker.Welcome, error) {
	for _, pool := range hello.Pools {
		if _, ok := s.config.Pools[pool]; !ok {
			return worker.Welcome{}, invalidf("there is no pool %s", pool)
		}
	}
	err := s.change(ctx, func(ctx context.Context, u *unit) error {
		session, err := optional(u.SaveSession(ctx, store.SaveSessionParams{
			Worker: name, Session: hello.Session, Pools: hello.Pools, Slots: hello.Slots,
			MaxSize: hello.MaxSize, Build: hello.Build, HelloAt: u.now,
		}))
		if err == nil && session == nil {
			return ErrSessionOver
		}
		return err
	})
	return worker.Welcome{
		ReportEveryS: s.config.Workers.ReportEvery.Std().Seconds(),
		AskWaitS:     s.config.Workers.AskWait.Std().Seconds(),
	}, err
}

// see takes any call of a worker as a sign of life.
func (u *unit) see(ctx context.Context, name, session string) (*store.WorkerSession, error) {
	found, err := optional(u.SeeSession(ctx, store.SeeSessionParams{Worker: name, Session: session, LastSeenAt: u.now}))
	if err == nil && found == nil {
		return nil, ErrSessionOver
	}
	return found, err
}

// Asking notes that a session asks for work, and returns the session.
func (s *Service) Asking(ctx context.Context, name, session string) (*store.WorkerSession, error) {
	var found *store.WorkerSession
	err := s.change(ctx, func(ctx context.Context, u *unit) (err error) {
		found, err = u.see(ctx, name, session)
		return err
	})
	return found, err
}

func (s *Service) givenMessage(job *store.JobActive) (worker.GivenJob, error) {
	rules, err := s.rules(job.Kind)
	if err != nil {
		return worker.GivenJob{}, err
	}
	return worker.GivenJob{
		Job: job.PublicID, Attempt: job.Attempt, Kind: job.Kind, Pool: job.Pool, Input: job.Input,
		TimeLimitS: new(rules.Limits.Run.Std().Seconds()), Traceparent: job.Traceparent,
	}, nil
}

// belongs says whether an attempt is the job's present one, and this session's.
func belongs(job *store.JobActive, session *store.WorkerSession, attempt int) bool {
	return job != nil && job.Attempt == attempt && job.SessionID != nil && *job.SessionID == session.ID
}

// Started lets a worker begin an attempt, if it is still its own.
func (s *Service) Started(ctx context.Context, name string, call worker.Started) (worker.AttemptVerdict, error) {
	answer := worker.AttemptVerdict{Job: call.Job, Attempt: call.Attempt, Verdict: worker.Over}
	err := s.change(ctx, func(ctx context.Context, u *unit) error {
		session, err := u.see(ctx, name, call.Session)
		if err != nil {
			return err
		}
		job, err := optional(u.LockActive(ctx, call.Job))
		if err != nil {
			return err
		}
		if !belongs(job, session, call.Attempt) {
			return nil
		}
		if job.StopReason != nil {
			answer.Verdict = worker.Stop
			return nil
		}
		answer.Verdict = worker.GoOn
		if job.State == store.Running {
			return nil // a repeat
		}
		start(job, u.now)
		if err := u.saveAttempt(ctx, job, name, store.AttemptRunning, nil); err != nil {
			return err
		}
		if err := u.changed(ctx, job, store.Given, store.Running, nil, nil); err != nil {
			return err
		}
		return u.save(ctx, job)
	})
	return answer, err
}

// saveAttempt saves the job's present attempt as the job has it now.
func (u *unit) saveAttempt(ctx context.Context, job *store.JobActive, name string, state store.AttemptState, failure *Failure) error {
	row := store.SaveAttemptParams{
		JobID: job.ID, Number: job.Attempt, Worker: name, State: state, GivenAt: *job.GivenAt, StartedAt: job.StartedAt,
	}
	if state != store.AttemptGiven && state != store.AttemptRunning {
		row.EndedAt = &u.now
	}
	if failure != nil {
		row.FailureReason = &failure.Reason
		if failure.Message != "" {
			row.FailureMessage = &failure.Message
		}
	}
	if err := u.SaveAttempt(ctx, row); err != nil {
		return fmt.Errorf("save the attempt: %w", err)
	}
	return nil
}

// Report takes a worker's sign of life and its progress marks, and says what to
// do with each attempt it named.
func (s *Service) Report(ctx context.Context, name string, report worker.Report) (worker.Verdicts, error) {
	answer := worker.Verdicts{Attempts: make([]worker.AttemptVerdict, 0, len(report.Attempts))}
	err := s.change(ctx, func(ctx context.Context, u *unit) error {
		answer.Attempts = answer.Attempts[:0]
		session, err := u.see(ctx, name, report.Session)
		if err != nil || len(report.Attempts) == 0 {
			return err
		}
		ids := make([]string, 0, len(report.Attempts))
		for _, attempt := range report.Attempts {
			ids = append(ids, attempt.Job)
		}
		found, err := u.LockActives(ctx, ids)
		if err != nil {
			return fmt.Errorf("lock the jobs: %w", err)
		}
		active := make(map[string]*store.JobActive, len(found))
		for i := range found {
			active[found[i].PublicID] = &found[i]
		}
		marks := newMarks{of: make(map[int64]*store.JobActive), events: store.AddMarksParams{Now: u.now}}
		for _, attempt := range report.Attempts {
			verdict := worker.AttemptVerdict{Job: attempt.Job, Attempt: attempt.Attempt, Verdict: worker.Over}
			if job := active[attempt.Job]; belongs(job, session, attempt.Attempt) {
				if err := marks.take(job, attempt.Marks); err != nil {
					return err
				}
				verdict.Verdict = worker.GoOn
				if job.StopReason != nil {
					verdict.Verdict = worker.Stop
				}
			}
			answer.Attempts = append(answer.Attempts, verdict)
		}
		return marks.save(ctx, u)
	})
	return answer, err
}

// newMarks are the marks of one report that weren't known yet.
type newMarks struct {
	of     map[int64]*store.JobActive // the jobs that made them
	events store.AddMarksParams
}

// take adds the marks of one attempt, each once.
func (m *newMarks) take(job *store.JobActive, marks []worker.Mark) error {
	slices.SortStableFunc(marks, func(a, b worker.Mark) int { return cmp.Compare(a.Number, b.Number) })
	for _, mark := range marks {
		if mark.Number <= job.LastMarkNumber {
			continue
		}
		data, err := json.Marshal(mark)
		if err != nil {
			return fmt.Errorf("write a mark: %w", err)
		}
		m.events.JobIds = append(m.events.JobIds, job.ID)
		m.events.Attempts = append(m.events.Attempts, job.Attempt)
		m.events.Data = append(m.events.Data, string(data))
		job.Progress, err = json.Marshal(common.Progress{Doing: mark.Doing, Done: mark.Done, Total: mark.Total})
		if err != nil {
			return fmt.Errorf("write the progress: %w", err)
		}
		job.LastMarkNumber = mark.Number
		m.of[job.ID] = job
	}
	return nil
}

func (m *newMarks) save(ctx context.Context, u *unit) error {
	if len(m.of) == 0 {
		return nil
	}
	if err := u.AddMarks(ctx, m.events); err != nil {
		return fmt.Errorf("save the marks: %w", err)
	}
	last := store.SaveMarksParams{Now: u.now}
	for id, job := range m.of {
		last.JobIds = append(last.JobIds, id)
		last.Numbers = append(last.Numbers, job.LastMarkNumber)
		last.Progress = append(last.Progress, string(job.Progress))
	}
	if err := u.SaveMarks(ctx, last); err != nil {
		return fmt.Errorf("save the progress: %w", err)
	}
	return nil
}

// Finish takes the end of an attempt from its worker. The first one counts; a
// repeat changes nothing.
func (s *Service) Finish(ctx context.Context, name string, call worker.Finish) error {
	if call.Result != nil && len(*call.Result) > maxPayload {
		return invalidf("the result is over %d bytes", maxPayload)
	}
	return s.change(ctx, func(ctx context.Context, u *unit) error {
		session, err := u.see(ctx, name, call.Session)
		if err != nil {
			return err
		}
		job, err := u.lockWithKey(ctx, call.Job)
		if err != nil {
			return err
		}
		if !belongs(job, session, call.Attempt) {
			return u.finishedBefore(ctx, call.Job, call.Attempt, name)
		}
		return s.endAttempt(ctx, u, job, name, endingOf(call))
	})
}

func endingOf(call worker.Finish) Ending {
	ending := Ending{Retry: call.Retry == nil || *call.Retry}
	if call.Failure != nil {
		ending.Failure.Reason = call.Failure.Reason
		if call.Failure.Message != nil {
			ending.Failure.Message = *call.Failure.Message
		}
	}
	switch call.Outcome {
	case worker.Done:
		ending.How = Finished
		if call.Result != nil {
			ending.Result = *call.Result
		}
	case worker.Failed:
		ending.How = Broke
	case worker.Stopped:
		ending.How = Stopped
	}
	return ending
}

// finishedBefore tells a repeat of a finish that counted from a finish that
// comes too late.
func (u *unit) finishedBefore(ctx context.Context, id string, number int, name string) error {
	job, err := u.jobMessage(ctx, id)
	if err != nil {
		return err
	}
	for _, attempt := range job.Attempts {
		if attempt.Number == number && attempt.Worker == name && endedByWorker(attempt) {
			return nil
		}
	}
	return ErrAttemptOver
}

func endedByWorker(attempt client.Attempt) bool {
	return attempt.EndedAt != nil && attempt.State != string(store.AttemptLost)
}

// endAttempt closes the job's present attempt and does what follows from it.
func (s *Service) endAttempt(ctx context.Context, u *unit, job *store.JobActive, name string, ending Ending) error {
	rules, err := s.rules(job.Kind)
	if err != nil {
		return err
	}
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return fmt.Errorf("list the holders: %w", err)
	}
	needed, _ := split(holders)
	// The attempt's row needs the times that end clears.
	before := *job
	outcome := end(job, rules, ending, len(needed) > 0, u.now)
	if err := u.saveAttempt(ctx, &before, name, outcome.Attempt, outcome.Failure); err != nil {
		return err
	}
	if outcome.Job != store.Waiting {
		result := ending.Result
		if outcome.Job != store.Done {
			result = nil
		} else if result == nil {
			result = json.RawMessage("{}")
		}
		return u.finish(ctx, job, outcome.Job, outcome.Failure, result)
	}
	if err := u.changed(ctx, job, before.State, store.Waiting, outcome.Failure, nil); err != nil {
		return err
	}
	if !outcome.wait && job.FairnessKey != nil {
		// The turn came to nothing, so it didn't count, unless the key had another since.
		err := u.GiveTurnBack(ctx, store.GiveTurnBackParams{Pool: job.Pool, FairnessKey: turnPrefix + *job.FairnessKey, ServedAt: *before.GivenAt})
		if err != nil {
			return fmt.Errorf("give the turn back: %w", err)
		}
	}
	u.queue(job.Pool)
	return u.save(ctx, job)
}

// Bye ends a session. Attempts it still has are lost at once.
func (s *Service) Bye(ctx context.Context, name string, bye worker.Bye) error {
	var left []store.JobActive
	err := s.change(ctx, func(ctx context.Context, u *unit) error {
		session, err := optional(u.EndSession(ctx, store.EndSessionParams{Worker: name, Session: bye.Session, LastSeenAt: u.now}))
		if err != nil {
			return err
		}
		if session == nil {
			return ErrSessionOver
		}
		left, err = u.JobsOfSession(ctx, &session.ID)
		if err != nil {
			return fmt.Errorf("list the session's jobs: %w", err)
		}
		return nil
	})
	if err != nil {
		return err
	}
	// If this stops halfway, the timers find the rest: jobs without a live worker.
	for _, job := range left {
		if err := s.loseWithoutWorker(ctx, job.PublicID); err != nil {
			return err
		}
	}
	return nil
}

// loseWithoutWorker ends an attempt whose session isn't live any more.
func (s *Service) loseWithoutWorker(ctx context.Context, id string) error {
	return s.change(ctx, func(ctx context.Context, u *unit) error {
		job, err := u.lockWithKey(ctx, id)
		if err != nil || job == nil || job.SessionID == nil {
			return err
		}
		live, err := u.SessionIsLive(ctx, *job.SessionID)
		if err != nil {
			return fmt.Errorf("look at the session: %w", err)
		}
		if live {
			return nil // it came back in time
		}
		return s.lose(ctx, u, job, ReasonLost)
	})
}

func (s *Service) lose(ctx context.Context, u *unit, job *store.JobActive, reason string) error {
	name, err := u.workerOf(ctx, job)
	if err != nil {
		return err
	}
	return s.endAttempt(ctx, u, job, name, Ending{How: Lost, Failure: Failure{Reason: reason}})
}

func (u *unit) workerOf(ctx context.Context, job *store.JobActive) (string, error) {
	attempts, err := u.Attempts(ctx, job.ID)
	if err != nil {
		return "", fmt.Errorf("list the attempts: %w", err)
	}
	if len(attempts) == 0 {
		return "", fmt.Errorf("job %s has a worker but no attempt", job.PublicID)
	}
	return attempts[len(attempts)-1].Worker, nil
}

// Timers do what the time calls for, while this server is active.
type Timers struct {
	service *Service
	// hearing is since when workers can be heard without a break.
	hearing time.Time
	last    time.Time
}

// longestPause is the longest time between two sweeps that still counts as
// having listened all along.
const longestPause = 5 * time.Second

// NewTimers returns the timers of a server that becomes active now.
func (s *Service) NewTimers() *Timers {
	now := s.clock.Now()
	return &Timers{service: s, hearing: now, last: now}
}

// Sweep looks at everything time limits apply to, and is to be called every
// second or so. If it wasn't for longer, this program stood still and heard
// nobody, so silence counts from now on.
func (t *Timers) Sweep(ctx context.Context) error {
	now := t.service.clock.Now()
	if now.Sub(t.last) > longestPause {
		t.hearing = now
	}
	t.last = now
	return t.service.sweep(ctx, t.hearing)
}

// sweep notices lost workers, stuck jobs and attempts that never started, and
// drops jobs that expired. hearing is since when workers can be heard.
func (s *Service) sweep(ctx context.Context, hearing time.Time) error {
	now := s.clock.Now()
	queries := store.New(s.pool)
	var problems []error
	attend := func(id string, err error) {
		if err != nil {
			// One job that can't be handled mustn't keep the others from it.
			problems = append(problems, fmt.Errorf("job %s: %w", id, err))
		}
	}

	looking, cancel := store.Limited(ctx)
	defer cancel()
	if lostAfter := s.config.Workers.LostAfter.Std(); now.Sub(hearing) >= lostAfter {
		if _, err := queries.LoseSilentSessions(looking, now.Add(-lostAfter)); err != nil {
			return fmt.Errorf("look for silent workers: %w", err)
		}
	}
	orphans, err := queries.JobsWithoutLiveWorker(looking)
	if err != nil {
		return fmt.Errorf("look for jobs without a worker: %w", err)
	}
	watched, err := queries.JobsUnderTimeLimits(looking, now)
	if err != nil {
		return fmt.Errorf("look for passed time limits: %w", err)
	}
	for _, id := range orphans {
		attend(id, s.loseWithoutWorker(ctx, id))
	}

	for _, row := range watched {
		rules, err := s.rules(row.Kind)
		if err != nil {
			attend(row.PublicID, err)
			continue
		}
		job := &store.JobActive{
			State: row.State, GivenAt: row.GivenAt, StartedAt: row.StartedAt, LastMarkAt: row.LastMarkAt,
			StopReason: row.StopReason, StopAskedAt: row.StopAskedAt, ExpiresAt: row.ExpiresAt,
		}
		if overdue(job, rules, now, hearing) != NothingDue {
			attend(row.PublicID, s.enforce(ctx, row.PublicID, hearing))
		}
	}
	return errors.Join(problems...)
}

// enforce looks at a job again, now locked, and does what its time limit asks.
func (s *Service) enforce(ctx context.Context, id string, hearing time.Time) error {
	return s.change(ctx, func(ctx context.Context, u *unit) error {
		job, err := u.lockWithKey(ctx, id)
		if err != nil || job == nil {
			return err
		}
		rules, err := s.rules(job.Kind)
		if err != nil {
			return err
		}
		switch overdue(job, rules, u.now, hearing) {
		case StopStuck:
			return u.requestStop(ctx, job, store.StopStuck)
		case StopTooLong:
			return u.requestStop(ctx, job, store.StopTimeLimit)
		case EndNotStarted:
			return s.lose(ctx, u, job, ReasonNotStarted)
		case EndNotStopped:
			return s.lose(ctx, u, job, string(*job.StopReason))
		case DropExpired:
			return u.finish(ctx, job, store.Cancelled, &Failure{Reason: ReasonExpired}, nil)
		case NothingDue:
		}
		return nil
	})
}
