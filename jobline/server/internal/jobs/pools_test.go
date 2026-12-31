package jobs

import (
	"math"
	"slices"
	"testing"
	"time"

	"jobline/server/internal/config"
)

func TestWhenAPoolCantWork(t *testing.T) {
	limit := config.Duration(2 * time.Minute)
	whatever := math.Inf(1)
	long := after(-time.Hour)
	seen := func(ago time.Duration, largest float64) presence {
		return presence{lastSeen: after(-ago), largest: largest}
	}
	alive := func(largest float64) presence { return presence{live: true, lastSeen: noon, largest: largest} }
	for name, test := range map[string]struct {
		workers []presence
		limit   config.Duration
		hearing time.Time
		size    float64
		want    Ability
	}{
		"a worker is alive":                     {[]presence{alive(whatever)}, limit, long, 9000, Able},
		"the last one left a moment ago":        {[]presence{seen(119*time.Second, whatever)}, limit, long, 10, Away},
		"the last one left long ago":            {[]presence{seen(2*time.Minute, whatever)}, limit, long, 10, Unable},
		"there never was one":                   {nil, limit, after(-2 * time.Minute), 10, Unable},
		"nobody could be heard until now":       {[]presence{seen(time.Hour, whatever)}, limit, after(-time.Minute), 10, Away},
		"its jobs wait however long":            {nil, 0, long, 10, Away},
		"the one alive takes just this":         {[]presence{alive(1200)}, limit, long, 1200, Able},
		"it is too large for the one alive":     {[]presence{alive(1200)}, limit, long, 1201, Unable},
		"the one for large ones left just now":  {[]presence{alive(1200), seen(time.Minute, whatever)}, limit, long, 3600, Away},
		"the one for large ones left long ago":  {[]presence{alive(1200), seen(time.Hour, whatever)}, limit, long, 3600, Unable},
		"a small one doesn't care who is there": {[]presence{alive(1200), seen(time.Hour, whatever)}, limit, long, 0, Able},
	} {
		t.Run(name, func(t *testing.T) {
			if got := reachOf(test.workers, test.limit, noon, test.hearing).ability(test.size); got != test.want {
				t.Errorf("got %d, want %d", got, test.want)
			}
		})
	}
}

func TestWhoGoesOnWaitingAndWhere(t *testing.T) {
	moves := config.Kind{Pools: []string{"slow", "fast"}, Moves: []config.Move{{From: "slow", To: "fast"}}}
	const slow, fast = "slow", "fast"
	for name, test := range map[string]struct {
		pool       string
		wished     []string
		slow, fast Ability
		failing    []string
		want       string
	}{
		"nothing is wrong":                            {"slow", []string{slow}, Able, Able, nil, "slow"},
		"its only pool can't work":                    {"slow", []string{slow}, Unable, Able, []string{slow}, "slow"},
		"its pool may come back":                      {"slow", []string{slow}, Away, Able, nil, "slow"},
		"wanted where a worker is":                    {"slow", []string{slow, fast}, Able, Able, nil, "fast"},
		"wanted where a worker may come back":         {"slow", []string{slow, fast}, Able, Away, nil, "slow"},
		"wanted where nobody can work":                {"slow", []string{slow, fast}, Able, Unable, []string{fast}, "slow"},
		"wanted back where moves don't lead":          {"fast", []string{fast, slow}, Able, Able, nil, "fast"},
		"moved, and the worker has just gone":         {"fast", []string{fast, slow}, Able, Away, nil, "slow"},
		"moved, and then the pool can't work":         {"fast", []string{fast, slow}, Able, Unable, []string{fast}, "slow"},
		"moved, and both have no worker":              {"fast", []string{fast, slow}, Away, Unable, []string{fast}, "slow"},
		"neither can work":                            {"fast", []string{slow, fast}, Unable, Unable, []string{slow, fast}, "fast"},
		"its own can't work, the other may come back": {"slow", []string{slow, fast}, Unable, Away, []string{slow}, "fast"},
		"who is left wants it elsewhere":              {"slow", []string{fast}, Able, Away, nil, "fast"},
		"who is left asked for what can't work":       {"slow", []string{fast}, Able, Unable, []string{fast}, "fast"},
		"wanted in a pool nobody knows":               {"slow", []string{slow, fast}, Able, Unknown, nil, "slow"},
	} {
		t.Run(name, func(t *testing.T) {
			got := settle(test.pool, test.wished, moves, map[string]Ability{"slow": test.slow, "fast": test.fast})
			left := len(test.failing) < len(test.wished)
			if !slices.Equal(got.failing, test.failing) || got.left != left || got.pool != test.want {
				t.Errorf("got %+v", got)
			}
			// Settled once, it stays as it is.
			if stay := slices.DeleteFunc(slices.Clone(test.wished), func(pool string) bool { return slices.Contains(got.failing, pool) }); left {
				again := settle(got.pool, stay, moves, map[string]Ability{"slow": test.slow, "fast": test.fast})
				if again.pool != got.pool || len(again.failing) > 0 {
					t.Errorf("then it goes on to %+v", again)
				}
			}
		})
	}
}
