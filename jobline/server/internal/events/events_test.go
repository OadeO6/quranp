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
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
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
	return deliverAndLog(t, db, url, slog.New(slog.DiscardHandler))
}

func deliverAndLog(t *testing.T, db *pgxpool.Pool, url string, log *slog.Logger) (stop func()) {
	t.Helper()
	secret, err := events.ParseSecret("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
	if err != nil {
		t.Fatal(err)
	}
	settings := config.Events{
		// So long that an event which hangs can't free the others by giving up.
		Timeout: config.Duration(time.Hour), FirstWait: config.Duration(20 * time.Millisecond), LongestWait: config.Duration(80 * time.Millisecond),
	}
	d := events.NewDeliverer(db, settings, url, secret, clock.Real{}, log)
	ctx, cancel := context.WithCancel(t.Context())
	stopped := make(chan struct{})
	go func() { defer close(stopped); d.Run(ctx) }()
	stop = func() { cancel(); <-stopped }
	t.Cleanup(stop)
	return stop
}

// eventually waits for what has to happen, however long a busy machine takes.
func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(2 * time.Minute); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("not within two minutes: %s", what)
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
	letGo := sync.OnceFunc(func() { close(let) })
	t.Cleanup(letGo) // the receiver can't close while a call hangs
	const others = 60
	put(t, db, 1, 2)
	for job := range int64(others) {
		put(t, db, job+2, 2)
	}
	deliver(t, db, r.URL)
	eventually(t, "all others arrive", func() bool { return len(r.got()) == 2*others })
	letGo()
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

// looks counts how often the outbox is looked at.
type looks struct{ count atomic.Int64 }

func (l *looks) TraceQueryStart(ctx context.Context, _ *pgx.Conn, query pgx.TraceQueryStartData) context.Context {
	if strings.Contains(query.SQL, "name: DueEvents") {
		l.count.Add(1)
	}
	return ctx
}
func (*looks) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

// notNoted counts the events that arrived although the deliverer couldn't note it, as it says
// itself. On a busy machine that happens, and each of them may be sent again.
type notNoted struct {
	slog.Handler
	count atomic.Int64
}

func (n *notNoted) Handle(_ context.Context, record slog.Record) error {
	record.Attrs(func(attribute slog.Attr) bool {
		if attribute.Key == "events" {
			n.count.Add(attribute.Value.Int64())
		}
		return true
	})
	return nil
}
func (*notNoted) Enabled(context.Context, slog.Level) bool { return true }

// When very many events wait, as after an outage, they are read many at a time: to look
// for each by itself would take longer than sending it. Each still arrives, once if that could
// be noted, and those of one job in their order.
func TestManyEventsAreReadTogether(t *testing.T) {
	t.Parallel()
	db := storetest.New(t)
	counted := &looks{}
	settings := db.Config()
	settings.ConnConfig.Tracer = counted
	pool, err := pgxpool.NewWithConfig(t.Context(), settings)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	const many = 1000
	if _, err := db.Exec(t.Context(), `
		INSERT INTO outbox (event_id, job_id, body, created_at, next_try_at)
		SELECT (n % 700) || '-' || (n / 700), n % 700, '{}', now(), now() FROM generate_series(0, $1::integer - 1) AS n`, many); err != nil {
		t.Fatal(err)
	}
	r := newReceiver(t, func(string, int) int { return 204 })
	began := time.Now()
	again := &notNoted{Handler: slog.DiscardHandler}
	stop := deliverAndLog(t, pool, r.URL, slog.New(again))
	eventually(t, "all arrive", func() bool {
		arrived := r.got()
		slices.Sort(arrived)
		return len(slices.Compact(arrived)) == many
	})
	stop()
	repeated := int(again.count.Load())
	arrived := r.got()
	for job := range many - 700 {
		if slices.Index(arrived, fmt.Sprintf("%d-0", job)) > slices.Index(arrived, fmt.Sprintf("%d-1", job)) {
			t.Errorf("the second event of job %d overtook the first", job)
		}
	}
	slices.Sort(arrived)
	if len(arrived) > many+repeated {
		t.Errorf("%d events arrived %d times, and only of %d it couldn't be noted", many, len(arrived), repeated)
	}
	// It also looks every second, and whenever the last of what it read have arrived.
	if most := int64(many/4) + int64(time.Since(began)/time.Second); counted.count.Load() > most {
		t.Errorf("it looked %d times for %d events, more than %d", counted.count.Load(), many, most)
	}
	t.Logf("%d looks, and of %d events it couldn't be noted that they arrived", counted.count.Load(), repeated)
	state, err := store.New(db).OutboxState(t.Context(), time.Now())
	if err != nil || int(state.Waiting) > repeated {
		t.Errorf("%d stay in the outbox: %v", state.Waiting, err)
	}
}
