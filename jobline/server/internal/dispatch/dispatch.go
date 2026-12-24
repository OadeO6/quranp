// Package dispatch keeps the workers' open asks and answers them when there is
// work. It wakes them in memory: only the active server hands out jobs, and all
// workers are connected to it.
package dispatch

import (
	"context"
	"log/slog"
	"maps"
	"slices"
	"sync"
	"time"

	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
	"jobline/server/internal/store"
)

// lookEvery is how often waiting asks are looked at without being woken: for
// jobs whose next try has come, and in case a signal was lost.
const lookEvery = time.Second

// HandOut gives jobs of a pool to the sessions that ask for them.
type HandOut func(ctx context.Context, pool string, asking []jobs.Slots) (jobs.Handout, error)

// Dispatcher answers asks.
type Dispatcher struct {
	handOut HandOut
	took    func(pool string, d time.Duration)
	log     *slog.Logger
	wake    chan struct{}

	// mu is held for a whole round, so an ask is either in the round or not.
	mu     sync.Mutex
	asks   []*ask // in the order they came
	closed bool
}

type ask struct {
	session store.WorkerSession
	free    int
	jobs    []worker.GivenJob
	answer  chan []worker.GivenJob
}

// New returns a Dispatcher. took is told how long each look for work took.
func New(handOut HandOut, took func(pool string, d time.Duration), log *slog.Logger) *Dispatcher {
	return &Dispatcher{handOut: handOut, took: took, log: log, wake: make(chan struct{}, 1)}
}

// JobsWaiting wakes the dispatcher. It never waits.
func (d *Dispatcher) JobsWaiting(string) {
	select {
	case d.wake <- struct{}{}:
	default: // it will look anyway
	}
}

// Ask waits for work for a session's free slots, at most for a time. The answer
// is empty when there was none, when the session asked again, or when the server
// stops.
func (d *Dispatcher) Ask(ctx context.Context, session store.WorkerSession, free int, wait time.Duration) []worker.GivenJob {
	mine := &ask{session: session, free: free, answer: make(chan []worker.GivenJob, 1)}
	if !d.add(mine) {
		return nil
	}
	d.JobsWaiting("")

	timer := time.NewTimer(wait)
	defer timer.Stop()
	select {
	case given := <-mine.answer:
		return given
	case <-timer.C:
	case <-ctx.Done():
	}
	d.remove(mine)
	select {
	case given := <-mine.answer: // answered at the last moment
		return given
	default:
		return nil
	}
}

func (d *Dispatcher) add(mine *ask) bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return false
	}
	d.asks = slices.DeleteFunc(d.asks, func(other *ask) bool {
		if other.session.ID != mine.session.ID {
			return false
		}
		other.answer <- nil // one open ask for each session: the new one counts
		return true
	})
	d.asks = append(d.asks, mine)
	return true
}

func (d *Dispatcher) remove(mine *ask) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.asks = slices.DeleteFunc(d.asks, func(other *ask) bool { return other == mine })
}

// Run answers asks until ctx ends.
func (d *Dispatcher) Run(ctx context.Context) {
	ticker := time.NewTicker(lookEvery)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-d.wake:
		case <-ticker.C:
		}
		d.Round(ctx)
	}
}

// Round looks once for work for everyone who asks.
func (d *Dispatcher) Round(ctx context.Context) {
	d.mu.Lock()
	defer d.mu.Unlock()
	for _, pool := range d.pools() {
		var asking []jobs.Slots
		for _, a := range d.asks {
			if a.free > 0 && slices.Contains(a.session.Pools, pool) {
				asking = append(asking, jobs.Slots{Session: a.session, Free: a.free})
			}
		}
		if len(asking) == 0 {
			continue
		}
		start := time.Now()
		handout, err := d.handOut(ctx, pool, asking)
		if err != nil {
			if ctx.Err() == nil {
				d.log.WarnContext(ctx, "couldn't hand out jobs, trying again", "pool", pool, "error", err)
			}
			continue
		}
		d.took(pool, time.Since(start))
		for _, a := range d.asks {
			given := handout[a.session.ID]
			a.jobs = append(a.jobs, given...)
			a.free -= len(given)
		}
	}
	d.asks = slices.DeleteFunc(d.asks, func(a *ask) bool {
		if len(a.jobs) == 0 {
			return false
		}
		a.answer <- a.jobs
		return true
	})
}

// pools lists the pools anyone asks for, always in the same order.
func (d *Dispatcher) pools() []string {
	asked := make(map[string]bool)
	for _, a := range d.asks {
		for _, pool := range a.session.Pools {
			asked[pool] = true
		}
	}
	return slices.Sorted(maps.Keys(asked))
}

// Close answers every open ask with nothing, and every later one at once.
func (d *Dispatcher) Close() {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.closed = true
	for _, a := range d.asks {
		a.answer <- nil
	}
	d.asks = nil
}
