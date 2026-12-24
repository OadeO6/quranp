package test

import (
	"encoding/json"
	"errors"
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
	p := s.serve(freeAddress(t))
	eventually(t, 10*time.Second, "ready", p.ready)
	hello(t, p.address, session, "echo")

	// The worker asks first and is woken when the job comes. Without that the
	// dispatcher would only look once a second, and five jobs would take five.
	type answer struct {
		given worker.Given
		err   error
	}
	var job client.Job
	holding := []worker.AttemptRef{}
	began := time.Now()
	for i := range 5 {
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
	if took := time.Since(began); took > 3*time.Second {
		t.Errorf("a waiting worker heard of five jobs one after another in %s", took)
	}

	ref := worker.Started{Session: session, Job: job.Id, Attempt: 1}
	var verdict worker.AttemptVerdict
	if _, err := post(t.Context(), p.address, "/v1/worker/started", workerKey, ref, &verdict); err != nil || verdict.Verdict != worker.GoOn {
		t.Fatalf("started: %+v, %v", verdict, err)
	}
	finish := worker.Finish{Session: session, Job: job.Id, Attempt: 1, Outcome: worker.Done, Result: new(json.RawMessage(`{"said":"hi"}`))}
	if status, err := post(t.Context(), p.address, "/v1/worker/finish", workerKey, finish, nil); err != nil || status != http.StatusNoContent {
		t.Fatalf("finish: %d, %v", status, err)
	}
	eventually(t, 3*time.Second, "the project hears that it is done", func() bool {
		told := s.project.of(job.Id)
		return len(told) == 4 && told[3].To == client.Done && string(*told[3].Result) == `{"said":"hi"}`
	})
	if status, body := p.get("/v1/jobs/"+job.Id, clientKey); status != http.StatusOK || !strings.Contains(body, `"state":"done"`) {
		t.Errorf("%d %s", status, body)
	}
	_, metrics := p.get("/metrics", "")
	for _, name := range []string{`jobline_active 1`, `jobline_http_request_seconds_count{route="POST /v1/jobs",status="201"} 5`, `jobline_claim_seconds_count{pool="echo"}`, "jobline_db_connections_in_use"} {
		if !strings.Contains(metrics, name) {
			t.Errorf("the metrics lack %s", name)
		}
	}
}

func TestWhoMayCallAndWhat(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	p := s.serve(freeAddress(t))
	eventually(t, 10*time.Second, "ready", p.ready)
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
	p := s.serve(freeAddress(t))
	eventually(t, 10*time.Second, "ready", p.ready)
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
	given, took := ask()
	if len(given.Jobs) != 0 || took < 2900*time.Millisecond || took > 4*time.Second {
		t.Errorf("an ask of 3 seconds ended after %s with %v", took, given.Jobs)
	}
	if took := <-first; took > time.Second {
		t.Errorf("the older ask stayed open for %s", took)
	}
}

func TestToldToStopItEndsOpenAsksAndLeavesQuickly(t *testing.T) {
	s := newSiteOnSharedPostgres(t)
	p := s.serve(freeAddress(t))
	eventually(t, 10*time.Second, "ready", p.ready)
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
