package placer_test

import (
	"fmt"
	"slices"
	"testing"
	"time"

	"jobline/server/internal/placer"
)

// waiting makes jobs, oldest first, one for each turn named.
func waiting(turns ...string) []placer.Job {
	jobs := make([]placer.Job, len(turns))
	for i, turn := range turns {
		jobs[i] = placer.Job{ID: int64(i + 1), Turn: turn}
	}
	return jobs
}

func chosen(choices []placer.Choice) []int64 {
	ids := make([]int64, 0, len(choices))
	for _, choice := range choices {
		ids = append(ids, choice.Job)
	}
	return ids
}

func one(free int) []placer.Place { return []placer.Place{{Session: 1, Free: free}} }

func TestTurnsGoRound(t *testing.T) {
	tests := map[string]struct {
		jobs   []placer.Job
		served map[string]int64
		free   int
		want   []int64
	}{
		"oldest first within a turn": {waiting("a", "a", "a"), nil, 2, []int64{1, 2}},
		"someone who comes after fifty is next": {
			waiting(append(slices.Repeat([]string{"many"}, 50), "one")...), map[string]int64{"many": 7}, 1, []int64{51},
		},
		"turns alternate":              {waiting("a", "a", "a", "b", "b", "c"), nil, 6, []int64{1, 4, 6, 2, 5, 3}},
		"served longest ago goes next": {waiting("a", "b", "c"), map[string]int64{"a": 3, "b": 1, "c": 2}, 3, []int64{2, 3, 1}},
		"never served goes first":      {waiting("a", "b"), map[string]int64{"a": 1}, 2, []int64{2, 1}},
		"nothing waits":                {nil, nil, 3, nil},
		"nothing is free":              {waiting("a"), nil, 0, nil},
	}
	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			if got := chosen(placer.Choose(test.jobs, one(test.free), test.served, "")); !slices.Equal(got, test.want) {
				t.Errorf("got %v, want %v", got, test.want)
			}
		})
	}
}

func TestAJobOnlyGoesWhereItFits(t *testing.T) {
	jobs := []placer.Job{{ID: 1, Turn: "a", Size: 90}, {ID: 2, Turn: "a", Size: 10}, {ID: 3, Turn: "b", Size: 50}}
	small, large := placer.Place{Session: 1, Free: 5, MaxSize: new(20.0)}, placer.Place{Session: 2, Free: 5, MaxSize: new(90.0)}

	if got := chosen(placer.Choose(jobs, []placer.Place{small}, nil, "")); !slices.Equal(got, []int64{2}) {
		t.Errorf("the small place got %v", got)
	}
	for _, choice := range placer.Choose(jobs, []placer.Place{small, large}, nil, "") {
		if choice.Session == small.Session && choice.Job != 2 {
			t.Errorf("job %d is too large for its place", choice.Job)
		}
	}
	if got := placer.Choose(jobs, []placer.Place{small, large}, nil, ""); len(got) != 3 {
		t.Errorf("%d of 3 jobs were placed", len(got))
	}
}

func TestOnlyTheWantedBuildGetsWork(t *testing.T) {
	places := []placer.Place{{Session: 1, Free: 1, Build: "old"}, {Session: 2, Free: 1, Build: "new"}, {Session: 3, Free: 1}}
	got := placer.Choose(waiting("a", "b", "c"), places, nil, "new")
	if len(got) != 1 || got[0].Session != 2 {
		t.Errorf("got %+v", got)
	}
}

func TestWorkSpreadsOverThePlaces(t *testing.T) {
	places := []placer.Place{{Session: 1, Free: 2}, {Session: 2, Free: 2}}
	count := make(map[int64]int)
	for _, choice := range placer.Choose(waiting("a", "b"), places, nil, "") {
		count[choice.Session]++
	}
	if count[1] != 1 || count[2] != 1 {
		t.Errorf("got %v", count)
	}
}

// Whatever waits: no job twice, no slot twice, and nobody is served twice while
// somebody else with a waiting job is still waiting for a first turn.
func TestNobodyIsPassedOver(t *testing.T) {
	jobs := make([]placer.Job, 0, 300)
	for i := range 300 {
		jobs = append(jobs, placer.Job{ID: int64(i), Turn: fmt.Sprintf("t%d", i*i%17)})
	}
	turns := make(map[string]bool)
	for _, job := range jobs {
		turns[job.Turn] = true
	}
	choices := placer.Choose(jobs, one(len(turns)), nil, "")
	seen, ids := make(map[string]bool), make(map[int64]bool)
	for _, choice := range choices {
		if seen[choice.Turn] {
			t.Fatalf("%s was served twice before everyone had a turn", choice.Turn)
		}
		if ids[choice.Job] {
			t.Fatalf("job %d was given twice", choice.Job)
		}
		seen[choice.Turn], ids[choice.Job] = true, true
	}
	if len(choices) != len(turns) {
		t.Errorf("%d slots filled of %d", len(choices), len(turns))
	}
}

func TestALongQueueIsPlacedQuickly(t *testing.T) {
	jobs := make([]placer.Job, 0, 10_000)
	for i := range 10_000 {
		jobs = append(jobs, placer.Job{ID: int64(i), Turn: fmt.Sprintf("t%d", i%500)})
	}
	start := time.Now()
	if got := placer.Choose(jobs, one(50), nil, ""); len(got) != 50 {
		t.Fatalf("placed %d", len(got))
	}
	if took := time.Since(start); took > 250*time.Millisecond {
		t.Errorf("placing 50 of 10,000 jobs took %s", took)
	}
}
