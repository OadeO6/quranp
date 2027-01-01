// Package dispatch keeps the workers' open asks and answers them when there is
// work. It wakes them in memory: only the active server hands out jobs, and all
// workers are connected to it.
package dispatch

import (
	"cmp"
	"context"
	"log/slog"
	"maps"
	"slices"
	"sync"
	"time"

	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
)

// lookEvery is how often waiting asks are looked at without being woken: for
// jobs whose next try has come, and in case a signal was lost.
const lookEvery = time.Second

// Source is where the jobs come from.
type Source interface {
	// Missed returns what was given to these sessions but never reached them.
	Missed(ctx context.Context, asking []jobs.Slots) (jobs.Handout, error)
	// HandOut gives jobs of a pool to the sessions that ask for them.
	HandOut(ctx context.Context, pool string, asking []jobs.Slots) (jobs.Handout, error)
}

// Dispatcher answers asks.
type Dispatcher struct {
	took func(pool string, d time.Duration)
	log  *slog.Logger
	wake chan struct{}

	// mu is held for a whole round, so an ask is either in the round or not.
	mu   sync.Mutex
	asks []*ask // in the order they came
	// served says in which round a pool last gave somebody a job.
	served map[string]int
	rounds int
	// paused says that this copy isn't active, closed that the server stops. In
	// both cases an ask is answered at once, so that the worker asks elsewhere.
	paused, closed bool
}

type ask struct {
	jobs.Slots

	// checked says that answers this session missed were looked for. After that,
	// jobs are only given to it through this ask.
	checked bool
	given   []worker.GivenJob
	answer  chan []worker.GivenJob
}

// New returns a Dispatcher. took is told how long each look for work took.
func New(took func(pool string, d time.Duration), log *slog.Logger) *Dispatcher {
	return &Dispatcher{took: took, log: log, wake: make(chan struct{}, 1), served: make(map[string]int)}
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
func (d *Dispatcher) Ask(ctx context.Context, slots jobs.Slots, wait time.Duration) []worker.GivenJob {
	mine := &ask{Slots: slots, answer: make(chan []worker.GivenJob, 1)}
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
	if d.paused || d.closed {
		return false
	}
	d.end(mine.Session.Worker, mine.Session.Session) // one open ask for each session: the new one counts
	d.asks = append(d.asks, mine)
	return true
}

// Leave ends the open ask of a session that said bye.
func (d *Dispatcher) Leave(worker, session string) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.end(worker, session)
}

func (d *Dispatcher) end(worker, session string) {
	d.asks = slices.DeleteFunc(d.asks, func(a *ask) bool {
		if a.Session.Worker != worker || a.Session.Session != session {
			return false
		}
		a.answer <- nil
		return true
	})
}

func (d *Dispatcher) remove(mine *ask) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.asks = slices.DeleteFunc(d.asks, func(other *ask) bool { return other == mine })
}

// Run answers asks with work from a source until ctx ends. After that open asks
// are ended, and new ones answered with nothing, until it is called again.
func (d *Dispatcher) Run(ctx context.Context, source Source) {
	d.pause(false)
	defer d.pause(true)
	ticker := time.NewTicker(lookEvery)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-d.wake:
		case <-ticker.C:
		}
		d.Round(ctx, source)
	}
}

// Round looks once for work for everyone who asks.
func (d *Dispatcher) Round(ctx context.Context, source Source) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if !d.giveMissed(ctx, source) {
		return
	}
	for _, pool := range d.pools() {
		// A hand-out gives only so many at once. Whoever has got some by then hears of them
		// before the next begins.
		for d.handOut(ctx, source, pool) == jobs.HandOutAtOnce {
			d.answer()
		}
	}
	d.answer()
}

// handOut gives jobs of a pool to everyone who asks for them, and says how many.
func (d *Dispatcher) handOut(ctx context.Context, source Source, pool string) (count int) {
	asking := d.asking(func(a *ask) bool {
		return a.checked && a.Free > 0 && slices.Contains(a.Session.Pools, pool)
	})
	if len(asking) == 0 {
		return 0
	}
	start := time.Now()
	handout, err := source.HandOut(ctx, pool, asking)
	if err != nil {
		d.complain(ctx, "couldn't hand out jobs, trying again", err)
		// It may have been saved all the same. The next round looks for what these
		// sessions have, before they are given anything else.
		for _, a := range d.asks {
			if slices.ContainsFunc(asking, func(s jobs.Slots) bool { return s.Session.ID == a.Session.ID }) {
				a.checked = false
			}
		}
		return 0
	}
	if len(handout) > 0 {
		d.served[pool] = d.rounds
	}
	d.took(pool, time.Since(start))
	for _, a := range d.asks {
		given := handout[a.Session.ID]
		a.given = append(a.given, given...)
		a.Free -= len(given)
		count += len(given)
	}
	return count
}

// giveMissed first gives new asks what an earlier answer didn't bring them, so
// that it isn't given on top of what fills their slots.
func (d *Dispatcher) giveMissed(ctx context.Context, source Source) bool {
	unchecked := d.asking(func(a *ask) bool { return !a.checked })
	if len(unchecked) == 0 {
		return true
	}
	missed, err := source.Missed(ctx, unchecked)
	if err != nil {
		d.complain(ctx, "couldn't look for lost answers, trying again", err)
		return false
	}
	for _, a := range d.asks {
		if !a.checked {
			a.checked, a.given = true, missed[a.Session.ID]
		}
	}
	d.answer()
	return true
}

// answer ends every ask that has been given something.
func (d *Dispatcher) answer() {
	d.asks = slices.DeleteFunc(d.asks, func(a *ask) bool {
		if len(a.given) == 0 {
			return false
		}
		a.answer <- a.given
		return true
	})
}

func (d *Dispatcher) asking(which func(*ask) bool) []jobs.Slots {
	var slots []jobs.Slots
	for _, a := range d.asks {
		if which(a) {
			slots = append(slots, a.Slots)
		}
	}
	return slots
}

func (d *Dispatcher) complain(ctx context.Context, what string, err error) {
	if ctx.Err() == nil {
		d.log.WarnContext(ctx, what, "error", err) //nolint:sloglint // both messages are constants of this file
	}
}

// pools lists the pools anyone asks for, the one that gave a job longest ago
// first. In a fixed order, a worker that serves several would only ever get jobs
// of the first.
func (d *Dispatcher) pools() []string {
	asked := make(map[string]bool)
	for _, a := range d.asks {
		for _, pool := range a.Session.Pools {
			asked[pool] = true
		}
	}
	d.rounds++
	return slices.SortedFunc(maps.Keys(asked), func(a, b string) int {
		return cmp.Or(cmp.Compare(d.served[a], d.served[b]), cmp.Compare(a, b))
	})
}

// Close answers every open ask with nothing, and every later one at once.
func (d *Dispatcher) Close() {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.closed = true
	d.endAll()
}

func (d *Dispatcher) pause(paused bool) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.paused = paused
	if paused {
		d.endAll()
	}
}

func (d *Dispatcher) endAll() {
	for _, a := range d.asks {
		a.answer <- nil
	}
	d.asks = nil
}
