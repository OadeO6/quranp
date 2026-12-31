package jobs

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
)

// Signals are called after a change is saved. They only say where to look, so
// losing one costs time and never a job.
type Signals interface {
	// JobsWaiting says that a pool may have work to hand out.
	JobsWaiting(pool string)
	// EventsWaiting says that the outbox has something to deliver.
	EventsWaiting()
}

// Service changes and reads jobs. Each of its operations that changes something
// is one transaction.
type Service struct {
	pool *pgxpool.Pool
	// pulse has connections of its own for the workers' signs of life and for the look
	// for those that give none. Only short steps go that way, so neither waits for other
	// work: no worker is lost because this server was busy, and none goes unnoticed.
	pulse   *pgxpool.Pool
	config  *config.Config
	clock   clock.Clock
	signals Signals
	// How many jobs are settled, and dropped, in one transaction.
	settling, dropping pace
}

// NewService returns a Service that works on a database. pulse is the same database,
// for what mustn't wait for other work.
func NewService(pool, pulse *pgxpool.Pool, config *config.Config, clock clock.Clock, signals Signals) *Service {
	return &Service{
		pool: pool, pulse: pulse, config: config, clock: clock, signals: signals,
		settling: pace{most: settleAtOnce}, dropping: pace{most: dropAtOnce},
	}
}

// ErrNotFound says that there is no such job.
var ErrNotFound = errors.New("there is no such job")

// InvalidError is a call that fits the contract but not the configuration.
type InvalidError struct{ Message string }

func (e *InvalidError) Error() string { return e.Message }

func invalidf(format string, args ...any) error {
	return &InvalidError{Message: fmt.Sprintf(format, args...)}
}

// CheckConfig says whether the configuration still knows every kind and pool of
// the active jobs. Without them those jobs could never run.
func (s *Service) CheckConfig(ctx context.Context) error {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	inUse, err := store.New(s.pool).ActiveKindsAndPools(ctx)
	if err != nil {
		return fmt.Errorf("list the kinds in use: %w", err)
	}
	var problems []error
	for _, use := range inUse {
		if !s.config.Kinds[use.Kind].AllowsPool(use.Pool) {
			problems = append(problems, fmt.Errorf("%d active jobs of kind %s in pool %s, which the configuration doesn't allow", use.Jobs, use.Kind, use.Pool))
		}
	}
	return errors.Join(problems...)
}

func (s *Service) rules(kind string) (config.Kind, error) {
	rules, ok := s.config.Kinds[kind]
	if !ok {
		return config.Kind{}, invalidf("there is no kind %s", kind)
	}
	return rules, nil
}

// unit is one transaction, with the one time it happens at and whom to signal
// once it is saved.
type unit struct {
	*store.Queries
	now    time.Time
	queues []string
	told   bool
	// together collects what is written, in a transaction about many jobs.
	together *together
}

func (s *Service) change(ctx context.Context, do func(context.Context, *unit) error) error {
	u := &unit{now: s.clock.Now()}
	err := store.InTx(ctx, s.pool, func(ctx context.Context, queries *store.Queries) error {
		u.Queries = queries
		return do(ctx, u)
	})
	if err != nil {
		return err
	}
	for _, pool := range u.queues {
		s.signals.JobsWaiting(pool)
	}
	if u.told {
		s.signals.EventsWaiting()
	}
	return nil
}

func (u *unit) queue(pool string) { u.queues = append(u.queues, pool) }

// note records something that happened to a job.
func (u *unit) note(ctx context.Context, job int64, attempt int, kind string, data map[string]any) error {
	body, err := json.Marshal(data)
	if err != nil {
		return fmt.Errorf("write the event %s: %w", kind, err)
	}
	row := store.AddEventParams{JobID: job, Attempt: attempt, Kind: kind, At: u.now, Data: body}
	if u.together != nil {
		u.together.note(row)
		return nil
	}
	if err := u.AddEvent(ctx, row); err != nil {
		return fmt.Errorf("save the event %s: %w", kind, err)
	}
	return nil
}

// news is what the holders of a job are told.
type news struct {
	job         int64
	publicID    string
	kind, key   string
	holders     []string
	sequence    int
	from        store.State // empty when a new holder hears where the job stands
	to          store.State
	attempt     int
	result      json.RawMessage
	failure     *Failure
	nextTryAt   *time.Time
	traceparent string
}

// tell puts an event for the holders into the outbox, in this transaction.
func (u *unit) tell(ctx context.Context, n news) error {
	id := newID("e")
	event := client.JobChangedEvent{
		Specversion:     client.N10,
		Id:              id,
		Source:          "jobline",
		Type:            client.JoblineJobChanged,
		Subject:         n.publicID,
		Time:            u.now,
		Datacontenttype: client.Applicationjson,
		Data: client.JobChanged{
			Job: n.publicID, Kind: n.kind, Key: n.key, Holders: n.holders, Sequence: n.sequence,
			To: client.JobState(n.to), Attempt: n.attempt, Failure: failureMessage(n.failure), NextTryAt: n.nextTryAt,
		},
	}
	if n.from != "" {
		event.Data.From = new(client.JobState(n.from))
	}
	if n.result != nil {
		event.Data.Result = &n.result
	}
	if n.traceparent != "" {
		event.Traceparent = &n.traceparent
	}
	body, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("write the event for the holders: %w", err)
	}
	u.told = true
	if u.together != nil {
		u.together.tell(id, n.job, body, event.Traceparent)
		return nil
	}
	err = u.AddToOutbox(ctx, store.AddToOutboxParams{
		EventID: id, JobID: n.job, Body: body, Traceparent: event.Traceparent, CreatedAt: u.now,
	})
	if err != nil {
		return fmt.Errorf("save the event for the holders: %w", err)
	}
	return nil
}

// changed records that an active job went from one state to another, and tells
// its holders. The job must be saved afterwards: its sequence moved on.
func (u *unit) changed(ctx context.Context, job *store.JobActive, from, to store.State, failure *Failure) error {
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return fmt.Errorf("list the holders: %w", err)
	}
	return u.changedFor(ctx, job, holders, from, to, failure, nil)
}

func (u *unit) changedFor(
	ctx context.Context, job *store.JobActive, holders []store.JobHolder, from, to store.State, failure *Failure, result json.RawMessage,
) error {
	data := map[string]any{"from": from, "to": to}
	if failure != nil {
		data["reason"] = failure.Reason
	}
	if err := u.note(ctx, job.ID, job.Attempt, "state_changed", data); err != nil {
		return err
	}
	job.Sequence++
	n := aboutActive(ctx, job, to)
	n.holders, n.from, n.failure, n.result = concerned(holders), from, failure, result
	if to == store.Waiting {
		n.nextTryAt = job.NextTryAt
	}
	return u.tell(ctx, n)
}

func aboutActive(ctx context.Context, job *store.JobActive, to store.State) news {
	return news{
		job: job.ID, publicID: job.PublicID, kind: job.Kind, key: job.Key, sequence: job.Sequence,
		to: to, attempt: job.Attempt, traceparent: traceOf(ctx, job.Traceparent),
	}
}

// traceOf keeps a job's events in the trace of whoever asked for the job, also
// when a timer or a worker without tracing caused them.
func traceOf(ctx context.Context, asked *string) string {
	if asked == nil || telemetry.SameTrace(ctx, *asked) {
		return telemetry.Traceparent(ctx)
	}
	return *asked
}

// concerned names whom an event is for: everyone who needs the job or, once
// nobody does, the last to let go.
func concerned(holders []store.JobHolder) []string {
	needed, _ := split(holders)
	if len(needed) > 0 {
		return needed
	}
	var last time.Time
	for _, holder := range holders {
		if holder.ReleasedAt.After(last) {
			last = *holder.ReleasedAt
		}
	}
	var names []string
	for _, holder := range holders {
		if holder.ReleasedAt.Equal(last) {
			names = append(names, holder.Holder)
		}
	}
	return names
}

// split separates those who need a job from those who let go.
func split(holders []store.JobHolder) (needed, released []string) {
	needed, released = []string{}, []string{}
	for _, holder := range holders {
		if holder.ReleasedAt == nil {
			needed = append(needed, holder.Holder)
		} else {
			released = append(released, holder.Holder)
		}
	}
	return needed, released
}

func (u *unit) save(ctx context.Context, job *store.JobActive) error {
	if u.together != nil {
		u.together.save(job)
		return nil
	}
	err := u.SaveActive(ctx, store.SaveActiveParams{
		ID: job.ID, State: job.State, Pool: job.Pool, ExpiresAt: job.ExpiresAt, NextTryAt: job.NextTryAt,
		Tries: job.Tries, LostFreeUsed: job.LostFreeUsed, Sequence: job.Sequence, Attempt: job.Attempt,
		SessionID: job.SessionID, GivenAt: job.GivenAt, StartedAt: job.StartedAt,
		LastMarkAt: job.LastMarkAt, LastMarkNumber: job.LastMarkNumber, Progress: job.Progress,
		StopReason: job.StopReason, StopAskedAt: job.StopAskedAt,
	})
	if err != nil {
		return fmt.Errorf("save the job: %w", err)
	}
	return nil
}

// finish moves an active job to the history, whole, and tells its holders.
func (u *unit) finish(ctx context.Context, job *store.JobActive, to store.State, failure *Failure, result json.RawMessage) error {
	holders, attempts, err := u.recordOf(ctx, job)
	if err != nil {
		return err
	}
	if err := u.changedFor(ctx, job, holders, job.State, to, failure, result); err != nil {
		return err
	}
	attemptsBody, err := json.Marshal(attemptMessages(attempts))
	if err != nil {
		return fmt.Errorf("write the attempts: %w", err)
	}
	needed, released := split(holders)
	row := store.InsertHistoryParams{
		ID: job.ID, PublicID: job.PublicID, Kind: job.Kind, Key: job.Key, State: to, Pool: job.Pool,
		FairnessKey: job.FairnessKey, Size: job.Size, Input: job.Input, Result: result, Progress: job.Progress,
		Holders: needed, Released: released, Attempts: attemptsBody, Attempt: job.Attempt, Sequence: job.Sequence,
		Traceparent: job.Traceparent, CreatedAt: job.CreatedAt, QueuedAt: job.QueuedAt, GivenAt: job.GivenAt,
		StartedAt: job.StartedAt, FinishedAt: u.now,
	}
	if failure != nil {
		row.FailureReason = &failure.Reason
		if failure.Message != "" {
			row.FailureMessage = &failure.Message
		}
	}
	if u.together != nil {
		u.together.finish(row)
		return nil
	}
	if err := u.InsertHistory(ctx, row); err != nil {
		return fmt.Errorf("save the finished job: %w", err)
	}
	if err := u.DeleteActive(ctx, job.ID); err != nil {
		return fmt.Errorf("take the job off the active ones: %w", err)
	}
	return nil
}

// recordOf returns everybody who asked for an active job, and all its attempts.
func (u *unit) recordOf(ctx context.Context, job *store.JobActive) ([]store.JobHolder, []store.JobAttempt, error) {
	if u.together != nil {
		return u.together.holders[job.ID], u.together.attempts[job.ID], nil
	}
	holders, err := u.Holders(ctx, job.ID)
	if err != nil {
		return nil, nil, fmt.Errorf("list the holders: %w", err)
	}
	attempts, err := u.Attempts(ctx, job.ID)
	if err != nil {
		return nil, nil, fmt.Errorf("list the attempts: %w", err)
	}
	return holders, attempts, nil
}

// newID makes a public ID: a letter for what it names, and 128 random bits.
func newID(prefix string) string { return prefix + "_" + strings.ToLower(rand.Text()) }

func optional[T any](row T, err error) (*T, error) {
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil //nolint:nilnil // no row and no error is what the caller asks about
	}
	if err != nil {
		return nil, fmt.Errorf("query: %w", err)
	}
	return &row, nil
}

func failureMessage(failure *Failure) *common.Failure {
	if failure == nil {
		return nil
	}
	message := &common.Failure{Reason: failure.Reason}
	if failure.Message != "" {
		message.Message = &failure.Message
	}
	return message
}

func attemptMessages(attempts []store.JobAttempt) []client.Attempt {
	messages := make([]client.Attempt, 0, len(attempts))
	for _, attempt := range attempts {
		message := client.Attempt{
			Number: attempt.Number, Worker: attempt.Worker, State: string(attempt.State),
			GivenAt: attempt.GivenAt, StartedAt: attempt.StartedAt, EndedAt: attempt.EndedAt,
		}
		if attempt.FailureReason != nil {
			message.Failure = &common.Failure{Reason: *attempt.FailureReason, Message: attempt.FailureMessage}
		}
		messages = append(messages, message)
	}
	return messages
}
