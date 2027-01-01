package jobs

import (
	"context"
	"fmt"
	"math"
	"slices"
	"time"

	"jobline/server/internal/config"
	"jobline/server/internal/store"
)

// ReasonPoolUnavailable is why the job of somebody fails who asked for a pool
// that can't work.
const ReasonPoolUnavailable = "pool_unavailable"

const (
	// settleAtOnce is how many jobs are settled in one transaction at most. That fits well
	// into the time a step may take; where it doesn't, fewer are (pace).
	settleAtOnce = 200
	// settleFor is how long one look goes on with that. What is left follows with the
	// next.
	settleFor = time.Second
	// failAtOnce is how many holders of a job are told in one transaction that their
	// pool can't work. With more of them it goes on after the others had their turn.
	failAtOnce = 500
)

// Ability says whether a pool can work for a job.
type Ability int

// What a pool can be.
const (
	// Unknown: there is no such pool.
	Unknown Ability = iota
	// Able: it has a usable worker, free or busy.
	Able
	// Away: it has none, but not for so long that nobody should wait for it.
	Away
	// Unable: it has had none for too long.
	Unable
)

// presence is what is known of some of the usable workers of a pool: of those
// that take jobs up to the same size.
type presence struct {
	live bool
	// lastSeen is when one of them was last heard.
	lastSeen time.Time
	largest  float64
}

// reach is how large a job may be for a pool. Workers may refuse large ones, so a
// pool can be able for one job and not for another.
type reach struct {
	// able is the largest job that a live worker takes, and hoped the largest one
	// worth waiting for; below every size when there is none.
	able, hoped float64
}

// reachOf says what the workers of a pool can take. As with all silence, only the
// time counts in which workers could be heard.
func reachOf(workers []presence, limit config.Duration, now, hearing time.Time) reach {
	result := reach{able: math.Inf(-1), hoped: math.Inf(-1)}
	if limit == 0 || now.Before(hearing.Add(limit.Std())) {
		result.hoped = math.Inf(1)
	}
	for _, w := range workers {
		if w.live {
			result.able = max(result.able, w.largest)
		}
		if w.live || now.Before(w.lastSeen.Add(limit.Std())) {
			result.hoped = max(result.hoped, w.largest)
		}
	}
	return result
}

func (r reach) ability(size float64) Ability {
	switch {
	case size <= r.able:
		return Able
	case size <= r.hoped:
		return Away
	default:
		return Unable
	}
}

// sizeOf returns a job's size; one that has none fits everywhere.
func sizeOf(job *store.JobActive) float64 {
	if job.Size == nil {
		return 0
	}
	return *job.Size
}

// settlement is what becomes of a waiting job and of those who hold it.
type settlement struct {
	// failing are the pools that can't work: whoever asked for one of them fails. If
	// nobody asked for another, the job fails with them.
	failing []string
	left    bool
	// pool is where the job waits from here on, or where it failed. It is one that
	// somebody asked for.
	pool string
}

// settle decides who may go on waiting for a job, and where it waits. wished are the
// pools somebody who needs the job asked for, whoever asked first before the others.
//
// A holder fails only when the pool it asked for can't work, and then alone:
// nobody pays for what somebody else asked for. The job waits where somebody who
// is left asked for it. If there is a choice, it leaves a pool without a usable
// worker for one that has some, and follows the moves its kind allows.
func settle(pool string, wished []string, rules config.Kind, ability map[string]Ability) settlement {
	result := settlement{pool: pool}
	var left []string
	for _, wish := range wished {
		if ability[wish] == Unable {
			result.failing = append(result.failing, wish)
		} else {
			left = append(left, wish)
		}
	}
	result.left = len(left) > 0
	if !result.left {
		result.pool = wanted(pool, wished)
		return result
	}
	result.pool = wanted(pool, left)
	better := func(wish string) bool {
		return wish != result.pool && ability[wish] == Able &&
			(ability[result.pool] != Able || rules.AllowsMove(result.pool, wish))
	}
	if at := slices.IndexFunc(left, better); at >= 0 {
		result.pool = left[at]
	}
	return result
}

// wanted returns the present pool of a job if somebody asked for it there, and
// otherwise the one that somebody asked for first.
func wanted(pool string, wished []string) string {
	if len(wished) == 0 || slices.Contains(wished, pool) {
		return pool
	}
	return wished[0]
}

// reaches looks up what the workers of each pool can take.
func (s *Service) reaches(ctx context.Context, queries *store.Queries, now, hearing time.Time) (map[string]reach, error) {
	// After a takeover a session may still count as live that has long been silent.
	rows, err := queries.WorkersOfPools(ctx, now.Add(-s.config.Workers.LostAfter.Std()))
	if err != nil {
		return nil, fmt.Errorf("look at the workers of the pools: %w", err)
	}
	found := make(map[string]reach, len(s.config.Pools))
	for name, pool := range s.config.Pools {
		var workers []presence
		for _, row := range rows {
			if row.Pool != name || pool.Build != "" && row.Build != pool.Build {
				continue
			}
			found := presence{live: row.Live, lastSeen: row.LastSeenAt, largest: row.Largest}
			if pool.Dispatch == config.Direct {
				found.largest = math.Inf(1) // such a pool hands out jobs without looking at their sizes
			}
			workers = append(workers, found)
		}
		found[name] = reachOf(workers, pool.UnavailableAfter, now, hearing)
	}
	return found, nil
}

func abilitiesFor(job *store.JobActive, reaches map[string]reach) map[string]Ability {
	ability := make(map[string]Ability, len(reaches))
	for pool, r := range reaches {
		ability[pool] = r.ability(sizeOf(job))
	}
	return ability
}

// span is a range of sizes: above one, and up to another.
type span struct{ above, upTo float64 }

func (s span) empty() bool { return s.above >= s.upTo }

// spansToSettle says which sizes of jobs settle would do something about, if they
// wait in one pool while somebody wants them in another.
func spansToSettle(here, there reach, mayMove bool) []span {
	// Whoever wants them there fails,
	spans := []span{{above: there.hoped, upTo: math.Inf(1)}}
	// or they should go there.
	if mayMove {
		spans = append(spans, span{above: math.Inf(-1), upTo: there.able})
	} else {
		spans = append(spans, span{above: here.able, upTo: there.able})
	}
	return slices.DeleteFunc(spans, span.empty)
}

// toSettle finds waiting jobs that settle would do something about, at most so
// many. A job is among them when its pool can't work for it, or when somebody
// wants it elsewhere and that can't be, or can. While every pool works, that is one
// short question for each move a kind allows. Each question costs the same however
// many jobs wait and however many people want the same one.
func (s *Service) toSettle(ctx context.Context, queries *store.Queries, reaches map[string]reach, atMost int) ([]string, error) {
	var found []string
	known := make(map[string]bool)
	take := func(ids []string, err error) error {
		if err != nil {
			return fmt.Errorf("look for jobs whose pool can't work: %w", err)
		}
		for _, id := range ids {
			if !known[id] { // it may have to do with several pools
				known[id] = true
				found = append(found, id)
			}
		}
		return nil
	}
	for pool, r := range reaches {
		if left := atMost - len(found); left > 0 && !math.IsInf(r.hoped, 1) {
			err := take(queries.JobsTooLarge(ctx, store.JobsTooLargeParams{Pool: pool, Above: r.hoped, AtMost: left}))
			if err != nil {
				return nil, err
			}
		}
	}
	for name, kind := range s.config.Kinds {
		for _, here := range kind.Pools {
			for _, wanted := range kind.Pools {
				if here == wanted {
					continue
				}
				for _, sizes := range spansToSettle(reaches[here], reaches[wanted], kind.AllowsMove(here, wanted)) {
					left := atMost - len(found)
					if left <= 0 {
						return found, nil
					}
					err := take(queries.JobsWantedElsewhere(ctx, store.JobsWantedElsewhereParams{
						Kind: &name, Here: here, Wanted: wanted, Above: sizes.above, UpTo: sizes.upTo, AtMost: left,
					}))
					if err != nil {
						return nil, err
					}
				}
			}
		}
	}
	return found, nil
}

// settleWaiting finds the waiting jobs that settle would do something about, and does
// it. Before each transaction it asks anew which workers there are.
func (s *Service) settleWaiting(ctx context.Context, since func() time.Time) error {
	return s.workOff(ctx, waitingWork{
		limit: settleFor, pace: &s.settling,
		look: func(ctx context.Context) ([]string, error) { return s.lookToSettle(ctx, since) },
		do: func(ctx context.Context, u *unit, job *store.JobActive) (err error) {
			if u.together.reaches == nil {
				if u.together.reaches, err = s.reaches(ctx, u.Queries, u.now, since()); err != nil {
					return err
				}
			}
			_, err = s.settleLocked(ctx, u, job, u.together.reaches)
			return err
		},
		alone: func(ctx context.Context, id string) (more bool, err error) { return s.settleJob(ctx, id, since) },
	})
}

func (s *Service) lookToSettle(ctx context.Context, since func() time.Time) ([]string, error) {
	looking, cancel := store.Limited(ctx)
	defer cancel()
	queries := store.New(s.pool)
	reaches, err := s.reaches(looking, queries, s.clock.Now(), since())
	if err != nil {
		return nil, err
	}
	return s.toSettle(looking, queries, reaches, settleAtOnce)
}

// settleJob settles one job in a transaction of its own. It says whether there is more
// to do, for more holders than one step takes.
func (s *Service) settleJob(ctx context.Context, id string, since func() time.Time) (more bool, err error) {
	err = s.change(ctx, func(ctx context.Context, u *unit) error {
		more = false
		job, err := u.lockWithKey(ctx, id)
		if err != nil || job == nil || job.State != store.Waiting {
			return err
		}
		reaches, err := s.reaches(ctx, u.Queries, u.now, since())
		if err != nil {
			return err
		}
		more, err = s.settleLocked(ctx, u, job, reaches)
		return err
	})
	return more, err
}

// settleLocked decides about a waiting job that was found and is now locked, and does
// what follows.
func (s *Service) settleLocked(ctx context.Context, u *unit, job *store.JobActive, reaches map[string]reach) (more bool, err error) {
	rules, err := s.rules(job.Kind)
	if err != nil {
		return false, err
	}
	wished, err := u.wished(ctx, job)
	if err != nil {
		return false, err
	}
	decided := settle(job.Pool, wished, rules, abilitiesFor(job, reaches))
	if decided.left && len(decided.failing) == 0 && decided.pool == job.Pool {
		return false, nil // things have changed since it was found
	}
	alone := decided.failing
	if decided.left {
		// First the job goes where those want it who are left.
		if err := u.move(ctx, job, decided.pool); err != nil {
			return false, err
		}
	} else {
		// Everybody fails, each because of the pool they asked for, and the job in one
		// of these.
		alone = slices.DeleteFunc(slices.Clone(alone), func(pool string) bool { return pool == decided.pool })
	}
	room := failAtOnce
	for _, pool := range alone {
		told, err := s.failAlone(ctx, u, job, pool, room)
		if err != nil {
			return false, err
		}
		if room -= told; room == 0 {
			return true, u.save(ctx, job)
		}
	}
	if decided.left {
		return false, u.save(ctx, job)
	}
	job.Pool = decided.pool
	return false, u.finish(ctx, job, store.Failed, s.unavailable(job.Pool), nil)
}

// placeAgain chooses where a job waits that comes back from a worker. While it was
// there, others may have asked for it elsewhere, or those who wanted it here let go.
// Without this the next worker here could take it before the timers look.
func (s *Service) placeAgain(ctx context.Context, u *unit, job *store.JobActive, wished []string, rules config.Kind) error {
	if !slices.ContainsFunc(wished, func(pool string) bool { return pool != job.Pool }) {
		return nil
	}
	// Whether somebody has to give up is for the timers to say, which know since when
	// workers could be heard. Heard only since now, no pool counts as unable.
	reaches, err := s.reaches(ctx, u.Queries, u.now, u.now)
	if err != nil {
		return err
	}
	return u.move(ctx, job, settle(job.Pool, wished, rules, abilitiesFor(job, reaches)).pool)
}

// wished returns the pools in which those who need a job want it to run, whoever
// asked first before the others.
func (u *unit) wished(ctx context.Context, job *store.JobActive) ([]string, error) {
	if u.together != nil {
		return u.together.wished(job), nil
	}
	pools, err := u.WishedPools(ctx, store.WishedPoolsParams{JobID: job.ID, Here: job.Pool})
	if err != nil {
		return nil, fmt.Errorf("look up where the job is wanted: %w", err)
	}
	return pools, nil
}

func (s *Service) unavailable(pool string) *Failure {
	limit := s.config.Pools[pool].UnavailableAfter.Std()
	return &Failure{Reason: ReasonPoolUnavailable, Message: fmt.Sprintf("pool %s has had no worker for this job for %s", pool, limit)}
}

// failAlone lets those go who want a waiting job in a pool that can't work, at most so
// many, and tells them that for them the job failed. The others hear nothing of it. It
// returns how many they were.
func (s *Service) failAlone(ctx context.Context, u *unit, job *store.JobActive, pool string, atMost int) (int, error) {
	if err := u.keepWishes(ctx, job); err != nil {
		return 0, err
	}
	failing, err := u.releaseWishers(ctx, job, pool, atMost)
	if err != nil {
		return 0, err
	}
	if len(failing) == 0 {
		return 0, nil
	}
	if err := u.note(ctx, job.ID, job.Attempt, ReasonPoolUnavailable, map[string]any{"holders": failing, "pool": pool}); err != nil {
		return 0, err
	}
	job.Sequence++
	n := aboutActive(ctx, job, store.Failed)
	n.holders, n.from, n.failure = failing, store.Waiting, s.unavailable(pool)
	return len(failing), u.tell(ctx, n)
}

func (u *unit) releaseWishers(ctx context.Context, job *store.JobActive, pool string, atMost int) ([]string, error) {
	if u.together != nil {
		return u.together.release(job, pool, u.now), nil
	}
	names, err := u.ReleaseWishers(ctx, store.ReleaseWishersParams{JobID: job.ID, Pool: pool, ReleasedAt: u.now, AtMost: atMost})
	if err != nil {
		return nil, fmt.Errorf("release the holders: %w", err)
	}
	return names, nil
}

// move changes where a waiting job waits. The job must be saved afterwards.
func (u *unit) move(ctx context.Context, job *store.JobActive, pool string) error {
	if pool == job.Pool {
		return nil
	}
	if err := u.keepWishes(ctx, job); err != nil {
		return err
	}
	if err := u.note(ctx, job.ID, job.Attempt, "moved", map[string]any{"from": job.Pool, "to": pool}); err != nil {
		return err
	}
	job.Pool = pool
	u.queue(pool)
	return nil
}

// keepWishes writes down for holders from before wishes were kept that they want the
// job where it is now.
func (u *unit) keepWishes(ctx context.Context, job *store.JobActive) error {
	if u.together != nil && !u.together.keepWishes(job) {
		return nil
	}
	err := u.KeepWishes(ctx, store.KeepWishesParams{JobID: job.ID, Here: job.Pool, Kind: &job.Kind, Size: new(sizeOf(job))})
	if err != nil {
		return fmt.Errorf("keep where the holders want the job: %w", err)
	}
	return nil
}
