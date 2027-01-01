package jobs

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync/atomic"
	"time"

	"jobline/server/internal/store"
)

const (
	// aFew is how many holders a job may have to be handled together with others. One
	// that more people asked for is handled alone.
	aFew = 100
	// holdersTogether is how many holders the jobs of one transaction may have in all.
	holdersTogether = 500
)

// together is one transaction about many jobs. It reads at once what is known of all of
// them, collects what is to be written, and writes that at once too: so a thousand
// jobs take as many statements as one. What becomes of a job is decided by the same
// functions as when it is handled alone.
type together struct {
	holders  map[int64][]store.JobHolder
	attempts map[int64][]store.JobAttempt
	// reaches is what the workers of each pool can take, once it was looked up.
	reaches map[string]reach

	events   []store.AddEventsParams
	outbox   store.AddManyToOutboxParams
	history  []store.InsertHistoriesParams
	finished []int64
	released store.ReleaseHoldersParams
	moved    store.SaveWaitingParams
}

// waitingWork is something to be done about waiting jobs, of which there may be very many.
type waitingWork struct {
	// look finds jobs that it is to be done about, at most so many.
	look func(ctx context.Context) ([]string, error)
	// do does it for one of them, which is locked, in a transaction about many.
	do func(ctx context.Context, u *unit, job *store.JobActive) error
	// alone does it for one in a transaction of its own, and says whether there is more
	// to do for the same one.
	alone func(ctx context.Context, id string) (more bool, err error)
	// limit is how long one look goes on with this. The next goes on from there.
	limit time.Duration
	// pace is how many go into one transaction.
	pace *pace
}

// pace is what one look leaves for the next about its work. It is how many jobs go into one
// transaction: as many as a step may take, and fewer
// from when that took too long until there is time to spare again. Without it every look
// would begin with the same number, and lose the same time.
type pace struct {
	most int
	// less is how many fewer than most, so that a new one begins with most.
	less atomic.Int64
	// last is the job that was tried alone last, so that the next look begins behind it.
	last atomic.Pointer[string]
}

func (p *pace) atOnce() int { return p.most - int(p.less.Load()) }

// tookTooLong says that so many didn't fit into one transaction.
func (p *pace) tookTooLong(jobs int) { p.less.Store(int64(p.most - max(1, jobs/2))) }

// took says how long a transaction about so many took. Twice as many are tried next when
// that would still leave half of the time for a step.
func (p *pace) took(jobs int, time time.Duration) {
	if jobs >= p.atOnce() && time < store.StepTimeout/4 {
		p.less.Store(int64(p.most - min(p.most, 2*p.atOnce())))
	}
}

// workOff does it for all of them: many together, each transaction saved by itself, until
// there is nothing left or time is up.
func (s *Service) workOff(ctx context.Context, work waitingWork) error {
	begun := s.clock.Now()
	timeIsUp := func() bool { return s.clock.Now().Sub(begun) > work.limit }
	for {
		found, err := work.look(ctx)
		if err != nil || len(found) == 0 {
			return err
		}
		done := 0
		var alone []string
		err = halving(found, work.pace, timeIsUp, func(ids []string) error {
			start := s.clock.Now()
			count, left, err := s.forEachWaiting(ctx, ids, work.do)
			if err == nil {
				work.pace.took(len(ids), s.clock.Now().Sub(start))
			}
			done += count
			alone = append(alone, left...)
			return err
		})
		if err := errors.Join(err, oneByOne(ctx, alone, work.pace, timeIsUp, work.alone)); err != nil {
			return err
		}
		// If nothing was done together, the same ones would be found again at once.
		if done == 0 || timeIsUp() {
			return nil
		}
	}
}

// oneByOne calls do for one job after another and round again, for as long as there is
// more to do for some. It begins behind the one that was tried last, in this look or the one
// before. So none keeps the others waiting, even if it takes longer than a look each time.
func oneByOne(ctx context.Context, ids []string, pace *pace, timeIsUp func() bool, do func(ctx context.Context, id string) (more bool, err error)) error {
	if last := pace.last.Load(); last != nil {
		behind := slices.Index(ids, *last) + 1
		ids = slices.Concat(ids[behind:], ids[:behind])
	}
	var problems []error
	for len(ids) > 0 {
		var unfinished []string
		for _, id := range ids {
			pace.last.Store(&id)
			more, err := do(ctx, id)
			if err != nil {
				problems = append(problems, fmt.Errorf("job %s: %w", id, err))
			}
			if more {
				unfinished = append(unfinished, id)
			}
			if timeIsUp() {
				return errors.Join(problems...)
			}
		}
		ids = unfinished
	}
	return errors.Join(problems...)
}

// forEachWaiting calls do for each of these jobs, locked, in one transaction, and says
// for how many. It leaves out, and returns, those that are to be handled alone: because
// many people hold them, or because somebody else works on them at this moment, for whom
// it doesn't wait here. What was too much for one transaction, the next look finds again.
func (s *Service) forEachWaiting(ctx context.Context, ids []string, do func(ctx context.Context, u *unit, job *store.JobActive) error) (done int, alone []string, err error) {
	err = s.change(ctx, func(ctx context.Context, u *unit) error {
		done, alone = 0, nil
		jobs, err := u.LockWaiting(ctx, ids)
		if err != nil {
			return fmt.Errorf("lock the jobs: %w", err)
		}
		if u.together, err = u.recordsOf(ctx, jobs); err != nil {
			return err
		}
		locked := make(map[string]bool, len(jobs))
		holders := 0
		for i := range jobs {
			job := &jobs[i]
			count := len(u.together.holders[job.ID])
			locked[job.PublicID] = count <= aFew
			if count > aFew || done > 0 && holders+count > holdersTogether {
				continue
			}
			if err := do(ctx, u, job); err != nil {
				return fmt.Errorf("job %s: %w", job.PublicID, err)
			}
			done++
			holders += count
		}
		for _, id := range ids {
			if !locked[id] {
				alone = append(alone, id)
			}
		}
		return u.together.write(ctx, u)
	})
	if err != nil {
		return 0, nil, err
	}
	return done, alone, nil
}

// recordsOf reads who holds these jobs and which attempts they had. Of a job that more
// than a few hold it reads only so much as to see that.
func (u *unit) recordsOf(ctx context.Context, jobs []store.JobActive) (*together, error) {
	ids := make([]int64, 0, len(jobs))
	for i := range jobs {
		ids = append(ids, jobs[i].ID)
	}
	holders, err := u.FirstHolders(ctx, store.FirstHoldersParams{JobIds: ids, OfEach: aFew + 1})
	if err != nil {
		return nil, fmt.Errorf("list the holders: %w", err)
	}
	attempts, err := u.AttemptsOf(ctx, ids)
	if err != nil {
		return nil, fmt.Errorf("list the attempts: %w", err)
	}
	t := &together{holders: make(map[int64][]store.JobHolder, len(jobs)), attempts: make(map[int64][]store.JobAttempt)}
	for _, holder := range holders {
		t.holders[holder.JobID] = append(t.holders[holder.JobID], holder)
	}
	for _, attempt := range attempts {
		t.attempts[attempt.JobID] = append(t.attempts[attempt.JobID], attempt)
	}
	return t, nil
}

// halving calls do with these jobs, so many at once as its pace says. If that fails, it goes
// on with the two halves of them, and so on. So in the end only the job that causes it is
// left out, and what takes too long for one transaction is done in several. When time is up
// it stops, but not before something was done: or else a job that always fails could keep
// all others from their turn.
func halving(ids []string, pace *pace, timeIsUp func() bool, do func(ids []string) error) error {
	var problems []error
	done := false
	for parts := [][]string{ids}; len(parts) > 0 && (!done || !timeIsUp()); {
		part := parts[0]
		parts = parts[1:]
		if most := pace.atOnce(); len(part) > most {
			parts = slices.Insert(parts, 0, part[most:])
			part = part[:most]
		}
		err := do(part)
		switch {
		case err == nil:
			done = true
		case len(part) > 1:
			if store.OutOfTime(err) {
				pace.tookTooLong(len(part))
			}
			problems = append(problems, fmt.Errorf("%d jobs together: %w", len(part), err))
			parts = append(parts, part[:len(part)/2], part[len(part)/2:])
		default:
			problems = append(problems, fmt.Errorf("job %s: %w", part[0], err))
		}
	}
	return errors.Join(problems...)
}

// write saves what was collected.
func (t *together) write(ctx context.Context, u *unit) error {
	if len(t.released.JobIds) > 0 {
		if err := u.ReleaseHolders(ctx, t.released); err != nil {
			return fmt.Errorf("release the holders: %w", err)
		}
	}
	if len(t.moved.Ids) > 0 {
		if err := u.SaveWaiting(ctx, t.moved); err != nil {
			return fmt.Errorf("save the jobs: %w", err)
		}
	}
	if _, err := u.AddEvents(ctx, t.events); err != nil {
		return fmt.Errorf("save the events: %w", err)
	}
	if len(t.outbox.JobIds) > 0 {
		t.outbox.CreatedAt = u.now
		if err := u.AddManyToOutbox(ctx, t.outbox); err != nil {
			return fmt.Errorf("save the events for the holders: %w", err)
		}
	}
	if len(t.finished) > 0 {
		if _, err := u.InsertHistories(ctx, t.history); err != nil {
			return fmt.Errorf("save the finished jobs: %w", err)
		}
		if err := u.DeleteActives(ctx, t.finished); err != nil {
			return fmt.Errorf("take the jobs off the active ones: %w", err)
		}
	}
	return nil
}

// wished is what WishedPools finds: the pools in which those who need a job want it,
// whoever asked first before the others.
func (t *together) wished(job *store.JobActive) []string {
	var pools []string
	for _, holder := range t.holders[job.ID] { // in the order they asked
		if pool := wishOf(&holder, job); holder.ReleasedAt == nil && !slices.Contains(pools, pool) {
			pools = append(pools, pool)
		}
	}
	return pools
}

// wishOf returns where a holder wants a job. Those from before wishes were kept want it
// where it is.
func wishOf(holder *store.JobHolder, job *store.JobActive) string {
	if holder.Pool == nil {
		return job.Pool
	}
	return *holder.Pool
}

// keepWishes says whether any holder of a job is from before wishes were kept, and notes
// with those what the database is told of them next.
func (t *together) keepWishes(job *store.JobActive) (older bool) {
	for i, holder := range t.holders[job.ID] {
		if holder.Pool == nil && holder.ReleasedAt == nil {
			t.holders[job.ID][i].Pool = new(job.Pool)
			older = true
		}
	}
	return older
}

// release does what ReleaseWishers does, for a job with so few holders that all go at
// once.
func (t *together) release(job *store.JobActive, pool string, now time.Time) []string {
	holders := t.holders[job.ID]
	at := now.Truncate(time.Microsecond) // as the database keeps it
	for _, holder := range holders {
		if holder.ReleasedAt != nil && !holder.ReleasedAt.Before(at) {
			at = holder.ReleasedAt.Add(time.Microsecond)
		}
	}
	var names []string
	for i := range holders {
		if holders[i].ReleasedAt != nil || wishOf(&holders[i], job) != pool {
			continue
		}
		holders[i].ReleasedAt = &at
		names = append(names, holders[i].Holder)
		t.released.JobIds = append(t.released.JobIds, job.ID)
		t.released.Holders = append(t.released.Holders, holders[i].Holder)
		t.released.ReleasedAt = append(t.released.ReleasedAt, at)
	}
	return names
}

func (t *together) note(row store.AddEventParams) {
	t.events = append(t.events, store.AddEventsParams(row))
}

func (t *together) tell(id string, job int64, body json.RawMessage, traceparent *string) {
	t.outbox.EventIds = append(t.outbox.EventIds, id)
	t.outbox.JobIds = append(t.outbox.JobIds, job)
	t.outbox.Bodies = append(t.outbox.Bodies, string(body))
	trace := ""
	if traceparent != nil {
		trace = *traceparent
	}
	t.outbox.Traceparents = append(t.outbox.Traceparents, trace)
}

func (t *together) save(job *store.JobActive) {
	t.moved.Ids = append(t.moved.Ids, job.ID)
	t.moved.Pools = append(t.moved.Pools, job.Pool)
	t.moved.Sequences = append(t.moved.Sequences, job.Sequence)
}

func (t *together) finish(row store.InsertHistoryParams) {
	t.history = append(t.history, store.InsertHistoriesParams(row))
	t.finished = append(t.finished, row.ID)
}
