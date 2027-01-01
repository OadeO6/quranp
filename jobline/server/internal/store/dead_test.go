package store_test

import (
	"context"
	"net"
	"net/url"
	"sync/atomic"
	"testing"
	"time"

	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

// A connection may die without a word while its transaction holds something, as a hand-out
// holds the sessions it gives to. Whoever needs that, such as a worker that gives a sign of
// life, waits until Postgres gives the transaction up. That has to be over long before the
// worker counts as lost, whatever Postgres was doing when the connection died.
func TestWhatADeadConnectionHeldIsSoonFree(t *testing.T) {
	// A worker counts as lost after 30 seconds, and gives a sign of life every 10. The last
	// one may have come 10 seconds before the connection died, and the next is tried again
	// after a second or two.
	const soon = 17 * time.Second
	for name, last := range map[string]string{
		"it waits for the next statement": "SELECT 1",
		"it is at work":                   "SELECT pg_sleep(3)",
		// More than fits into all the buffers on the way: so it goes on sending.
		"it sends an answer": "SELECT repeat('x', 1000000) FROM generate_series(1, 100)",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			address := storetest.NewURL(t)
			direct := storetest.Open(t, address)
			at := time.Now()
			if _, err := store.New(direct).SaveSession(t.Context(), store.SaveSessionParams{Worker: "w", Session: "s", Pools: []string{"p"}, Slots: 1, HelloAt: at}); err != nil {
				t.Fatal(err)
			}
			address, die := mortal(t, address)
			through, err := store.Open(t.Context(), address)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { store.Close(through) })
			tx, err := through.Begin(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if live, err := store.New(tx).LiveSessions(t.Context(), []int64{1}); err != nil || len(live) != 1 {
				t.Fatal(live, err)
			}
			die()
			died := time.Now()
			asking, stop := context.WithTimeout(t.Context(), time.Second)
			defer stop()
			if _, err := tx.Exec(asking, last); err == nil {
				t.Fatal("the connection isn't dead")
			}
			tries := 0
			for {
				tries++
				_, err := store.New(direct).SeeSession(t.Context(), store.SeeSessionParams{Worker: "w", Session: "s", LastSeenAt: at})
				held := time.Since(died)
				if err == nil {
					t.Logf("held for %s, %d tries", held.Round(100*time.Millisecond), tries)
					if tries == 1 {
						t.Error("nobody held it")
					}
					break
				}
				if !store.Unavailable(err) {
					t.Fatal(err)
				}
				if held > soon {
					t.Fatalf("after %s it is still held", held.Round(100*time.Millisecond))
				}
			}
		})
	}
}

// mortal stands between a program and Postgres. After die it passes no answer on, takes no
// new connection, and doesn't say that the program has gone: so does a machine that vanished.
func mortal(t *testing.T, address string) (between string, die func()) {
	t.Helper()
	database, err := url.Parse(address)
	if err != nil {
		t.Fatal(err)
	}
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = listener.Close() })
	postgres := database.Host
	database.Host = listener.Addr().String()
	var dead atomic.Bool
	pass := func(to, from net.Conn, answers bool) {
		buffer := make([]byte, 32<<10)
		for {
			n, err := from.Read(buffer)
			if dead.Load() && (answers || err != nil) {
				<-t.Context().Done()
			}
			if err == nil {
				_, err = to.Write(buffer[:n])
			}
			if err != nil {
				_ = to.Close()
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
			if dead.Load() {
				// Nor does anything new come through, such as the wish to cancel a statement.
				context.AfterFunc(t.Context(), func() { _ = from.Close() })
				continue
			}
			to, err := (&net.Dialer{}).DialContext(t.Context(), "tcp", postgres)
			if err != nil {
				_ = from.Close()
				continue
			}
			go pass(to, from, false)
			go pass(from, to, true)
		}
	}()
	return database.String(), func() { dead.Store(true) }
}
