package jobs

import (
	"context"
	"fmt"
	"strings"

	"jobline/server/internal/api/worker"
	"jobline/server/internal/config"
	"jobline/server/internal/placer"
	"jobline/server/internal/store"
)

// forEachTurn is how many jobs of one turn the placer sees at once. More of them
// only matter if none of these fits a place that is free.
const forEachTurn = 100

// Slots are the free slots of one session that asks for work.
type Slots struct {
	Session store.WorkerSession
	Free    int
}

// Handout is what each session gets, by the session's ID.
type Handout map[int64][]worker.GivenJob

// HandOut gives waiting jobs of a pool to the sessions that ask, in the order
// they asked, and saves it. A job that is handed out belongs to its session from
// here on, whether or not the answer reaches it.
func (s *Service) HandOut(ctx context.Context, pool string, asking []Slots) (Handout, error) {
	handout := make(Handout)
	err := s.change(ctx, func(u *unit) error {
		if s.config.Pools[pool].Dispatch == config.Placed {
			return s.place(ctx, u, pool, asking, handout)
		}
		return s.claim(ctx, u, pool, asking, handout)
	})
	if err != nil {
		return nil, err
	}
	return handout, nil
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
	jobs, err := u.ClaimOldest(ctx, store.ClaimOldestParams{Pool: pool, Now: u.now, AtMost: len(slots)})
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

// place hands out the jobs of a placed pool as the placer decides.
func (s *Service) place(ctx context.Context, u *unit, pool string, asking []Slots, handout Handout) error {
	places := make([]placer.Place, 0, len(asking))
	sessions := make(map[int64]*store.WorkerSession, len(asking))
	for i := range asking {
		session := &asking[i].Session
		sessions[session.ID] = session
		place := placer.Place{Session: session.ID, Free: asking[i].Free, MaxSize: session.MaxSize}
		if session.Build != nil {
			place.Build = *session.Build
		}
		places = append(places, place)
	}
	rows, err := u.WaitingToBePlaced(ctx, store.WaitingToBePlacedParams{
		Pool: pool, Now: u.now, Largest: largest(places), ForEachKey: forEachTurn,
	})
	if err != nil {
		return fmt.Errorf("list what waits: %w", err)
	}
	if len(rows) == 0 {
		return nil
	}
	waiting := make([]placer.Job, 0, len(rows))
	var turns []string
	for _, row := range rows {
		job := placer.Job{ID: row.ID, Turn: row.TurnKey}
		if row.Size != nil {
			job.Size = *row.Size
		}
		waiting = append(waiting, job)
		turns = append(turns, row.TurnKey)
	}
	servedRows, err := u.Turns(ctx, store.TurnsParams{Pool: pool, Keys: turns})
	if err != nil {
		return fmt.Errorf("look up the turns: %w", err)
	}
	served := make(map[string]int64, len(servedRows))
	for _, row := range servedRows {
		served[row.FairnessKey] = row.Served
	}

	choices := placer.Choose(waiting, places, served, s.config.Pools[pool].Build)
	ids := make([]int64, 0, len(choices))
	for _, choice := range choices {
		ids = append(ids, choice.Job)
	}
	locked, err := u.ClaimChosen(ctx, store.ClaimChosenParams{Pool: pool, Ids: ids})
	if err != nil {
		return fmt.Errorf("claim the chosen jobs: %w", err)
	}
	jobs := make(map[int64]*store.JobActive, len(locked))
	for i := range locked {
		jobs[locked[i].ID] = &locked[i]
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
		if strings.HasPrefix(choice.Turn, "key:") {
			if err := u.TakeTurn(ctx, store.TakeTurnParams{Pool: pool, FairnessKey: choice.Turn, ServedAt: u.now}); err != nil {
				return fmt.Errorf("remember the turn: %w", err)
			}
		}
	}
	return nil
}

// largest returns the size of the largest job any place takes, or nil if one of
// them takes any.
func largest(places []placer.Place) *float64 {
	var size float64
	for _, place := range places {
		if place.MaxSize == nil {
			return nil
		}
		size = max(size, *place.MaxSize)
	}
	return &size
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
	if err := u.changed(ctx, job, store.Waiting, store.Given, nil, nil); err != nil {
		return err
	}
	if err := u.save(ctx, job); err != nil {
		return err
	}
	handout[session.ID] = append(handout[session.ID], message)
	return nil
}
