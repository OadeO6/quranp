// Package placer decides which waiting job goes to which free slot of a placed
// pool. It is a plain function of what waits, what is free and who was served
// when, so its rules are tested without a database and without a clock.
package placer

import (
	"slices"
	"time"
)

// Job is a waiting job, as far as placing goes.
type Job struct {
	ID int64
	// Turn is who takes turns: the fairness key, or the job itself without one.
	Turn     string
	QueuedAt time.Time
	Size     float64
}

// Place is a worker with free slots.
type Place struct {
	Session int64
	Free    int
	// MaxSize is the largest job it takes; nil takes any.
	MaxSize *float64
	Build   string
}

// Choice sends one job to one worker.
type Choice struct {
	Job     int64
	Turn    string
	Session int64
}

// Served says when a turn was last served. Order tells apart what was served at
// the same time; higher is later.
type Served struct {
	At    time.Time
	Order int64
}

// before says whether a turn that stands at s goes before one that stands at o.
func (s Served) before(o Served) bool {
	if !s.At.Equal(o.At) {
		return s.At.Before(o.At)
	}
	return s.Order < o.Order
}

// Running returns the places that run a build; without one, all of them.
func Running(build string, places []Place) []Place {
	return slices.DeleteFunc(slices.Clone(places), func(place Place) bool { return build != "" && place.Build != build })
}

// Choose fills the free slots, now.
//
// The jobs come oldest first, and the places in the order they asked. Every slot
// goes to the turn that has waited longest among those with a job that fits, and
// gets that turn's oldest such job. A turn waits since it was last served; one
// that was never served, since its job came. So somebody new comes after those
// who were waiting already, but before the second job of anybody served since;
// and nobody waits for ever, however many new ones come.
//
// Slots are filled one place after another and round again, so that work spreads
// over the workers.
func Choose(jobs []Job, places []Place, served map[string]Served, now time.Time) []Choice {
	var choices []Choice
	turns := turnsOf(jobs, served)
	var order int64
	for _, when := range served {
		order = max(order, when.Order)
	}
	free := make([]int, len(places))
	for i, place := range places {
		free[i] = place.Free
	}

	for placed := true; placed; {
		placed = false
		for i, place := range places {
			if free[i] == 0 {
				continue
			}
			next, at := longestWaiting(turns, place)
			if next == nil {
				free[i] = 0
				continue
			}
			job := next.jobs[at]
			next.jobs = slices.Delete(next.jobs, at, at+1)
			order++
			next.since = Served{At: now, Order: order}
			free[i]--
			placed = true
			choices = append(choices, Choice{Job: job.ID, Turn: next.name, Session: place.Session})
		}
	}
	return choices
}

// turn is one of those who take turns, with its waiting jobs, oldest first.
type turn struct {
	name string
	// since is what it waits since.
	since Served
	jobs  []Job
}

// turnsOf sorts jobs by their turns. The turns come in the order of their oldest
// jobs.
func turnsOf(jobs []Job, served map[string]Served) []*turn {
	var turns []*turn
	known := make(map[string]*turn)
	for _, job := range jobs {
		t, ok := known[job.Turn]
		if !ok {
			since, ever := served[job.Turn]
			if !ever {
				since = Served{At: job.QueuedAt}
			}
			t = &turn{name: job.Turn, since: since}
			known[job.Turn] = t
			turns = append(turns, t)
		}
		t.jobs = append(t.jobs, job)
	}
	return turns
}

// longestWaiting returns the turn a place serves next and which of its jobs, or
// nil when none has a job that fits.
func longestWaiting(turns []*turn, place Place) (next *turn, job int) {
	for _, t := range turns {
		if next != nil && !t.since.before(next.since) {
			continue
		}
		at := slices.IndexFunc(t.jobs, func(job Job) bool { return place.MaxSize == nil || job.Size <= *place.MaxSize })
		if at >= 0 {
			next, job = t, at
		}
	}
	return next, job
}
