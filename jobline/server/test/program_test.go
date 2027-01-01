package test

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/worker"
)

const session = "session-0000000001"

func TestAJobGoesThroughTheRealProgram(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	s.configure("start: 2s", "start: 20m") // the worker takes five jobs and starts only the last
	s.configure("ask_wait: 3s", "ask_wait: 10m")
	s.configure("lost_after: 2s", "lost_after: 20m") // it only asks, and gives no other sign of life
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	hello(t, p.address, session, "echo")

	// The worker asks first, and the job comes while it waits.
	type answer struct {
		given worker.Given
		err   error
	}
	var job client.Job
	holding := []worker.AttemptRef{}
	const given = 5
	for i := range given {
		asked := make(chan answer, 1)
		go func() {
			var a answer
			_, a.err = post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: holding}, &a.given)
			asked <- a
		}()
		time.Sleep(100 * time.Millisecond)
		job = enqueue(t, p.address, "echo", strconv.Itoa(i))
		got := <-asked
		if got.err != nil || len(got.given.Jobs) != 1 || got.given.Jobs[0].Job != job.Id {
			t.Fatalf("asked and got %+v, %v", got.given, got.err)
		}
		holding = append(holding, worker.AttemptRef{Job: job.Id, Attempt: 1})
	}
	const more = 40
	p.wakesThoseWhoWait(t, more, func() {
		// This one goes on waiting: the jobs that come are for another pool.
		_, _ = post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: holding}, nil)
	})

	ref := worker.Started{Session: session, Job: job.Id, Attempt: 1}
	var verdict worker.AttemptVerdict
	if _, err := post(t.Context(), p.address, "/v1/worker/started", workerKey, ref, &verdict); err != nil || verdict.Verdict != worker.GoOn {
		t.Fatalf("started: %+v, %v", verdict, err)
	}
	finish := worker.Finish{Session: session, Job: job.Id, Attempt: 1, Outcome: worker.Done, Result: new(json.RawMessage(`{"said":"hi"}`))}
	if status, err := post(t.Context(), p.address, "/v1/worker/finish", workerKey, finish, nil); err != nil || status != http.StatusNoContent {
		t.Fatalf("finish: %d, %v", status, err)
	}
	eventually(t, inTheEnd, "the project hears that it is done", func() bool {
		told := s.project.of(job.Id)
		return len(told) == 4 && told[3].To == client.Done && string(*told[3].Result) == `{"said":"hi"}`
	})
	if status, body := p.get("/v1/jobs/"+job.Id, clientKey); status != http.StatusOK || !strings.Contains(body, `"state":"done"`) {
		t.Errorf("%d %s", status, body)
	}
	_, metrics := p.get("/metrics", "")
	for _, name := range []string{`jobline_active 1`, fmt.Sprintf(`jobline_http_request_seconds_count{route="POST /v1/jobs",status="201"} %d`, given+more), `jobline_claim_seconds_count{pool="echo"}`, "jobline_db_connections_in_use"} {
		if !strings.Contains(metrics, name) {
			t.Errorf("the metrics lack %s", name)
		}
	}
}

// wakesThoseWhoWait holds that whoever waits for work is woken when jobs come. By
// itself the dispatcher looks once a second, so that many looks more than seconds
// can only come from the jobs. That says the same on a machine of any speed.
func (p *server) wakesThoseWhoWait(t *testing.T, count int, ask func()) {
	t.Helper()
	looks := func() int {
		t.Helper()
		_, metrics := p.get("/metrics", "")
		_, after, _ := strings.Cut(metrics, `jobline_claim_seconds_count{pool="echo"} `)
		number, _, _ := strings.Cut(after, "\n")
		looks, err := strconv.Atoi(number)
		if err != nil {
			t.Fatalf("the metrics don't count the looks: %v", err)
		}
		return looks
	}
	before := looks()
	go ask()
	eventually(t, inTheEnd, "somebody waits for work", func() bool { return looks() > before+2 })
	before = looks()
	began := time.Now()
	for i := range count {
		enqueue(t, p.address, "render", strconv.Itoa(i))
	}
	woken, seconds := looks()-before, int(time.Since(began).Seconds())
	t.Logf("%d looks in %d seconds for %d jobs", woken, seconds, count)
	if woken < seconds+count/4 {
		t.Errorf("for %d jobs in %d seconds there were only %d looks", count, seconds, woken)
	}
}

func TestWhoMayCallAndWhat(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	message := []byte(`{"kind":"echo","key":"a","holder":"h","input":{}}`)
	tests := []struct {
		name, path, key string
		message         []byte
		status          int
		code            string
	}{
		{"no key", "/v1/jobs", "", message, 401, "unauthorized"},
		{"an unknown key", "/v1/jobs", "jl_nobody", message, 401, "unauthorized"},
		{"a worker's key on the clients' side", "/v1/jobs", workerKey, message, 403, "unauthorized"},
		{"a client's key on the workers' side", "/v1/worker/hello", clientKey, []byte(`{}`), 403, "unauthorized"},
		{"not JSON", "/v1/jobs", clientKey, []byte(`{`), 400, "invalid"},
		{"a field missing", "/v1/jobs", clientKey, []byte(`{"kind":"echo"}`), 400, "invalid"},
		{"a name in capitals", "/v1/jobs", clientKey, []byte(`{"kind":"echo","key":"a","holder":"h","input":{},"Key":"b"}`), 400, "invalid"},
		{"a number too large to read", "/v1/worker/started", workerKey, []byte(`{"session":"` + session + `","job":"j","attempt":99999999999999999999}`), 400, "invalid"},
		{"a number beyond all measure", "/v1/jobs", clientKey, []byte(`{"kind":"echo","key":"a","holder":"h","input":{},"size":1e99999999}`), 400, "invalid"},
		{"a number next to nothing", "/v1/jobs", clientKey, []byte(`{"kind":"echo","key":"a","holder":"h","input":{},"size":1e-99999999}`), 400, "invalid"},
		{"broken UTF-8 in the key", "/v1/jobs", clientKey, []byte("{\"kind\":\"echo\",\"key\":\"a\xff\",\"holder\":\"h\",\"input\":{}}"), 400, "invalid"},
		{"broken UTF-8 in the input", "/v1/jobs", clientKey, []byte("{\"kind\":\"echo\",\"key\":\"a\",\"holder\":\"h\",\"input\":{\"x\":\"\xff\"}}"), 400, "invalid"},
		{"NUL in the address", "/v1/jobs/a%00/release", clientKey, []byte(`{"holder":"h"}`), 400, "invalid"},
		{"broken UTF-8 in the address", "/v1/jobs/%ff/release", clientKey, []byte(`{"holder":"h"}`), 400, "invalid"},
		{"over a mebibyte", "/v1/jobs", clientKey, []byte(`{"kind":"` + strings.Repeat("x", 1<<20) + `"}`), 413, "invalid"},
		{"an unknown kind", "/v1/jobs", clientKey, []byte(`{"kind":"nothing","key":"a","holder":"h","input":{}}`), 400, "invalid"},
		{"an unknown job", "/v1/jobs/j_none/release", clientKey, []byte(`{"holder":"h"}`), 404, "job_not_found"},
		{"an unknown session", "/v1/worker/report", workerKey, []byte(`{"session":"` + session + `","attempts":[]}`), 409, "session_over"},
		{"no such call", "/v1/nothing", clientKey, message, 404, "invalid"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			status, err := post(t.Context(), p.address, test.path, test.key, test.message, nil)
			refused, ok := errors.AsType[*refusal](err)
			if status != test.status || !ok || refused.problem.Code != test.code || refused.problem.Status != test.status {
				t.Errorf("got %d, %v", status, err)
			}
		})
	}
	for _, address := range []string{"/v1/jobs/%00", "/v1/jobs/%ff", "/v1/failed?kind=%00", "/v1/failed?reason=%ff", "/v1/failed?limit=501"} {
		if status, body := p.get(address, clientKey); status != http.StatusBadRequest {
			t.Errorf("%s was answered %d %s", address, status, body)
		}
	}
	enqueue(t, p.address, "echo", "before")
	s.command("keys", "withdraw", "client", "app")
	if status, _ := post(t.Context(), p.address, "/v1/jobs", clientKey, message, nil); status != http.StatusUnauthorized {
		t.Errorf("a withdrawn key was answered %d", status)
	}
}

func TestAnAskEndsWhenItsTimeIsOverOrANewOneComes(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	s.configure("ask_wait: 3s", "ask_wait: 10s")
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	hello(t, p.address, session, "echo")
	ask := func() (worker.Given, time.Duration) {
		start := time.Now()
		var given worker.Given
		if _, err := post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{}}, &given); err != nil {
			t.Error(err)
		}
		return given, time.Since(start)
	}
	first := make(chan time.Duration, 1)
	go func() {
		_, took := ask()
		first <- took
	}()
	time.Sleep(200 * time.Millisecond)
	given, second := ask()
	// On a busy machine the one sent first may come second. The dispatcher's own test
	// holds that it is the new one that stays open.
	ended, stayed := <-first, second
	if ended > stayed {
		ended, stayed = stayed, ended
	}
	if len(given.Jobs) != 0 || stayed < 9900*time.Millisecond || stayed > 30*time.Second {
		t.Errorf("an ask of 10 seconds ended after %s with %v", stayed, given.Jobs)
	}
	if ended > 9*time.Second { // by itself it would end after 10
		t.Errorf("the other ask of the same worker stayed open for %s", ended)
	}
}

func TestToldToStopItEndsOpenAsksAndLeavesQuickly(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	p := s.serve(freeAddress(t))
	eventually(t, inTheEnd, "ready", p.ready)
	hello(t, p.address, session, "echo")
	asked := make(chan error, 1)
	go func() {
		_, err := post(t.Context(), p.address, "/v1/worker/ask", workerKey, worker.Ask{Session: session, Free: 1, Holding: []worker.AttemptRef{}}, nil)
		asked <- err
	}()
	time.Sleep(200 * time.Millisecond)
	if took := p.stop(); took > 2*time.Second {
		t.Errorf("stopping took %s", took)
	}
	if err := <-asked; err != nil {
		t.Errorf("the open ask wasn't answered: %v", err)
	}
	if code := p.command.ProcessState.ExitCode(); code != 0 {
		t.Errorf("it left with %d", code)
	}
}
