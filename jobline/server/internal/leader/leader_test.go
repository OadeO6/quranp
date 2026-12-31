package leader_test

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/url"
	"sync/atomic"
	"testing"
	"time"

	"jobline/server/internal/leader"
	"jobline/server/internal/store/storetest"
)

// copyOfServer competes for the lock and counts how many lead at once, and how often one
// began to.
type copyOfServer struct {
	*leader.Leader
	stop    context.CancelFunc
	stopped chan struct{}
}

func compete(t *testing.T, url string, leading, most, begun *atomic.Int32) *copyOfServer {
	t.Helper()
	l, err := leader.New(url, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	ctx, stop := context.WithCancel(t.Context())
	c := &copyOfServer{Leader: l, stop: stop, stopped: make(chan struct{})}
	go func() {
		defer close(c.stopped)
		l.Run(ctx, func(ctx context.Context, ready func()) error {
			ready()
			begun.Add(1)
			if now := leading.Add(1); now > most.Load() {
				most.Store(now)
			}
			<-ctx.Done()
			leading.Add(-1)
			return nil
		})
	}()
	t.Cleanup(func() { stop(); <-c.stopped })
	return c
}

// eventually waits for what has to happen, however long a busy machine takes. How
// soon a spare takes over is held by the real program's tests.
func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(2 * time.Minute); time.Now().Before(deadline); time.Sleep(10 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("not within two minutes: %s", what)
}

func TestASpareTakesOverWhenTheActiveOneStops(t *testing.T) {
	url := storetest.NewURL(t)
	var leading, most, begun atomic.Int32
	first := compete(t, url, &leading, &most, &begun)
	eventually(t, "the first becomes active", first.Active)
	second := compete(t, url, &leading, &most, &begun)
	// It asks for the lock again and again. Once it says that another has it, it did ask.
	eventually(t, "the second says that it is a spare", func() bool { return errors.Is(second.Standing(), leader.ErrSpare) || second.Active() })
	if second.Active() {
		t.Fatal("two are active")
	}
	if first.Standing() != nil {
		t.Errorf("the active one says %v", first.Standing())
	}
	first.stop()
	eventually(t, "the spare takes over", second.Active)
	if most.Load() != 1 {
		t.Errorf("%d led at once", most.Load())
	}
}

func TestLosingTheConnectionEndsTheTermAndANewOneBegins(t *testing.T) {
	url := storetest.NewURL(t)
	db := storetest.Open(t, url)
	var leading, most, begun atomic.Int32
	c := compete(t, url, &leading, &most, &begun)
	eventually(t, "it becomes active", c.Active)
	if _, err := db.Exec(t.Context(), "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'jobline-leader' AND datname = current_database()"); err != nil {
		t.Fatal(err)
	}
	eventually(t, "it notices", func() bool { return leading.Load() == 0 })
	eventually(t, "it is active again", func() bool { return c.Active() && leading.Load() == 1 })
}

// wire stands between a copy and its database. While it is held, nothing gets through.
type wire struct{ held atomic.Bool }

// through returns the address of a database behind a wire.
func through(t *testing.T, database string) (*wire, string) {
	t.Helper()
	address, err := url.Parse(database)
	if err != nil {
		t.Fatal(err)
	}
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = listener.Close() })
	w, target := &wire{}, address.Host
	pass := func(to io.WriteCloser, from io.Reader) {
		defer to.Close() // the other side sees the end either way
		buffer := make([]byte, 4<<10)
		for {
			n, err := from.Read(buffer)
			for w.held.Load() && t.Context().Err() == nil {
				time.Sleep(10 * time.Millisecond)
			}
			if err != nil {
				return
			}
			if _, err := to.Write(buffer[:n]); err != nil {
				return
			}
		}
	}
	go func() {
		for {
			from, err := listener.Accept()
			if err != nil {
				return
			}
			to, err := (&net.Dialer{}).DialContext(t.Context(), "tcp", target)
			if err != nil {
				_ = from.Close()
				continue
			}
			go pass(to, from)
			go pass(from, to)
		}
	}()
	address.Host = listener.Addr().String()
	return w, address.String()
}

// On a busy machine an answer can take seconds. To give the lock away for that would end
// all that the active copy is doing, and begin it again, just when there is the most to do.
func TestASlowAnswerDoesntEndTheTerm(t *testing.T) {
	w, url := through(t, storetest.NewURL(t))
	var leading, most, begun atomic.Int32
	c := compete(t, url, &leading, &most, &begun)
	eventually(t, "it becomes active", c.Active)
	w.held.Store(true)
	time.Sleep(5 * time.Second) // it asks every second, so an answer takes at least 4
	w.held.Store(false)
	time.Sleep(2 * time.Second) // and here it would have noticed that it gave up
	if !c.Active() || begun.Load() != 1 {
		t.Errorf("active: %t, after %d terms", c.Active(), begun.Load())
	}
}

// If the database can't be heard at all, the copy stops, and does so before Postgres takes
// it for gone and gives the lock to another.
func TestWithoutAnAnswerItStopsBeforeAnotherCanBegin(t *testing.T) {
	if leader.StopsWithin >= leader.FreedAfter {
		t.Errorf("it may lead for %s without an answer, and another may begin after %s", leader.StopsWithin, leader.FreedAfter)
	}
	w, url := through(t, storetest.NewURL(t))
	var leading, most, begun atomic.Int32
	c := compete(t, url, &leading, &most, &begun)
	eventually(t, "it becomes active", c.Active)
	w.held.Store(true)
	held := time.Now()
	eventually(t, "it stops", func() bool { return !c.Active() && leading.Load() == 0 })
	t.Logf("it stopped after %s", time.Since(held))
	w.held.Store(false)
	eventually(t, "it is active again", func() bool { return c.Active() && leading.Load() == 1 })
}
