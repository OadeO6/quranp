// Package test runs the real program as a process: over HTTP, against a real
// Postgres, with its events arriving at a receiver, and with kill -9.
package test

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/events"
	"jobline/server/internal/store/storetest"
)

const configuration = `
workers: {report_every: 200ms, lost_after: 2s, ask_wait: 3s}
events: {timeout: 2s, first_wait: 50ms, longest_wait: 500ms}
pools:
  echo: {dispatch: direct}
  slow: {dispatch: placed}
kinds:
  echo: {pools: [echo], tries: 5, limits: {start: 2s, run: 30s, stop: 1s}}
  render: {pools: [slow], tries: 5, limits: {start: 2s, run: 30s, stop: 1s}}
`

const (
	clientKey = "jl_client_key_for_tests"
	workerKey = "jl_worker_key_for_tests"
)

var secretText = "whsec_" + base64.StdEncoding.EncodeToString([]byte("a secret of at least 24 bytes"))

// program builds the server once for all tests.
var program = sync.OnceValues(func() (string, error) {
	folder, err := os.MkdirTemp("", "jobline-test-")
	if err != nil {
		return "", err
	}
	path := filepath.Join(folder, "jobline")
	arguments := []string{"build", "-o", path}
	if raceEnabled {
		arguments = append(arguments, "-race")
	}
	output, err := exec.Command("go", append(arguments, "jobline/server/cmd/jobline")...).CombinedOutput()
	if err != nil {
		return "", fmt.Errorf("build: %w: %s", err, output)
	}
	return path, nil
})

func TestMain(m *testing.M) {
	code := m.Run()
	if path, err := program(); err == nil {
		_ = os.RemoveAll(filepath.Dir(path))
	}
	os.Exit(code)
}

// site is one installation of Jobline: a database, a configuration and a
// project that receives events.
type site struct {
	t        testing.TB
	database string
	config   string
	project  *project
}

func newSite(t testing.TB, database string) *site {
	t.Helper()
	s := &site{t: t, database: database, config: filepath.Join(t.TempDir(), "jobline.yaml"), project: newProject(t)}
	if err := os.WriteFile(s.config, []byte(configuration), 0o600); err != nil {
		t.Fatal(err)
	}
	s.command("migrate")
	s.command("keys", "add", "-from-env", "CLIENT_KEY", "client", "app")
	s.command("keys", "add", "-from-env", "WORKER_KEY", "worker", "w")
	return s
}

// configure changes the configuration that the next servers read.
func (s *site) configure(from, to string) {
	s.t.Helper()
	raw, err := os.ReadFile(s.config)
	if err != nil {
		s.t.Fatal(err)
	}
	changed := strings.ReplaceAll(string(raw), from, to)
	if changed == string(raw) {
		s.t.Fatalf("the configuration doesn't say %q", from)
	}
	if err := os.WriteFile(s.config, []byte(changed), 0o600); err != nil {
		s.t.Fatal(err)
	}
}

func newSiteOnSharedPostgres(t *testing.T) *site {
	t.Helper()
	t.Parallel()
	return newSite(t, storetest.NewURL(t))
}

func (s *site) environment(listen string) []string {
	return append(
		os.Environ(), "JOBLINE_DATABASE_URL="+s.database, "JOBLINE_CONFIG="+s.config, "JOBLINE_LISTEN="+listen,
		"JOBLINE_EVENTS_URL="+s.project.URL, "JOBLINE_EVENTS_SECRET="+secretText,
		"CLIENT_KEY="+clientKey, "WORKER_KEY="+workerKey,
	)
}

func (s *site) command(arguments ...string) {
	s.t.Helper()
	path, err := program()
	if err != nil {
		s.t.Fatal(err)
	}
	command := exec.CommandContext(s.t.Context(), path, arguments...)
	command.Env = s.environment("")
	output, err := command.CombinedOutput()
	if err != nil {
		s.t.Fatalf("jobline %v: %v: %s", arguments, err, output)
	}
}

// server is one running copy of the program.
type server struct {
	t       testing.TB
	address string
	command *exec.Cmd
	log     *lockedBuffer
	exited  chan struct{}
}

type lockedBuffer struct {
	mu sync.Mutex
	bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.Buffer.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.Buffer.String()
}

func freeAddress(t testing.TB) string {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	return listener.Addr().String()
}

func (s *site) serve(address string) *server {
	s.t.Helper()
	path, err := program()
	if err != nil {
		s.t.Fatal(err)
	}
	p := &server{t: s.t, address: address, command: exec.Command(path, "serve"), log: &lockedBuffer{}, exited: make(chan struct{})}
	p.command.Env = s.environment(address)
	p.command.Stdout, p.command.Stderr = p.log, p.log
	if err := p.command.Start(); err != nil {
		s.t.Fatal(err)
	}
	go func() {
		_ = p.command.Wait()
		close(p.exited)
	}()
	s.t.Cleanup(func() {
		p.kill()
		if s.t.Failed() {
			s.t.Logf("the log of %s:\n%s", address, tail(p.log.String(), 4000))
		}
	})
	return p
}

func tail(text string, most int) string {
	if len(text) > most {
		return "…" + text[len(text)-most:]
	}
	return text
}

func (p *server) kill() {
	_ = p.command.Process.Kill()
	<-p.exited
}

// stop asks politely, and returns how long it took.
func (p *server) stop() time.Duration {
	start := time.Now()
	_ = p.command.Process.Signal(syscall.SIGTERM)
	<-p.exited
	return time.Since(start)
}

// answers says whether it has started: a spare isn't ready, and answers.
func (p *server) answers() bool {
	status, _ := p.get("/healthz", "")
	return status == http.StatusOK
}

func (p *server) ready() bool {
	status, _ := p.get("/readyz", "")
	return status == http.StatusOK
}

func (p *server) get(path, key string) (int, string) {
	request, err := http.NewRequest(http.MethodGet, "http://"+p.address+path, http.NoBody)
	if err != nil {
		p.t.Fatal(err)
	}
	if key != "" {
		request.Header.Set("Authorization", "Bearer "+key)
	}
	answer, err := (&http.Client{Timeout: 3 * time.Second}).Do(request)
	if err != nil {
		return 0, err.Error()
	}
	defer answer.Body.Close()
	body, _ := io.ReadAll(answer.Body)
	return answer.StatusCode, string(body)
}

// inTheEnd is how long a test waits for something that has to happen, when how
// soon isn't what it is about. A busy machine takes its time, and only a program
// that hangs takes this long. Where the time is what we promise, a test names it.
const inTheEnd = 2 * time.Minute

func eventually(t testing.TB, within time.Duration, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(within); time.Now().Before(deadline); time.Sleep(20 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("not within %s: %s", within, what)
}

// refusal is an answer that says no.
type refusal struct {
	status  int
	problem common.Problem
}

func (r *refusal) Error() string {
	return fmt.Sprintf("%d %s", r.status, r.problem.Code)
}

// post sends a message and reads the answer into into, if there is any.
func post(ctx context.Context, address, path, key string, message, into any) (int, error) {
	body, ok := message.([]byte)
	if !ok {
		var err error
		if body, err = json.Marshal(message); err != nil {
			return 0, err
		}
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://"+address+path, bytes.NewReader(body))
	if err != nil {
		return 0, err
	}
	request.Header.Set("Authorization", "Bearer "+key)
	request.Header.Set("Content-Type", "application/json")
	answer, err := http.DefaultClient.Do(request)
	if err != nil {
		return 0, err
	}
	defer answer.Body.Close()
	content, err := io.ReadAll(answer.Body)
	if err != nil {
		return 0, err
	}
	if answer.StatusCode >= 300 {
		r := &refusal{status: answer.StatusCode}
		if err := json.Unmarshal(content, &r.problem); err != nil {
			return answer.StatusCode, fmt.Errorf("%d, and not a problem: %s", answer.StatusCode, content)
		}
		return answer.StatusCode, r
	}
	if into != nil {
		return answer.StatusCode, json.Unmarshal(content, into)
	}
	return answer.StatusCode, nil
}

// insist repeats a call until it is answered, as the libraries do. A refusal is
// an answer, unless it says to try again.
func insist(ctx context.Context, address func() string, path, key string, message, into any) error {
	for {
		status, err := post(ctx, address(), path, key, message, into)
		if err == nil || status != 0 && status < http.StatusInternalServerError {
			return err
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(20 * time.Millisecond):
		}
	}
}

// project is what Jobline works for: it receives events and stores each once.
type project struct {
	*httptest.Server
	t      testing.TB
	secret events.Secret

	mu      sync.Mutex
	seen    map[string]bool
	stored  map[string][]client.JobChanged // by job, in the order they came
	repeats int
	refuse  int // so many of the next events are answered 500
}

func newProject(t testing.TB) *project {
	t.Helper()
	secret, err := events.ParseSecret(secretText)
	if err != nil {
		t.Fatal(err)
	}
	p := &project{t: t, secret: secret, seen: make(map[string]bool), stored: make(map[string][]client.JobChanged)}
	p.Server = httptest.NewServer(http.HandlerFunc(p.receive))
	t.Cleanup(p.Close)
	return p
}

func (p *project) receive(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil {
		return // the sender died halfway
	}
	id := r.Header.Get("Webhook-Id")
	seconds, err := strconv.ParseInt(r.Header.Get("Webhook-Timestamp"), 10, 64)
	at := time.Unix(seconds, 0)
	if err != nil || time.Since(at).Abs() > time.Minute || r.Header.Get("Webhook-Signature") != p.secret.Sign(id, at, body) {
		p.t.Errorf("an event with a wrong signature or time: %v", r.Header)
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	var event client.JobChangedEvent
	if err := json.Unmarshal(body, &event); err != nil || event.Id != id {
		p.t.Errorf("an event that can't be read: %v: %s", err, body)
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.refuse > 0 {
		p.refuse--
		w.WriteHeader(http.StatusInternalServerError)
		return
	}
	if p.seen[id] {
		p.repeats++
	} else {
		p.seen[id] = true
		p.stored[event.Data.Job] = append(p.stored[event.Data.Job], event.Data)
	}
	w.WriteHeader(http.StatusNoContent)
}

func (p *project) of(job string) []client.JobChanged {
	p.mu.Lock()
	defer p.mu.Unlock()
	return append([]client.JobChanged(nil), p.stored[job]...)
}

func enqueue(t testing.TB, address, kind, key string) client.Job {
	t.Helper()
	var job client.Job
	message := client.NewJob{Kind: kind, Key: key, Holder: "h-" + key, Input: json.RawMessage(`{"say":"hi"}`)}
	if _, err := post(t.Context(), address, "/v1/jobs", clientKey, message, &job); err != nil {
		t.Fatal(err)
	}
	return job
}

func hello(t testing.TB, address, session string, pools ...string) {
	t.Helper()
	message := worker.Hello{Session: session, Pools: pools, Slots: 4}
	if _, err := post(t.Context(), address, "/v1/worker/hello", workerKey, message, nil); err != nil {
		t.Fatal(err)
	}
}
