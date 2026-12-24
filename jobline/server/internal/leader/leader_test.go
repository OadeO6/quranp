package leader_test

import (
	"context"
	"errors"
	"log/slog"
	"sync/atomic"
	"testing"
	"time"

	"jobline/server/internal/leader"
	"jobline/server/internal/store/storetest"
)

// copyOfServer competes for the lock and counts how many lead at once.
type copyOfServer struct {
	*leader.Leader
	stop    context.CancelFunc
	stopped chan struct{}
}

func compete(t *testing.T, url string, leading, most *atomic.Int32) *copyOfServer {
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

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(5 * time.Second); time.Now().Before(deadline); time.Sleep(10 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("not within 5 seconds: %s", what)
}

func TestASpareTakesOverWhenTheActiveOneStops(t *testing.T) {
	url := storetest.NewURL(t)
	var leading, most atomic.Int32
	first := compete(t, url, &leading, &most)
	eventually(t, "the first becomes active", first.Active)
	second := compete(t, url, &leading, &most)
	time.Sleep(time.Second)
	if second.Active() {
		t.Fatal("two are active")
	}
	if !errors.Is(second.Standing(), leader.ErrSpare) || first.Standing() != nil {
		t.Errorf("the spare says %v, the active one %v", second.Standing(), first.Standing())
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
	var leading, most atomic.Int32
	c := compete(t, url, &leading, &most)
	eventually(t, "it becomes active", c.Active)
	if _, err := db.Exec(t.Context(), "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 'jobline-leader' AND datname = current_database()"); err != nil {
		t.Fatal(err)
	}
	eventually(t, "it notices", func() bool { return leading.Load() == 0 })
	eventually(t, "it is active again", func() bool { return c.Active() && leading.Load() == 1 })
}
