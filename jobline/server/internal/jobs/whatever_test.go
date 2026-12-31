package jobs_test

import (
	"fmt"
	"math/rand/v2"
	"slices"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
)

// checkWaiting holds what everything about pools that can't work rests on: a job
// waits where somebody who still needs it wants it, and its holders' rows say of
// it what its own says.
func (b *bench) checkWaiting(after string) {
	b.t.Helper()
	var astray, different int
	err := b.db.QueryRow(b.t.Context(), `
		SELECT
			count(*) FILTER (WHERE job.state = 'waiting' AND NOT EXISTS (
				SELECT FROM job_holder AS holder
				WHERE holder.job_id = job.id AND holder.released_at IS NULL AND coalesce(holder.pool, job.pool) = job.pool
			)),
			count(*) FILTER (WHERE EXISTS (
				SELECT FROM job_holder AS holder
				WHERE holder.job_id = job.id
					AND (holder.waits_in, holder.kind, holder.size) IS DISTINCT FROM (job.pool, job.kind, coalesce(job.size, 0))
			))
		FROM job_active AS job`).Scan(&astray, &different)
	if err != nil {
		b.t.Fatal(err)
	}
	if astray > 0 || different > 0 {
		b.t.Fatalf("after %s: %d jobs wait where nobody wants them, and the holders of %d say something else than the job", after, astray, different)
	}
	b.checkLine(after)
}

// checkLine holds what the hand-out rests on: the database's list of the turns in line
// says what one gets from reading every job.
func (b *bench) checkLine(after string) {
	b.t.Helper()
	var wrong []string
	err := b.db.QueryRow(b.t.Context(), `
		WITH listed AS (SELECT pool, turn, since, served, first, smallest FROM turn_waiting),
		waiting AS (
			SELECT
				job.pool, coalesce('key:' || job.fairness_key, 'job:' || job.id) AS turn,
				coalesce(max(last.served_at), min(job.queued_at)) AS since, coalesce(max(last.served), 0) AS served,
				(array_agg(job.id ORDER BY job.queued_at, job.id))[1] AS first, min(coalesce(job.size, 0)) AS smallest
			FROM job_active AS job
			LEFT JOIN turn AS last ON last.pool = job.pool AND last.fairness_key = coalesce('key:' || job.fairness_key, 'job:' || job.id)
			WHERE job.state = 'waiting' AND job.next_try_at IS NULL
			GROUP BY 1, 2
		)
		SELECT coalesce(array_agg(wrong::text), '{}') FROM (
			(TABLE listed EXCEPT TABLE waiting) UNION ALL (TABLE waiting EXCEPT TABLE listed)
		) AS wrong`).Scan(&wrong)
	if err != nil {
		b.t.Fatal(err)
	}
	if len(wrong) > 0 {
		b.t.Fatalf("after %s, the line and the list of its turns disagree about %v", after, wrong)
	}
}

// settled counts what the rule did so far: whom it told that their pool can't work,
// alone or with everybody else, and which jobs it moved.
func (b *bench) settled() (alone, together, moved int) {
	b.t.Helper()
	err := b.db.QueryRow(b.t.Context(), `
		SELECT
			count(*) FILTER (WHERE kind = $1), count(*) FILTER (WHERE data ->> 'reason' = $1),
			count(*) FILTER (WHERE kind = 'moved')
		FROM job_event`, jobs.ReasonPoolUnavailable).Scan(&alone, &together, &moved)
	if err != nil {
		b.t.Fatal(err)
	}
	return alone, together, moved
}

// Everything that can happen to a few jobs, in any order. After each step they wait
// where they should, and after each look of the timers there is nothing left that
// the rule would still change. It goes on until the rule had enough to do. A seed
// does the same each time, as long as Jobline does.
func TestWhateverHappensNoJobWaitsInVain(t *testing.T) {
	for seed := range uint64(4) {
		t.Run(fmt.Sprintf("seed %d", seed), func(t *testing.T) {
			b := newBench(t)
			chance := rand.New(rand.NewPCG(seed, 0))
			quick, short := b.worker("quick", "fast"), b.workerFor("short", 1200, "fast", "slow")
			usual := b.worker("usual", "slow")
			alive := map[*hand]bool{quick: true, short: true, usual: true}
			hands := []*hand{quick, short, usual}
			var running []worker.GivenJob
			of := make(map[string]*hand)
			asked := make(map[string][]string) // the holders of each key

			steps := map[string]func(){
				"somebody asks": func() {
					key := fmt.Sprintf("k%d", chance.IntN(6))
					wanted := render([]string{"slow", "fast"}[chance.IntN(2)], key, fmt.Sprintf("h%d", len(asked[key])))
					if chance.IntN(3) > 0 {
						wanted.FairnessKey = new(fmt.Sprintf("guest%d", chance.IntN(3)))
					}
					if chance.IntN(3) > 0 {
						wanted.Size = new([]float64{60, 3600}[int(key[1]-'0')%2])
					}
					asked[key] = append(asked[key], wanted.Holder)
					b.enqueue(wanted)
				},
				"somebody lets go": func() {
					key := fmt.Sprintf("k%d", chance.IntN(6))
					if len(asked[key]) == 0 {
						return
					}
					// Mostly one of the last, who still need it.
					holder := asked[key][max(0, len(asked[key])-1-chance.IntN(3))]
					if err := insist(func() error {
						return b.ReleaseByKey(t.Context(), client.ReleaseByKey{Kind: "render", Key: key, Holder: holder})
					}); err != nil {
						t.Fatal(err)
					}
				},
				"a worker asks": func() {
					h := hands[chance.IntN(len(hands))]
					if !alive[h] {
						return
					}
					for _, job := range h.take(1) {
						if h.start(job) == worker.GoOn {
							running, of[job.Job] = append(running, job), h
						}
					}
				},
				"a job ends": func() {
					if len(running) == 0 {
						return
					}
					at := chance.IntN(len(running))
					job := running[at]
					running = slices.Delete(running, at, at+1)
					outcome := []worker.FinishOutcome{worker.Done, worker.Failed, worker.Stopped}[chance.IntN(3)]
					_ = of[job.Job].finish(job, outcome) // refused if it was lost meanwhile
				},
				"a worker goes or comes back": func() {
					h := hands[chance.IntN(len(hands))]
					if alive[h] = !alive[h]; alive[h] {
						h.hello()
					}
				},
				"a failed job is rerun": func() {
					page, err := insistOn(func() (client.FailedPage, error) { return b.Failed(t.Context(), client.ListFailedParams{}) })
					if err != nil {
						t.Fatal(err)
					}
					if len(page.Jobs) == 0 {
						return
					}
					call := client.Rerun{By: "ada", FailedUntil: b.clock.Now()}
					if chance.IntN(2) == 0 {
						call.Pool = new([]string{"slow", "fast"}[chance.IntN(2)])
					}
					id := page.Jobs[chance.IntN(len(page.Jobs))].Id
					if _, err := insistOn(func() (client.Job, error) { return b.Rerun(t.Context(), id, call) }); err != nil {
						t.Fatal(err)
					}
				},
				"time passes": func() {
					var there []*hand
					for _, h := range hands {
						if alive[h] {
							there = append(there, h)
						}
					}
					b.pass([]time.Duration{time.Second, 20 * time.Second, 2 * time.Minute}[chance.IntN(3)], there...)
					left, err := insistOn(func() ([]string, error) { return jobs.Unsettled(t.Context(), b.Service, b.timers) })
					if err != nil {
						t.Fatal(err)
					}
					if len(left) > 0 {
						t.Fatalf("the timers looked, and left %v", left)
					}
				},
			}
			names := []string{
				"somebody asks", "somebody asks", "somebody asks", "somebody lets go", "a worker asks", "a job ends",
				"a worker goes or comes back", "a failed job is rerun", "time passes", "time passes",
			}
			for step := 0; ; step++ {
				name := names[chance.IntN(len(names))]
				steps[name]()
				b.checkWaiting(fmt.Sprintf("step %d, %s", step, name))
				if step < 100 {
					continue
				}
				alone, together, moved := b.settled()
				if alone > 0 && together > 0 && moved > 0 {
					t.Logf("%d steps: %d failed alone, %d jobs with everybody, %d moves", step+1, alone, together, moved)
					return
				}
				if step == 1000 {
					t.Fatalf("this showed little: %d failed alone, %d jobs with everybody, %d moves", alone, together, moved)
				}
			}
		})
	}
}
