// Package leader makes sure that one copy of the server is active at a time.
//
// The active copy holds a Postgres advisory lock on a connection of its own.
// Postgres frees the lock when that connection ends, however it ends, and a
// spare that keeps asking gets it.
//
// The lock keeps one placer and one set of timers at work. It isn't what keeps
// jobs safe: during the moment in which a copy hasn't noticed yet that it lost
// the lock, the row locks and conditions of every transaction still hold.
package leader

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strconv"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	// The two halves of the lock's number. Locks on job keys use the other of
	// Postgres's two number spaces, so they never meet.
	lockClass, lockNumber = 0x4a6f624c, 1

	askEvery   = 500 * time.Millisecond
	checkEvery = time.Second
	closeIn    = 2 * time.Second

	// If this machine vanishes without a word, Postgres asks after it when it has heard
	// nothing for goneAfter, and then every goneAgain. It gives up with the first time it
	// asks after the limit for an answer is over, which is goneTries times goneAgain and a
	// second later: so after 17 s it frees the lock for a spare.
	goneAfter = 5 * time.Second
	goneAgain = 3 * time.Second
	goneTries = 3

	// answerIn is how long the database may take for an answer about the lock. To stop
	// waiting for one is to give the lock away, because it lives as long as the
	// connection: so a machine that is only slow mustn't look like one that is gone. It has
	// to end before Postgres can free the lock by itself, so that a copy which can't hear
	// the database any more stops before another begins.
	answerIn = 10 * time.Second
)

// Leader competes for the lock.
type Leader struct {
	settings *pgx.ConnConfig
	log      *slog.Logger
	active   atomic.Bool
	trouble  atomic.Pointer[error]
}

// ErrSpare says that another copy holds the lock.
var ErrSpare = errors.New("another copy is active")

// A Term is the work of the active copy. It gets ready, says so, and works until
// its context ends.
type Term func(ctx context.Context, ready func()) error

// New returns a Leader that will use its own connection to a database.
func New(url string, log *slog.Logger) (*Leader, error) {
	// The address may also hold settings of the pool, which only the pool's own
	// reader takes out.
	pool, err := pgxpool.ParseConfig(url)
	if err != nil {
		return nil, fmt.Errorf("read the database address: %w", err)
	}
	settings := pool.ConnConfig
	settings.ConnectTimeout = answerIn
	settings.RuntimeParams["application_name"] = "jobline-leader"
	settings.RuntimeParams["tcp_keepalives_idle"] = strconv.Itoa(int(goneAfter / time.Second))
	settings.RuntimeParams["tcp_keepalives_interval"] = strconv.Itoa(int(goneAgain / time.Second))
	settings.RuntimeParams["tcp_keepalives_count"] = strconv.Itoa(goneTries)
	settings.RuntimeParams["tcp_user_timeout"] = strconv.Itoa(int((goneAfter + goneTries*goneAgain + time.Second) / time.Millisecond))
	return &Leader{settings: settings, log: log}, nil
}

// Active says whether this copy holds the lock and is ready to work.
func (l *Leader) Active() bool { return l.active.Load() }

// Standing is nil when this copy is active, and otherwise says why it isn't.
func (l *Leader) Standing() error {
	if l.Active() {
		return nil
	}
	if trouble := l.trouble.Load(); trouble != nil {
		return *trouble
	}
	return errors.New("starting")
}

// Run waits for the lock and calls lead while holding it, again and again until
// ctx ends. The context given to lead ends as soon as the lock is lost; the lock
// isn't given up before lead has returned.
func (l *Leader) Run(ctx context.Context, lead Term) {
	for ctx.Err() == nil {
		if err := l.term(ctx, lead); err != nil && ctx.Err() == nil {
			l.trouble.Store(&err)
			l.log.WarnContext(ctx, "not active, trying again", "error", err)
		}
		sleep(ctx, askEvery)
	}
}

// term is one time of holding the lock, from asking for it to losing it.
func (l *Leader) term(ctx context.Context, lead Term) (err error) {
	conn, err := pgx.ConnectConfig(ctx, l.settings)
	if err != nil {
		return fmt.Errorf("connect: %w", err)
	}
	defer func() {
		closing, cancel := context.WithTimeout(context.WithoutCancel(ctx), closeIn)
		defer cancel()
		_ = conn.Close(closing) // it may be broken already, and then the lock is free too
	}()

	for {
		held, err := tryLock(ctx, conn)
		if err != nil {
			return err
		}
		if held {
			break
		}
		l.trouble.Store(new(ErrSpare))
		if !sleep(ctx, askEvery) {
			return ctx.Err() //nolint:wrapcheck // the program is stopping
		}
	}

	leading, stop := context.WithCancelCause(ctx)
	defer stop(nil)
	defer l.active.Store(false)
	ready := func() {
		l.active.Store(true)
		l.log.InfoContext(ctx, "active: this copy holds the lock and is ready")
	}

	done := make(chan error, 1)
	go func() { done <- lead(leading, ready) }()
	for {
		select {
		case err := <-done:
			return err
		case <-time.After(checkEvery):
			if err := check(leading, conn); err != nil {
				l.active.Store(false)
				stop(fmt.Errorf("lost the lock: %w", err))
				return errors.Join(context.Cause(leading), <-done)
			}
		}
	}
}

func tryLock(ctx context.Context, conn *pgx.Conn) (held bool, err error) {
	ctx, cancel := context.WithTimeout(ctx, answerIn)
	defer cancel()
	if err := conn.QueryRow(ctx, "SELECT pg_try_advisory_lock($1, $2)", lockClass, lockNumber).Scan(&held); err != nil {
		return false, fmt.Errorf("ask for the lock: %w", err)
	}
	return held, nil
}

// check asks the connection for a sign of life; the lock lives as long as it does.
func check(ctx context.Context, conn *pgx.Conn) error {
	ctx, cancel := context.WithTimeout(ctx, answerIn)
	defer cancel()
	if err := conn.Ping(ctx); err != nil {
		return fmt.Errorf("ping: %w", err)
	}
	return nil
}

// sleep waits, and says whether ctx is still alive afterwards.
func sleep(ctx context.Context, d time.Duration) bool {
	select {
	case <-ctx.Done():
		return false
	case <-time.After(d):
		return true
	}
}
