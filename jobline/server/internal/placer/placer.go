// Package placer decides which waiting job goes to which free slot of a placed
// pool. It is a plain function of what waits, what is free and who was served
// when, so its rules are tested without a database and without a clock.
package placer

import "math"

// Job is a waiting job, as far as placing goes.
type Job struct {
	ID int64
	// Turn is who takes turns: the fairness key, or the job itself without one.
	Turn string
	Size float64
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

// Choose fills the free slots.
//
// The jobs come oldest first, and the places in the order they asked. served
// says when each turn was last served: higher is later, and a turn that isn't in
// it was never served. Every slot goes to the turn served longest ago among those
// with a job that fits, and gets that turn's oldest such job. Turns never served
// go first, the one with the oldest job leading. A pool with a build wants only
// places that run it.
//
// Slots are filled one place after another and round again, so that work spreads
// over the workers.
func Choose(jobs []Job, places []Place, served map[string]int64, build string) []Choice {
	var choices []Choice
	taken := make([]bool, len(jobs))
	latest := make(map[string]int64, len(served))
	next := int64(math.MinInt64)
	for turn, when := range served {
		latest[turn] = when
		next = max(next, when)
	}
	free := make([]int, len(places))
	for i, place := range places {
		if build == "" || place.Build == build {
			free[i] = place.Free
		}
	}

	for placed := true; placed; {
		placed = false
		for i, place := range places {
			if free[i] == 0 {
				continue
			}
			job := best(jobs, taken, place, latest)
			if job < 0 {
				free[i] = 0
				continue
			}
			taken[job] = true
			free[i]--
			placed = true
			next++
			latest[jobs[job].Turn] = next
			choices = append(choices, Choice{Job: jobs[job].ID, Turn: jobs[job].Turn, Session: place.Session})
		}
	}
	return choices
}

// best returns the index of the job a place gets next, or -1.
func best(jobs []Job, taken []bool, place Place, latest map[string]int64) int {
	found := -1
	var foundServed int64
	for i, job := range jobs {
		if taken[i] || place.MaxSize != nil && job.Size > *place.MaxSize {
			continue
		}
		when, ever := latest[job.Turn]
		if !ever {
			// Nothing beats a turn that was never served, and the jobs come oldest
			// first, so this is the one.
			return i
		}
		if found < 0 || when < foundServed {
			found, foundServed = i, when
		}
	}
	return found
}
