package jobs

import (
	"cmp"
	"context"
	"fmt"
	"math"
	"slices"
	"strings"
	"time"

	"jobline/server/internal/api/worker"
	"jobline/server/internal/config"
	"jobline/server/internal/placer"
	"jobline/server/internal/store"
)

const (
	// HandOutAtOnce is how many jobs one hand-out gives at most. It is one transaction,
	// which holds the sessions it gives to, so it has to be short. Whoever got nothing
	// yet comes next.
	HandOutAtOnce = 10

	// keepAtOnce is how many jobs come into line, or leave it, in one step.
	keepAtOnce = 200
	// keepFor is how long one hand-out may do that, over all such steps. Each is saved, so
	// the next hand-out goes on from there.
	keepFor = time.Second
	// intoATurn is how far the placer looks into one turn for a job that isn't too large.
	intoATurn = 1000

	// turnPrefix marks a turn that belongs to a fairness key, as turn_of in the database
	// names it. A job without one is a turn of its own.
	turnPrefix = "key:"
)

// Slots are the free slots of one session that asks for work.
type Slots struct {
	Session store.WorkerSession
	Free    int
	// Holding are the attempts the worker knows it has.
	Holding []worker.AttemptRef
}

// Handout is what each session gets, by the session's ID.
type Handout map[int64][]worker.GivenJob

// Missed returns the attempts that were given to these sessions before, haven't
// started, and aren't among those the workers know: their answer got lost.
func (s *Service) Missed(ctx context.Context, asking []Slots) (Handout, error) {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	holding := make(map[int64][]worker.AttemptRef, len(asking))
	ids := make([]int64, 0, len(asking))
	for _, a := range asking {
		ids = append(ids, a.Session.ID)
		holding[a.Session.ID] = a.Holding
	}
	given, err := store.New(s.pool).GivenToSessions(ctx, ids)
	if err != nil {
		return nil, fmt.Errorf("look for lost answers: %w", err)
	}
	missed := make(Handout)
	for i := range given {
		job := &given[i]
		if slices.Contains(holding[*job.SessionID], worker.AttemptRef{Job: job.PublicID, Attempt: job.Attempt}) {
			continue
		}
		message, err := s.givenMessage(job)
		if err != nil {
			return nil, err
		}
		missed[*job.SessionID] = append(missed[*job.SessionID], message)
	}
	return missed, nil
}

// HandOut gives waiting jobs of a pool to the sessions that ask, in the order
// they asked, and saves it: at most HandOutAtOnce, and then there may be more. A job
// that is handed out belongs to its session from here on, whether or not the answer
// reaches it.
//
// What it costs doesn't depend on how many jobs wait. It looks before it begins its
// transaction, so that nobody waits for the look: neither a sign of life nor a bye.
func (s *Service) HandOut(ctx context.Context, pool string, asking []Slots) (Handout, error) {
	begun := s.clock.Now()
	if err := s.keepLine(ctx, pool, begun); err != nil {
		return nil, err
	}
	var choices []placer.Choice
	placed := s.config.Pools[pool].Dispatch == config.Placed
	if placed {
		var err error
		if choices, err = s.choose(ctx, pool, asking, begun); err != nil || len(choices) == 0 {
			return nil, err
		}
	}
	handout := make(Handout)
	err := s.change(ctx, func(ctx context.Context, u *unit) error {
		ids := make([]int64, 0, len(asking))
		for _, a := range asking {
			ids = append(ids, a.Session.ID)
		}
		live, err := u.LiveSessions(ctx, ids)
		if err != nil {
			return fmt.Errorf("look at the sessions: %w", err)
		}
		asking := slices.DeleteFunc(slices.Clone(asking), func(a Slots) bool { return !slices.Contains(live, a.Session.ID) })
		if len(asking) == 0 {
			return nil
		}
		if placed {
			return s.place(ctx, u, pool, choices, asking, handout)
		}
		return s.claim(ctx, u, pool, asking, handout)
	})
	if err != nil {
		return nil, err
	}
	return handout, nil
}

// keepLine brings into the line of a pool what may be handed out by now, and takes out
// what has expired. Most of the time there is nothing to do.
func (s *Service) keepLine(ctx context.Context, pool string, begun time.Time) error {
	for {
		looking, cancel := store.Limited(ctx)
		kept, err := store.New(s.pool).KeepLine(looking, store.KeepLineParams{Pool: pool, Now: s.clock.Now(), AtMost: keepAtOnce})
		cancel()
		if err != nil {
			return fmt.Errorf("keep the line: %w", err)
		}
		if kept < keepAtOnce || s.clock.Now().Sub(begun) > keepFor {
			return nil
		}
	}
}

// claim hands the oldest jobs of a direct pool to the first free slots, one to
// each session in turn.
func (s *Service) claim(ctx context.Context, u *unit, pool string, asking []Slots, handout Handout) error {
	var slots []store.WorkerSession
	for round, more := 0, true; more; round++ {
		more = false
		for _, a := range asking {
			if round < a.Free {
				slots = append(slots, a.Session)
				more = true
			}
		}
	}
	jobs, err := u.ClaimOldest(ctx, store.ClaimOldestParams{Pool: pool, Now: u.now, AtMost: min(len(slots), HandOutAtOnce)})
	if err != nil {
		return fmt.Errorf("claim jobs: %w", err)
	}
	for i := range jobs {
		if err := s.give(ctx, u, &jobs[i], &slots[i], handout); err != nil {
			return err
		}
	}
	return nil
}

// choose lets the placer decide which jobs of a placed pool go to whom. It is shown
// what it needs for that, and not all that wait: as many turns as there are jobs to
// give, for each size of job that some place takes at most.
func (s *Service) choose(ctx context.Context, pool string, asking []Slots, begun time.Time) ([]placer.Choice, error) {
	var places []placer.Place
	free := 0
	for _, a := range asking {
		place := placer.Place{Session: a.Session.ID, Free: a.Free, MaxSize: a.Session.MaxSize}
		if a.Session.Build != nil {
			place.Build = *a.Session.Build
		}
		places = append(places, place)
	}
	places = placer.Running(s.config.Pools[pool].Build, places)
	fronts := make(map[float64]bool)
	for _, place := range places {
		free += place.Free
		fronts[largestFor(place)] = true
	}
	if free == 0 {
		return nil, nil
	}
	atMost := min(free, HandOutAtOnce)

	served := make(map[string]placer.Served)
	var seen store.OldestOfTurnsParams
	for largest := range fronts {
		front, err := s.front(ctx, pool, largest, atMost)
		if err != nil {
			return nil, err
		}
		for _, row := range front {
			served[row.Turn] = placer.Served{At: row.Since, Order: row.Served}
			seen.Turns, seen.Largest = append(seen.Turns, row.Turn), append(seen.Largest, largest)
		}
	}
	if len(seen.Turns) == 0 {
		return nil, nil
	}
	seen.Pool, seen.Now, seen.LookAt, seen.ForEach = pool, begun, intoATurn, atMost
	waiting, err := s.oldestOf(ctx, seen)
	if err != nil {
		return nil, err
	}
	choices := placer.Choose(waiting, places, served, begun)
	return choices[:min(len(choices), atMost)], nil
}

// largestFor returns the largest size of a job that a place takes.
func largestFor(place placer.Place) float64 {
	if place.MaxSize == nil {
		return math.Inf(1)
	}
	return *place.MaxSize
}

// front returns the first turns of a line that have a job for a place that takes jobs
// up to a size, however many others stand before them.
func (s *Service) front(ctx context.Context, pool string, largest float64, atMost int) (front []store.FrontOfLineRow, err error) {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	queries := store.New(s.pool)
	if math.IsInf(largest, 1) {
		front, err = queries.FrontOfLine(ctx, store.FrontOfLineParams{Pool: pool, AtMost: atMost})
	} else {
		var upTo []store.FrontOfLineUpToRow
		upTo, err = queries.FrontOfLineUpTo(ctx, store.FrontOfLineUpToParams{Pool: pool, Largest: largest, AtMost: atMost})
		for _, row := range upTo {
			front = append(front, store.FrontOfLineRow(row))
		}
	}
	if err != nil {
		return nil, fmt.Errorf("look who is next: %w", err)
	}
	return front, nil
}

// oldestOf returns the first jobs of some turns, oldest first.
func (s *Service) oldestOf(ctx context.Context, seen store.OldestOfTurnsParams) ([]placer.Job, error) {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	queries := store.New(s.pool)
	rows, err := queries.OldestOfTurns(ctx, seen)
	if err != nil {
		return nil, fmt.Errorf("list the first jobs: %w", err)
	}
	var waiting []placer.Job
	found := make(map[string]float64) // the smallest job of each turn
	for _, row := range rows {
		waiting = append(waiting, placer.Job{ID: row.ID, Turn: row.Turn, QueuedAt: row.QueuedAt, Size: row.Size})
		if smallest, ok := found[row.Turn]; !ok || row.Size < smallest {
			found[row.Turn] = row.Size
		}
	}
	// Each of these turns has a job that isn't too large. Where none was found, it lies
	// behind a great many that are.
	deep := store.SmallOfTurnsParams{Pool: seen.Pool, LookAt: seen.LookAt, Now: seen.Now, ForEach: seen.ForEach}
	for i, turn := range seen.Turns {
		if smallest, ok := found[turn]; !ok || smallest > seen.Largest[i] {
			deep.Turns, deep.Largest = append(deep.Turns, turn), append(deep.Largest, seen.Largest[i])
		}
	}
	if len(deep.Turns) == 0 {
		return waiting, nil
	}
	small, err := queries.SmallOfTurns(ctx, deep)
	if err != nil {
		return nil, fmt.Errorf("list the first small jobs: %w", err)
	}
	for _, row := range small {
		waiting = append(waiting, placer.Job{ID: row.ID, Turn: row.Turn, QueuedAt: row.QueuedAt, Size: row.Size})
	}
	slices.SortFunc(waiting, func(a, b placer.Job) int { return cmp.Or(a.QueuedAt.Compare(b.QueuedAt), cmp.Compare(a.ID, b.ID)) })
	return waiting, nil
}

// place hands out what the placer chose, as far as it is still there.
func (s *Service) place(ctx context.Context, u *unit, pool string, choices []placer.Choice, asking []Slots, handout Handout) error {
	sessions := make(map[int64]*store.WorkerSession, len(asking))
	for i := range asking {
		sessions[asking[i].Session.ID] = &asking[i].Session
	}
	ids := make([]int64, 0, len(choices))
	for _, choice := range choices {
		if sessions[choice.Session] != nil { // or else it said bye meanwhile
			ids = append(ids, choice.Job)
		}
	}
	locked, err := u.ClaimChosen(ctx, store.ClaimChosenParams{Pool: pool, Ids: ids, Now: u.now})
	if err != nil {
		return fmt.Errorf("claim the chosen jobs: %w", err)
	}
	jobs := make(map[int64]*store.JobActive, len(locked))
	for i := range locked {
		jobs[locked[i].ID] = &locked[i]
	}
	var turns []string
	for _, choice := range choices {
		if jobs[choice.Job] != nil && strings.HasPrefix(choice.Turn, turnPrefix) {
			turns = append(turns, choice.Turn)
		}
	}
	if len(turns) > 1 {
		if err := u.LockTurns(ctx, store.LockTurnsParams{Pool: pool, FairnessKeys: turns, ServedAt: u.now}); err != nil {
			return fmt.Errorf("lock the turns: %w", err)
		}
	}
	// In the order of the choices, so that the turns are remembered in that order.
	for _, choice := range choices {
		job, ok := jobs[choice.Job]
		if !ok {
			continue // cancelled or moved a moment ago; its slot is filled next time
		}
		if err := s.give(ctx, u, job, sessions[choice.Session], handout); err != nil {
			return err
		}
		if strings.HasPrefix(choice.Turn, turnPrefix) {
			if err := u.TakeTurn(ctx, store.TakeTurnParams{Pool: pool, FairnessKey: choice.Turn, ServedAt: u.now}); err != nil {
				return fmt.Errorf("remember the turn: %w", err)
			}
		}
	}
	return nil
}

func (s *Service) give(ctx context.Context, u *unit, job *store.JobActive, session *store.WorkerSession, handout Handout) error {
	message, err := s.givenMessage(job)
	if err != nil {
		return err
	}
	give(job, session.ID, u.now)
	message.Attempt = job.Attempt
	if err := u.saveAttempt(ctx, job, session.Worker, store.AttemptGiven, nil); err != nil {
		return err
	}
	if err := u.changed(ctx, job, store.Waiting, store.Given, nil); err != nil {
		return err
	}
	if err := u.save(ctx, job); err != nil {
		return err
	}
	handout[session.ID] = append(handout[session.ID], message)
	return nil
}
