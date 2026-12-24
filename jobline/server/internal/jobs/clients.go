package jobs

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
)

const (
	// maxPayload is the largest input or result. Both are handed around whole, so
	// anything large belongs in the project's own storage.
	maxPayload = 64 << 10

	defaultPage = 100
	maxPage     = 500
	// rerunAtOnce is how many failed jobs one call looks at.
	rerunAtOnce = 100
)

// Enqueue finds or makes the job of a kind and key for a holder, and says
// whether it made one.
func (s *Service) Enqueue(ctx context.Context, wanted client.NewJob) (job client.Job, made bool, err error) {
	rules, err := s.rules(wanted.Kind)
	if err != nil {
		return client.Job{}, false, err
	}
	pool, err := choosePool(wanted, rules)
	if err != nil {
		return client.Job{}, false, err
	}
	if len(wanted.Input) > maxPayload {
		return client.Job{}, false, invalidf("the input is over %d bytes", maxPayload)
	}

	err = s.change(ctx, func(u *unit) error {
		// From here to the end, nothing else happens to this key.
		if err := u.LockKey(ctx, store.LockKeyParams{Kind: wanted.Kind, Key: wanted.Key}); err != nil {
			return fmt.Errorf("lock the key: %w", err)
		}
		active, err := optional(u.LockActiveByKey(ctx, store.LockActiveByKeyParams{Kind: wanted.Kind, Key: wanted.Key}))
		if err != nil {
			return err
		}
		if active != nil {
			job, err = u.join(ctx, active, wanted, rules)
			return err
		}
		before, err := optional(u.FindHistoryHeldBy(ctx, store.FindHistoryHeldByParams{Kind: wanted.Kind, Key: wanted.Key, Holder: wanted.Holder}))
		if err != nil {
			return err
		}
		if before != nil {
			job, err = finishedMessage(before)
			return err
		}
		if rules.SameKey == config.Reuse {
			done, err := optional(u.FindDone(ctx, store.FindDoneParams{Kind: wanted.Kind, Key: wanted.Key}))
			if err != nil {
				return err
			}
			if done != nil {
				job, err = u.reuse(ctx, done, wanted.Holder)
				return err
			}
		}
		made = true
		job, err = u.make(ctx, wanted, pool)
		return err
	})
	return job, made, err
}

func choosePool(wanted client.NewJob, rules config.Kind) (string, error) {
	switch {
	case wanted.Pool == nil && len(rules.Pools) == 1:
		return rules.Pools[0], nil
	case wanted.Pool == nil:
		return "", invalidf("kind %s runs in several pools (%s): name one", wanted.Kind, strings.Join(rules.Pools, ", "))
	case !rules.AllowsPool(*wanted.Pool):
		return "", invalidf("kind %s doesn't run in pool %s", wanted.Kind, *wanted.Pool)
	default:
		return *wanted.Pool, nil
	}
}

func (u *unit) make(ctx context.Context, wanted client.NewJob, pool string) (client.Job, error) {
	var traceparent *string
	if present := telemetry.Traceparent(ctx); present != "" {
		traceparent = &present
	}
	job, err := u.InsertActive(ctx, store.InsertActiveParams{
		PublicID: newID("j"), Kind: wanted.Kind, Key: wanted.Key, Pool: pool, FairnessKey: wanted.FairnessKey,
		Size: wanted.Size, Input: wanted.Input, Traceparent: traceparent, CreatedAt: u.now, ExpiresAt: wanted.ExpiresAt,
	})
	if err != nil {
		return client.Job{}, fmt.Errorf("save the new job: %w", err)
	}
	if err := u.welcome(ctx, &job, wanted.Holder, "created"); err != nil {
		return client.Job{}, err
	}
	u.queue(pool)
	return u.activeMessage(ctx, &job)
}

// join gives an active job one more holder. For a holder it knows, nothing
// changes.
func (u *unit) join(ctx context.Context, job *store.JobActive, wanted client.NewJob, rules config.Kind) (client.Job, error) {
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return client.Job{}, fmt.Errorf("list the holders: %w", err)
	}
	if containsHolder(holders, wanted.Holder) {
		return u.activeMessage(ctx, job)
	}
	wantAgain(job)
	job.ExpiresAt = laterExpiry(job.ExpiresAt, wanted.ExpiresAt)
	if wanted.Pool != nil && job.State == store.Waiting && rules.AllowsMove(job.Pool, *wanted.Pool) {
		if err := u.note(ctx, job.ID, job.Attempt, "moved", map[string]any{"from": job.Pool, "to": *wanted.Pool}); err != nil {
			return client.Job{}, err
		}
		job.Pool = *wanted.Pool
		u.queue(job.Pool)
	}
	if err := u.welcome(ctx, job, wanted.Holder, "joined"); err != nil {
		return client.Job{}, err
	}
	return u.activeMessage(ctx, job)
}

// welcome adds a holder to an active job, saves the job, and tells the new
// holder where it stands.
func (u *unit) welcome(ctx context.Context, job *store.JobActive, holder, how string) error {
	if err := u.AddHolder(ctx, store.AddHolderParams{JobID: job.ID, Holder: holder, Since: u.now}); err != nil {
		return fmt.Errorf("save the holder: %w", err)
	}
	if err := u.note(ctx, job.ID, job.Attempt, how, map[string]any{"holder": holder}); err != nil {
		return err
	}
	job.Sequence++
	if err := u.save(ctx, job); err != nil {
		return err
	}
	n := aboutActive(ctx, job, job.State)
	n.holders, n.traceparent = []string{holder}, telemetry.Traceparent(ctx)
	if job.State == store.Waiting {
		n.nextTryAt = job.NextTryAt
	}
	return u.tell(ctx, n)
}

// reuse gives a finished job one more holder, who hears of its result.
func (u *unit) reuse(ctx context.Context, done *store.JobHistory, holder string) (client.Job, error) {
	job, err := u.AddHolderToHistory(ctx, store.AddHolderToHistoryParams{ID: done.ID, FinishedAt: done.FinishedAt, Holder: holder})
	if err != nil {
		return client.Job{}, fmt.Errorf("save the holder: %w", err)
	}
	if err := u.note(ctx, job.ID, job.Attempt, "reused", map[string]any{"holder": holder}); err != nil {
		return client.Job{}, err
	}
	err = u.tell(ctx, news{
		job: job.ID, publicID: job.PublicID, kind: job.Kind, key: job.Key, holders: []string{holder},
		sequence: job.Sequence, to: job.State, attempt: job.Attempt, result: job.Result,
		traceparent: telemetry.Traceparent(ctx),
	})
	if err != nil {
		return client.Job{}, err
	}
	return finishedMessage(&job)
}

// laterExpiry returns the later of two expiries, where none is the latest.
func laterExpiry(a, b *time.Time) *time.Time {
	if a == nil || b == nil {
		return nil
	}
	if a.After(*b) {
		return a
	}
	return b
}

// Get returns a job, wherever it is in its life.
func (s *Service) Get(ctx context.Context, id string) (client.Job, error) {
	var job client.Job
	// One snapshot, so that a job on its way to the history isn't missed.
	snapshot := pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly}
	err := pgx.BeginTxFunc(ctx, s.pool, snapshot, func(tx pgx.Tx) error {
		u := &unit{Queries: store.New(tx)}
		active, err := optional(u.FindActive(ctx, id))
		if err != nil {
			return err
		}
		if active != nil {
			job, err = u.activeMessage(ctx, active)
			return err
		}
		job, err = u.finishedJob(ctx, id)
		return err
	})
	if err != nil {
		return client.Job{}, fmt.Errorf("get job: %w", err)
	}
	return job, nil
}

// Release notes that a holder no longer needs a job. When nobody does, the job
// is cancelled, or asked to stop if a worker has it.
func (s *Service) Release(ctx context.Context, id, holder string) (client.Job, error) {
	var job client.Job
	err := s.change(ctx, func(u *unit) error {
		active, err := u.lockWithKey(ctx, id)
		if err != nil {
			return err
		}
		if active == nil {
			job, err = u.finishedJob(ctx, id)
			return err
		}
		if err := u.letGo(ctx, active, holder); err != nil {
			return err
		}
		job, err = u.jobMessage(ctx, id)
		return err
	})
	return job, err
}

func (u *unit) letGo(ctx context.Context, job *store.JobActive, holder string) error {
	released, err := u.ReleaseHolder(ctx, store.ReleaseHolderParams{JobID: job.ID, Holder: holder, ReleasedAt: &u.now})
	if err != nil {
		return fmt.Errorf("release the holder: %w", err)
	}
	if released == 0 {
		return nil
	}
	if err := u.note(ctx, job.ID, job.Attempt, "released", map[string]any{"holder": holder}); err != nil {
		return err
	}
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return fmt.Errorf("list the holders: %w", err)
	}
	if needed, _ := split(holders); len(needed) > 0 {
		return nil
	}
	if job.State == store.Waiting {
		return u.finish(ctx, job, store.Cancelled, &Failure{Reason: ReasonReleased}, nil)
	}
	return u.requestStop(ctx, job, store.StopReleased)
}

// requestStop asks the worker of a job to stop; it hears it with its next report.
func (u *unit) requestStop(ctx context.Context, job *store.JobActive, reason store.StopReason) error {
	askToStop(job, reason, u.now)
	if err := u.note(ctx, job.ID, job.Attempt, "stop_asked", map[string]any{"reason": reason}); err != nil {
		return err
	}
	return u.save(ctx, job)
}

// lockWithKey locks an active job and its key, in the order everything does. It
// returns nil when the job isn't active.
func (u *unit) lockWithKey(ctx context.Context, id string) (*store.JobActive, error) {
	seen, err := optional(u.FindActive(ctx, id))
	if seen == nil || err != nil {
		return nil, err
	}
	if err := u.LockKey(ctx, store.LockKeyParams{Kind: seen.Kind, Key: seen.Key}); err != nil {
		return nil, fmt.Errorf("lock the key: %w", err)
	}
	return optional(u.LockActive(ctx, id))
}

// Rerun puts a failed job back in its queue. A job that isn't failed, or failed
// later than the caller knows, stays as it is.
func (s *Service) Rerun(ctx context.Context, id string, call client.Rerun) (client.Job, error) {
	var job client.Job
	err := s.change(ctx, func(u *unit) error {
		if _, err := s.rerun(ctx, u, id, call.By, call.FailedUntil, call.Pool); err != nil {
			return err
		}
		var err error
		job, err = u.jobMessage(ctx, id)
		return err
	})
	return job, err
}

// RerunFailed puts the failed jobs that match back in their queues, each in a
// transaction of its own.
func (s *Service) RerunFailed(ctx context.Context, call client.RerunMany) (client.Reran, error) {
	answer := client.Reran{Jobs: []string{}, Left: []string{}}
	after, err := readCursor(call.Cursor)
	if err != nil {
		return answer, err
	}
	failed, err := store.New(s.pool).OldestFailed(ctx, store.OldestFailedParams{
		Kind: call.Kind, Reason: call.Reason, Pool: call.Pool, FailedFrom: call.FailedFrom, FailedUntil: call.FailedUntil,
		AfterAt: after.at, AfterID: after.id, AtMost: rerunAtOnce,
	})
	if err != nil {
		return answer, fmt.Errorf("list the failed jobs: %w", err)
	}
	for _, job := range failed {
		var reran bool
		err := s.change(ctx, func(u *unit) (err error) {
			reran, err = s.rerun(ctx, u, job.PublicID, call.By, call.FailedUntil, call.ToPool)
			return err
		})
		if _, invalid := errors.AsType[*InvalidError](err); err != nil && !invalid {
			return answer, err
		}
		if reran {
			answer.Jobs = append(answer.Jobs, job.PublicID)
		} else {
			answer.Left = append(answer.Left, job.PublicID)
		}
	}
	if len(failed) == rerunAtOnce {
		last := failed[len(failed)-1]
		answer.Next = new(writeCursor(last.FinishedAt, last.ID))
	}
	return answer, nil
}

func (s *Service) rerun(ctx context.Context, u *unit, id, by string, until time.Time, toPool *string) (bool, error) {
	failed, err := optional(u.FindHistory(ctx, id))
	if err != nil {
		return false, err
	}
	if failed == nil || failed.State != store.Failed || failed.FinishedAt.After(until) {
		return false, nil
	}
	rules, err := s.rules(failed.Kind)
	if err != nil {
		return false, err
	}
	pool := failed.Pool
	if toPool != nil {
		pool = *toPool
	}
	if !rules.AllowsPool(pool) {
		return false, invalidf("kind %s doesn't run in pool %s", failed.Kind, pool)
	}

	if err := u.LockKey(ctx, store.LockKeyParams{Kind: failed.Kind, Key: failed.Key}); err != nil {
		return false, fmt.Errorf("lock the key: %w", err)
	}
	other, err := optional(u.LockActiveByKey(ctx, store.LockActiveByKeyParams{Kind: failed.Kind, Key: failed.Key}))
	if other != nil || err != nil {
		return false, err
	}
	taken, err := u.DeleteHistory(ctx, store.DeleteHistoryParams{ID: failed.ID, FinishedAt: failed.FinishedAt})
	if err != nil {
		return false, fmt.Errorf("take the job out of the history: %w", err)
	}
	if taken == 0 {
		return false, nil // another call was faster, and the job has finished again since
	}
	return true, u.revive(ctx, failed, pool, by)
}

// revive makes a finished job active again, with its holders and attempts.
func (u *unit) revive(ctx context.Context, old *store.JobHistory, pool, by string) error {
	job, err := u.ReviveActive(ctx, store.ReviveActiveParams{
		ID: old.ID, PublicID: old.PublicID, Kind: old.Kind, Key: old.Key, Pool: pool, FairnessKey: old.FairnessKey,
		Size: old.Size, Input: old.Input, Traceparent: old.Traceparent, CreatedAt: old.CreatedAt, QueuedAt: u.now,
		Sequence: old.Sequence, Attempt: old.Attempt,
	})
	if err != nil {
		return fmt.Errorf("make the job active again: %w", err)
	}
	add := func(names []string, releasedAt *time.Time) error {
		for _, name := range names {
			err := u.AddHolder(ctx, store.AddHolderParams{JobID: job.ID, Holder: name, Since: u.now, ReleasedAt: releasedAt})
			if err != nil {
				return fmt.Errorf("save the holder: %w", err)
			}
		}
		return nil
	}
	if err := errors.Join(add(old.Holders, nil), add(old.Released, &old.FinishedAt)); err != nil {
		return err
	}
	var attempts []client.Attempt
	if err := json.Unmarshal(old.Attempts, &attempts); err != nil {
		return fmt.Errorf("read the attempts: %w", err)
	}
	for _, attempt := range attempts {
		if err := u.SaveAttempt(ctx, attemptRow(job.ID, attempt)); err != nil {
			return fmt.Errorf("save the attempt: %w", err)
		}
	}
	if err := u.note(ctx, job.ID, job.Attempt, "rerun", map[string]any{"by": by}); err != nil {
		return err
	}
	if err := u.changed(ctx, &job, old.State, store.Waiting, nil, nil); err != nil {
		return err
	}
	u.queue(pool)
	return u.save(ctx, &job)
}

func attemptRow(job int64, attempt client.Attempt) store.SaveAttemptParams {
	row := store.SaveAttemptParams{
		JobID: job, Number: attempt.Number, Worker: attempt.Worker, State: store.AttemptState(attempt.State),
		GivenAt: attempt.GivenAt, StartedAt: attempt.StartedAt, EndedAt: attempt.EndedAt,
	}
	if attempt.Failure != nil {
		row.FailureReason, row.FailureMessage = &attempt.Failure.Reason, attempt.Failure.Message
	}
	return row
}

// Failed lists the failed jobs that match, latest first.
func (s *Service) Failed(ctx context.Context, filter client.ListFailedParams) (client.FailedPage, error) {
	page := client.FailedPage{Jobs: []client.Job{}}
	limit := defaultPage
	if filter.Limit != nil {
		limit = *filter.Limit
	}
	if limit < 1 || limit > maxPage {
		return page, invalidf("limit is from 1 to %d", maxPage)
	}
	before, err := readCursor(filter.Cursor)
	if err != nil {
		return page, err
	}
	found, err := store.New(s.pool).ListFailed(ctx, store.ListFailedParams{
		Kind: filter.Kind, Reason: filter.Reason, Pool: filter.Pool, FailedFrom: filter.FailedFrom,
		FailedUntil: filter.FailedUntil, BeforeAt: before.at, BeforeID: before.id, AtMost: limit,
	})
	if err != nil {
		return page, fmt.Errorf("list the failed jobs: %w", err)
	}
	for i := range found {
		job, err := finishedMessage(&found[i])
		if err != nil {
			return page, err
		}
		page.Jobs = append(page.Jobs, job)
	}
	if len(found) == limit {
		last := found[len(found)-1]
		page.Next = new(writeCursor(last.FinishedAt, last.ID))
	}
	return page, nil
}

// cursor is a place in the list of finished jobs.
type cursor struct {
	at *time.Time
	id *int64
}

func writeCursor(at time.Time, id int64) string {
	return base64.RawURLEncoding.EncodeToString(fmt.Appendf(nil, "%d %d", at.UnixMicro(), id))
}

func readCursor(text *string) (cursor, error) {
	if text == nil {
		return cursor{}, nil
	}
	raw, err := base64.RawURLEncoding.DecodeString(*text)
	if err != nil {
		return cursor{}, invalidf("this cursor isn't one of ours")
	}
	var micros, id int64
	if _, err := fmt.Sscanf(string(raw), "%d %d", &micros, &id); err != nil {
		return cursor{}, invalidf("this cursor isn't one of ours")
	}
	return cursor{at: new(time.UnixMicro(micros).UTC()), id: &id}, nil
}

// jobMessage reads a job as it is now, inside the transaction.
func (u *unit) jobMessage(ctx context.Context, id string) (client.Job, error) {
	active, err := optional(u.FindActive(ctx, id))
	if err != nil {
		return client.Job{}, err
	}
	if active != nil {
		return u.activeMessage(ctx, active)
	}
	return u.finishedJob(ctx, id)
}

func (u *unit) finishedJob(ctx context.Context, id string) (client.Job, error) {
	finished, err := optional(u.FindHistory(ctx, id))
	if err != nil {
		return client.Job{}, err
	}
	if finished == nil {
		return client.Job{}, ErrNotFound
	}
	return finishedMessage(finished)
}

func (u *unit) activeMessage(ctx context.Context, job *store.JobActive) (client.Job, error) {
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return client.Job{}, fmt.Errorf("list the holders: %w", err)
	}
	attempts, err := u.Attempts(ctx, job.ID)
	if err != nil {
		return client.Job{}, fmt.Errorf("list the attempts: %w", err)
	}
	progress, err := progressMessage(job.Progress)
	if err != nil {
		return client.Job{}, err
	}
	needed, _ := split(holders)
	return client.Job{
		Id: job.PublicID, Kind: job.Kind, Key: job.Key, State: client.JobState(job.State), Pool: job.Pool,
		Holders: needed, Input: job.Input, FairnessKey: job.FairnessKey, Size: job.Size,
		Stopping: job.StopReason != nil, NextTryAt: job.NextTryAt, Progress: progress, Attempts: attemptMessages(attempts),
		Times: client.JobTimes{CreatedAt: job.CreatedAt, QueuedAt: job.QueuedAt, GivenAt: job.GivenAt, StartedAt: job.StartedAt},
	}, nil
}

func finishedMessage(job *store.JobHistory) (client.Job, error) {
	message := client.Job{
		Id: job.PublicID, Kind: job.Kind, Key: job.Key, State: client.JobState(job.State), Pool: job.Pool,
		Holders: job.Holders, Input: job.Input, FairnessKey: job.FairnessKey, Size: job.Size,
		Times: client.JobTimes{
			CreatedAt: job.CreatedAt, QueuedAt: job.QueuedAt, GivenAt: job.GivenAt, StartedAt: job.StartedAt,
			FinishedAt: &job.FinishedAt,
		},
	}
	if err := json.Unmarshal(job.Attempts, &message.Attempts); err != nil {
		return client.Job{}, fmt.Errorf("read the attempts: %w", err)
	}
	var err error
	if message.Progress, err = progressMessage(job.Progress); err != nil {
		return client.Job{}, err
	}
	if job.Result != nil {
		message.Result = new(json.RawMessage(job.Result))
	}
	if job.FailureReason != nil {
		message.Failure = &common.Failure{Reason: *job.FailureReason, Message: job.FailureMessage}
	}
	return message, nil
}

func progressMessage(raw []byte) (*common.Progress, error) {
	if raw == nil {
		return nil, nil //nolint:nilnil // a job without progress is not an error
	}
	progress := &common.Progress{}
	if err := json.Unmarshal(raw, progress); err != nil {
		return nil, fmt.Errorf("read the progress: %w", err)
	}
	return progress, nil
}
