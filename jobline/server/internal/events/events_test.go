package events_test

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/events"
	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

// The example Standard Webhooks publishes, so that receivers with a ready-made
// checker understand us.
func TestTheSignatureIsTheStandardsOwn(t *testing.T) {
	secret, err := events.ParseSecret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
	if err != nil {
		t.Fatal(err)
	}
	got := secret.Sign("msg_p5jXN8AQM9LWM0D4loKWxJek", time.Unix(1614265330, 0), []byte(`{"test": 2432232314}`))
	if want := "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="; got != want {
		t.Errorf("got %s, want %s", got, want)
	}
}

func TestBadSecretsAreRefused(t *testing.T) {
	for _, text := range []string{"", "whsec_", "MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "whsec_***", "whsec_c2hvcnQ="} {
		if _, err := events.ParseSecret(text); err == nil {
			t.Errorf("%q was accepted", text)
		}
	}
}

// receiver answers as each test wants, and notes what arrives.
type receiver struct {
	*httptest.Server
	mu      sync.Mutex
	answer  func(id string, try int) int
	tries   map[string]int
	arrived []string
	at      map[string]time.Time
}

func newReceiver(t *testing.T, answer func(id string, try int) int) *receiver {
	t.Helper()
	r := &receiver{answer: answer, tries: make(map[string]int), at: make(map[string]time.Time)}
	r.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, request *http.Request) {
		_, _ = io.Copy(io.Discard, request.Body)
		id := request.Header.Get("Webhook-Id")
		r.mu.Lock()
		r.tries[id]++
		try := r.tries[id]
		r.mu.Unlock()
		status := r.answer(id, try)
		r.mu.Lock()
		defer r.mu.Unlock()
		if status < 300 {
			r.arrived = append(r.arrived, id)
			r.at[id] = time.Now()
		}
		if status >= 300 && status < 400 {
			w.Header().Set("Location", r.URL+"/elsewhere")
		}
		w.WriteHeader(status)
	}))
	t.Cleanup(r.Close)
	return r
}

func (r *receiver) got() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return slices.Clone(r.arrived)
}

// put adds the events of one job to the outbox, named job-number.
func put(t *testing.T, db *pgxpool.Pool, job int64, count int) {
	t.Helper()
	for number := range count {
		err := store.New(db).AddToOutbox(t.Context(), store.AddToOutboxParams{
			EventID: fmt.Sprintf("%d-%d", job, number), JobID: job, Body: json.RawMessage(`{}`), CreatedAt: clock.Real{}.Now(),
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

func deliver(t *testing.T, db *pgxpool.Pool, url string) (stop func()) {
	t.Helper()
	secret, err := events.ParseSecret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
	if err != nil {
		t.Fatal(err)
	}
	settings := config.Events{
		Timeout: config.Duration(20 * time.Second), FirstWait: config.Duration(20 * time.Millisecond), LongestWait: config.Duration(80 * time.Millisecond),
	}
	d := events.NewDeliverer(db, settings, url, secret, clock.Real{}, slog.New(slog.DiscardHandler))
	ctx, cancel := context.WithCancel(t.Context())
	stopped := make(chan struct{})
	go func() { defer close(stopped); d.Run(ctx) }()
	stop = func() { cancel(); <-stopped }
	t.Cleanup(stop)
	return stop
}

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(10 * time.Second); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("not within 10 seconds: %s", what)
}

func TestOnlyAnAnswerOfTwoHundredCounts(t *testing.T) {
	t.Parallel()
	db := storetest.New(t)
	answers := []int{500, 404, 302, 204}
	r := newReceiver(t, func(_ string, try int) int { return answers[min(try, len(answers))-1] })
	put(t, db, 1, 2)
	deliver(t, db, r.URL)
	eventually(t, "both arrive", func() bool { return len(r.got()) == 2 })
	if got := r.got(); !slices.Equal(got, []string{"1-0", "1-1"}) || r.tries["1-0"] != 4 {
		t.Errorf("arrived %v after %v tries", got, r.tries)
	}
	eventually(t, "the outbox is empty", func() bool {
		state, err := store.New(db).OutboxState(t.Context(), time.Now())
		return err == nil && state.Waiting == 0
	})
}

func TestAnEventThatHangsHoldsUpOnlyItsOwnJob(t *testing.T) {
	t.Parallel()
	db := storetest.New(t)
	let := make(chan struct{})
	r := newReceiver(t, func(id string, _ int) int {
		if id == "1-0" {
			<-let
		}
		return 204
	})
	const others = 60
	put(t, db, 1, 2)
	for job := range int64(others) {
		put(t, db, job+2, 2)
	}
	deliver(t, db, r.URL)
	eventually(t, "all others arrive", func() bool { return len(r.got()) == 2*others })
	close(let)
	eventually(t, "all arrive", func() bool { return len(r.got()) == 2*others+2 })
	if r.at["1-1"].Before(r.at["1-0"]) {
		t.Error("the second event of a job overtook the first")
	}
}

func TestStoppingHalfwayLosesNothing(t *testing.T) {
	t.Parallel()
	db := storetest.New(t)
	r := newReceiver(t, func(string, int) int { time.Sleep(20 * time.Millisecond); return 204 })
	for job := range int64(100) {
		put(t, db, job, 1)
	}
	stop := deliver(t, db, r.URL)
	eventually(t, "some arrive", func() bool { return len(r.got()) > 20 })
	stop()
	if len(r.got()) == 100 {
		t.Fatal("it stopped too late to show anything")
	}
	deliver(t, db, r.URL)
	eventually(t, "the rest arrives", func() bool {
		arrived := r.got()
		slices.Sort(arrived)
		return len(slices.Compact(arrived)) == 100
	})
}
