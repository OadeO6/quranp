package jobs

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"jobline/server/internal/store"
)

// LoseWithoutWorker is the timers' second look at a job whose worker was lost.
var LoseWithoutWorker = (*Service).loseWithoutWorker

// Sweep does all that the timers do in a second, one after the other.
func (t *Timers) Sweep(ctx context.Context) error {
	return errors.Join(t.Listen(ctx), t.Watch(ctx), t.Settle(ctx))
}

// Unsettled reads every waiting job and names those that settle would change.
func Unsettled(ctx context.Context, s *Service, timers *Timers) ([]string, error) {
	rows, err := s.pool.Query(ctx, "SELECT public_id FROM job_active WHERE state = 'waiting' ORDER BY id")
	if err != nil {
		return nil, err
	}
	ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	queries := store.New(s.pool)
	reaches, err := s.reaches(ctx, queries, s.clock.Now(), timers.since())
	if err != nil {
		return nil, err
	}
	var left []string
	for _, id := range ids {
		job, err := queries.FindActive(ctx, id)
		if err != nil {
			return nil, err
		}
		wished, err := queries.WishedPools(ctx, store.WishedPoolsParams{JobID: job.ID, Here: job.Pool})
		if err != nil {
			return nil, err
		}
		decided := settle(job.Pool, wished, s.config.Kinds[job.Kind], abilitiesFor(&job, reaches))
		if len(decided.failing) > 0 || decided.pool != job.Pool {
			left = append(left, id)
		}
	}
	return left, nil
}

// always is for a test that says itself since when workers could be heard.
func always(hearing time.Time) func() time.Time { return func() time.Time { return hearing } }
