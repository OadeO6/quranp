package placer_test

import (
	"fmt"
	"slices"
	"testing"
	"time"

	"jobline/server/internal/placer"
)

var noon = time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)

func minute(n int) time.Time { return noon.Add(time.Duration(n) * time.Minute) }

// waiting makes jobs, one for each turn named, a minute apart from noon.
func waiting(turns ...string) []placer.Job {
	jobs := make([]placer.Job, len(turns))
	for i, turn := range turns {
		jobs[i] = placer.Job{ID: int64(i + 1), Turn: turn, QueuedAt: minute(i)}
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
	at := func(minutes int) placer.Served { return placer.Served{At: minute(minutes), Order: int64(minutes)} }
	tests := map[string]struct {
		jobs   []placer.Job
		served map[string]placer.Served
		free   int
		want   []int64
	}{
		"oldest first within a turn": {waiting("a", "a", "a"), nil, 2, []int64{1, 2}},
		"turns alternate":            {waiting("a", "a", "a", "b", "b", "c"), nil, 6, []int64{1, 4, 6, 2, 5, 3}},
		"who sends one after fifty isn't number 51": {
			waiting(append(slices.Repeat([]string{"many"}, 50), "one")...), map[string]placer.Served{"many": at(40)}, 2, []int64{1, 51},
		},
		"served longest ago goes next": {
			waiting("a", "b", "c"), map[string]placer.Served{"a": at(63), "b": at(61), "c": at(62)}, 3, []int64{2, 3, 1},
		},
		"someone new goes before the second job of whoever was served since": {
			waiting("a", "new"), map[string]placer.Served{"a": at(10)}, 2, []int64{2, 1},
		},
		"someone who came back isn't passed by those who came after": {
			waiting("back", "new1", "new2", "new3"), map[string]placer.Served{"back": {At: minute(-5)}}, 2, []int64{1, 2},
		},
		"nothing waits":   {nil, nil, 3, nil},
		"nothing is free": {waiting("a"), nil, 0, nil},
	}
	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			if got := chosen(placer.Choose(test.jobs, one(test.free), test.served, minute(100))); !slices.Equal(got, test.want) {
				t.Errorf("got %v, want %v", got, test.want)
			}
		})
	}
}

func TestWhatWasServedAtTheSameInstantKeepsItsOrder(t *testing.T) {
	served := map[string]placer.Served{"a": {At: noon, Order: 3}, "b": {At: noon, Order: 1}, "c": {At: noon, Order: 2}}
	if got := chosen(placer.Choose(waiting("a", "b", "c"), one(3), served, minute(100))); !slices.Equal(got, []int64{2, 3, 1}) {
		t.Errorf("got %v", got)
	}
}

func TestAJobOnlyGoesWhereItFits(t *testing.T) {
	jobs := []placer.Job{{ID: 1, Turn: "a", Size: 90}, {ID: 2, Turn: "a", Size: 10}, {ID: 3, Turn: "b", Size: 50}}
	small, large := placer.Place{Session: 1, Free: 5, MaxSize: new(20.0)}, placer.Place{Session: 2, Free: 5, MaxSize: new(90.0)}

	if got := chosen(placer.Choose(jobs, []placer.Place{small}, nil, noon)); !slices.Equal(got, []int64{2}) {
		t.Errorf("the small place got %v", got)
	}
	choices := placer.Choose(jobs, []placer.Place{small, large}, nil, noon)
	for _, choice := range choices {
		if choice.Session == small.Session && choice.Job != 2 {
			t.Errorf("job %d is too large for its place", choice.Job)
		}
	}
	if len(choices) != 3 {
		t.Errorf("%d of 3 jobs were placed", len(choices))
	}
}

func TestOnlyPlacesWithTheWantedBuildCount(t *testing.T) {
	places := []placer.Place{{Session: 1, Build: "old"}, {Session: 2, Build: "new"}, {Session: 3}}
	if got := placer.Running("new", places); len(got) != 1 || got[0].Session != 2 {
		t.Errorf("got %+v", got)
	}
	if got := placer.Running("", places); len(got) != 3 {
		t.Errorf("a pool without a build takes everybody, not %+v", got)
	}
}

func TestWorkSpreadsOverThePlaces(t *testing.T) {
	places := []placer.Place{{Session: 1, Free: 2}, {Session: 2, Free: 2}}
	count := make(map[int64]int)
	for _, choice := range placer.Choose(waiting("a", "b"), places, nil, noon) {
		count[choice.Session]++
	}
	if count[1] != 1 || count[2] != 1 {
		t.Errorf("got %v", count)
	}
}

// New turns keep coming, more than there are slots. Whoever was served once and
// waits for a second time must still get their turn soon.
func TestNobodyWaitsForEver(t *testing.T) {
	served := map[string]placer.Served{"back": {At: noon, Order: 1}}
	jobs := []placer.Job{{ID: 0, Turn: "back", QueuedAt: minute(1)}}
	for round := 1; round <= 50; round++ {
		for i := range 3 {
			jobs = append(jobs, placer.Job{ID: int64(round*10 + i), Turn: fmt.Sprintf("new%d-%d", round, i), QueuedAt: minute(round)})
		}
		for _, choice := range placer.Choose(jobs, one(1), served, minute(round)) {
			if choice.Turn == "back" {
				if round > 2 {
					t.Errorf("only in round %d", round)
				}
				return
			}
			served[choice.Turn] = placer.Served{At: minute(round), Order: int64(round + 1)}
			jobs = slices.DeleteFunc(jobs, func(job placer.Job) bool { return job.ID == choice.Job })
		}
	}
	t.Error("never")
}

// Whatever waits: no job twice, and nobody is served twice while somebody else is
// still waiting for a first turn.
func TestEverybodyHasATurnBeforeAnybodyHasTwo(t *testing.T) {
	jobs := make([]placer.Job, 0, 300)
	turns := make(map[string]bool)
	for i := range 300 {
		jobs = append(jobs, placer.Job{ID: int64(i), Turn: fmt.Sprintf("t%d", i*i%17), QueuedAt: minute(i)})
		turns[jobs[i].Turn] = true
	}
	seen, ids := make(map[string]bool), make(map[int64]bool)
	for _, choice := range placer.Choose(jobs, one(len(turns)), nil, minute(1000)) {
		if seen[choice.Turn] {
			t.Fatalf("%s was served twice before everyone had a turn", choice.Turn)
		}
		if ids[choice.Job] {
			t.Fatalf("job %d was given twice", choice.Job)
		}
		seen[choice.Turn], ids[choice.Job] = true, true
	}
	if len(seen) != len(turns) {
		t.Errorf("%d of %d turns were served", len(seen), len(turns))
	}
}

func TestALongQueueIsPlacedQuickly(t *testing.T) {
	jobs := make([]placer.Job, 0, 10_000)
	for i := range 10_000 {
		jobs = append(jobs, placer.Job{ID: int64(i), Turn: fmt.Sprintf("t%d", i%500), QueuedAt: noon.Add(time.Duration(i) * time.Millisecond)})
	}
	start := time.Now()
	if got := placer.Choose(jobs, one(50), nil, minute(1000)); len(got) != 50 {
		t.Fatalf("placed %d", len(got))
	}
	if took := time.Since(start); took > time.Second {
		t.Errorf("placing 50 of 10,000 jobs took %s", took)
	}
}
