package test

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strconv"
	"sync"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/store/storetest"
)

// BenchmarkJobs measures whole jobs a second through the real program: asked
// for, handed out, started, finished, and all four events told. Run it with
//
//	go test ./test/ -run xxx -bench Jobs -benchtime 2000x
func BenchmarkJobs(b *testing.B) {
	s := newSite(b, storetest.NewURL(b))
	p := s.serve(freeAddress(b))
	eventually(b, 10*time.Second, "ready", p.ready)
	http.DefaultTransport.(*http.Transport).MaxIdleConnsPerHost = 100 //nolint:errcheck,forcetypeassert // it is one

	const callers, workers, slots = 8, 8, 8
	var left sync.WaitGroup
	left.Add(b.N)
	for w := range workers {
		session := fmt.Sprintf("session-%016d", w)
		hello(b, p.address, session, "echo")
		go func() {
			for b.Context().Err() == nil {
				var given worker.Given
				_, err := post(b.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: slots, Holding: []worker.AttemptRef{}}, &given)
				if err != nil {
					return
				}
				var running sync.WaitGroup
				for _, job := range given.Jobs {
					running.Go(func() {
						_, err1 := post(b.Context(), p.address, "/v1/worker/started", workerKey, worker.Started{Session: session, Job: job.Job, Attempt: job.Attempt}, nil)
						_, err2 := post(b.Context(), p.address, "/v1/worker/finish", workerKey, worker.Finish{Session: session, Job: job.Job, Attempt: job.Attempt, Outcome: worker.Done}, nil)
						if err1 != nil || err2 != nil {
							b.Error(err1, err2)
						}
						left.Done()
					})
				}
				running.Wait()
			}
		}()
	}
	b.ResetTimer()
	start := time.Now()
	for c := range callers {
		go func() {
			for i := c; i < b.N; i += callers {
				message := client.NewJob{Kind: "echo", Key: strconv.Itoa(i), Holder: "h", Input: json.RawMessage(`{}`)}
				if _, err := post(b.Context(), p.address, "/v1/jobs", clientKey, message, nil); err != nil {
					b.Error(err)
				}
			}
		}()
	}
	left.Wait()
	b.ReportMetric(float64(b.N)/time.Since(start).Seconds(), "jobs/s")
	eventually(b, time.Minute, "every event is told", func() bool {
		s.project.mu.Lock()
		defer s.project.mu.Unlock()
		return len(s.project.seen) == 4*b.N
	})
	b.ReportMetric(float64(b.N)/time.Since(start).Seconds(), "jobs/s-told")
}
