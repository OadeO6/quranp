package jobs_test

import (
	"errors"
	"fmt"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/jobs"
)

// between is a clock at which something happens the second time somebody looks at it. A
// worker's call looks once for the sign of life, which it saves by itself, and once more
// when it begins with what the call is about: so that thing comes in between.
type between struct {
	clock.Clock
	looks   int
	happens func()
}

func (b *between) Now() time.Time {
	if b.looks++; b.looks == 2 {
		b.happens()
	}
	return b.Clock.Now()
}

// A worker's sign of life is saved before its call has begun with anything else. The
// session may be over by the time it does, its job lost, and with another worker. Then
// the call changes nothing: an attempt that is over stays over, and the present one
// belongs to whoever has it.
func TestACallThatAByeOvertakes(t *testing.T) {
	settled, err := config.Parse([]byte(settings))
	if err != nil {
		t.Fatal(err)
	}
	type call func(s *jobs.Service, h *hand, job worker.GivenJob) (over bool, err error)
	calls := map[string]call{
		"started": func(s *jobs.Service, h *hand, job worker.GivenJob) (bool, error) {
			answer, err := s.Started(t.Context(), h.name, worker.Started{Session: h.session, Job: job.Job, Attempt: job.Attempt})
			return answer.Verdict == worker.Over, err
		},
		"report": func(s *jobs.Service, h *hand, job worker.GivenJob) (bool, error) {
			answer, err := s.Report(t.Context(), h.name, worker.Report{Session: h.session, Attempts: []worker.AttemptReport{
				{Job: job.Job, Attempt: job.Attempt, Marks: []worker.Mark{{Number: 99, Doing: "too late"}}},
			}})
			return len(answer.Attempts) == 1 && answer.Attempts[0].Verdict == worker.Over, err
		},
	}
	for _, outcome := range []worker.FinishOutcome{worker.Done, worker.Failed, worker.Stopped} {
		calls["finish "+string(outcome)] = func(s *jobs.Service, h *hand, job worker.GivenJob) (bool, error) {
			finish := worker.Finish{Session: h.session, Job: job.Job, Attempt: job.Attempt, Outcome: outcome}
			if outcome == worker.Failed {
				finish.Failure = &common.Failure{Reason: "too late"}
			}
			err := s.Finish(t.Context(), h.name, finish)
			if errors.Is(err, jobs.ErrAttemptOver) {
				return true, nil
			}
			return false, err
		}
	}
	for name, late := range calls {
		for _, givenAgain := range []bool{false, true} {
			t.Run(fmt.Sprintf("%s, given again %t", name, givenAgain), func(t *testing.T) {
				b := newBench(t)
				first, second := b.worker("first", "slow"), b.worker("second", "slow")
				made, _ := b.enqueue(render("slow", "a", "h"))
				job := first.takeOne()
				if name != "started" {
					first.start(job)
				}
				var again worker.GivenJob
				at := &between{Clock: b.clock, happens: func() {
					if err := insist(func() error { return b.Bye(t.Context(), first.name, worker.Bye{Session: first.session}) }); err != nil {
						t.Error(err)
					}
					if givenAgain {
						again = second.takeOne()
						second.start(again)
					}
				}}
				over, err := late(jobs.NewService(b.db, b.db, settled, at, &b.woken), first, job)
				if err != nil || !over || at.looks < 2 {
					t.Fatalf("the late call was taken: over %t, %v, after %d looks at the clock", over, err, at.looks)
				}
				got := b.get(made.Id)
				if !givenAgain {
					if got.State != client.Waiting {
						t.Fatalf("the job is %s", got.State)
					}
					again = second.takeOne()
					second.start(again)
					got = b.get(made.Id)
				}
				if got.State != client.Running || len(got.Attempts) != 2 || again.Attempt != 2 || got.Progress != nil || got.Attempts[0].State != "lost" {
					t.Fatalf("after the late call: %+v", got)
				}
				second.mustFinish(again, worker.Done)
				if got := b.get(made.Id); got.State != client.Done {
					t.Errorf("the job is %s", got.State)
				}
				ends := 0
				for _, state := range b.toldTo("h") {
					if state == client.Done || state == client.Failed || state == client.Cancelled {
						ends++
					}
				}
				if ends != 1 {
					t.Errorf("its holder heard %d ends", ends)
				}
				b.checkWaiting("the late call")
			})
		}
	}
}
