// Package store is Jobline's database: its layout as numbered migrations, its
// queries (written as SQL, generated into Go by sqlc), and how to open it.
package store

import (
	"context"
	"embed"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"slices"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgtype"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/jackc/pgx/v5/stdlib"
	"github.com/pressly/goose/v3"
	"github.com/pressly/goose/v3/lock"
)

//go:embed migrations/*.sql
var migrations embed.FS

// StepTimeout is the longest one step of work with the database may take: a
// transaction, or a query of its own. It is above what Postgres allows a
// statement, so it only counts when Postgres can't be heard. A connection that
// died without a word would otherwise hold a call, or a loop, for ever.
const StepTimeout = 6 * time.Second

// goneAfter is when Postgres gives up a transaction whose program doesn't go on with it, or
// doesn't take its answer. If the connection died without a word, nothing else ends it: the
// limit for a statement doesn't count while an answer is being sent. Until then it holds
// what it locked, such as the sessions of workers, whose signs of life wait for that. So
// this has to be over well before a worker counts as lost.
const goneAfter = 10 * time.Second

// Limited returns a context for one step of work with the database.
func Limited(ctx context.Context) (context.Context, context.CancelFunc) {
	return context.WithTimeoutCause(ctx, StepTimeout, errors.New("the database didn't answer in time"))
}

// PartitionsAhead is how many months of partitions exist beyond the present
// one, so that a server that can't create one has weeks to say so.
const PartitionsAhead = 2

// Open connects to the database with the limits a queue needs: short
// statements, and no transaction left open and forgotten.
func Open(ctx context.Context, url string) (*pgxpool.Pool, error) {
	return open(ctx, url, func(*pgxpool.Config) {})
}

// pulseConnections are enough for steps that take a moment and wait for nobody.
const pulseConnections = 3

// OpenPulse opens a few more connections to the same database, for what mustn't wait
// until other work gives one back: the workers' signs of life, and the look for workers
// that give none.
func OpenPulse(ctx context.Context, url string) (*pgxpool.Pool, error) {
	return open(ctx, url, func(settings *pgxpool.Config) {
		settings.MaxConns, settings.MinConns, settings.MinIdleConns = pulseConnections, 0, 0
	})
}

func open(ctx context.Context, url string, adjust func(*pgxpool.Config)) (*pgxpool.Pool, error) {
	settings, err := pgxpool.ParseConfig(url)
	if err != nil {
		return nil, fmt.Errorf("read the database address: %w", err)
	}
	adjust(settings)
	parameters := settings.ConnConfig.RuntimeParams
	parameters["application_name"] = "jobline"
	parameters["timezone"] = "UTC"
	parameters["statement_timeout"] = "5s"
	parameters["lock_timeout"] = "3s"
	parameters["idle_in_transaction_session_timeout"] = strconv.FormatInt(goneAfter.Milliseconds(), 10)
	parameters["tcp_user_timeout"] = strconv.FormatInt(goneAfter.Milliseconds(), 10)
	settings.ConnConfig.ConnectTimeout = 5 * time.Second
	settings.PingTimeout = 2 * time.Second
	settings.AfterConnect = func(_ context.Context, conn *pgx.Conn) error {
		conn.TypeMap().RegisterType(&pgtype.Type{
			Name: "timestamptz", OID: pgtype.TimestamptzOID,
			Codec: &pgtype.TimestamptzCodec{ScanLocation: time.UTC},
		})
		return nil
	}
	pool, err := pgxpool.NewWithConfig(ctx, settings)
	if err != nil {
		return nil, fmt.Errorf("open the database: %w", err)
	}
	return pool, nil
}

const (
	// migrateTries is how often Migrate begins again when it got in the way of the version
	// that is still at work, or that one in its, and migrateAgain how long it waits before.
	migrateTries = 40
	migrateAgain = time.Second
)

// Migrate brings the layout up to date. Several copies may call it at once; one
// does the work and the others wait for it.
//
// The version before may be at work meanwhile. A migration waits only shortly for its
// locks, because everybody else then waits behind it. It is all or nothing, so if it
// didn't get them it can begin again.
func Migrate(ctx context.Context, pool *pgxpool.Pool) error {
	for tries := 1; ; tries++ {
		err := migrate(ctx, pool)
		if err == nil || tries == migrateTries || !Unavailable(err) {
			return err
		}
		select {
		case <-ctx.Done():
			return err
		case <-time.After(migrateAgain):
		}
	}
}

func migrate(ctx context.Context, pool *pgxpool.Pool) error {
	locker, err := lock.NewPostgresSessionLocker()
	if err != nil {
		return fmt.Errorf("prepare the migration lock: %w", err)
	}
	return withProvider(pool, func(provider *goose.Provider) error {
		if _, err := provider.Up(ctx); err != nil {
			return fmt.Errorf("migrate the database: %w", err)
		}
		return nil
	}, goose.WithSessionLocker(locker))
}

// ErrNotMigrated says that the layout is older than this program needs.
var ErrNotMigrated = errors.New("the database isn't migrated: run `jobline migrate`")

// CheckMigrated returns ErrNotMigrated when a migration is still to be run. A
// newer layout is fine: a migration never breaks the version before it.
func CheckMigrated(ctx context.Context, pool *pgxpool.Pool) error {
	ctx, cancel := Limited(ctx)
	defer cancel()
	return withProvider(pool, func(provider *goose.Provider) error {
		pending, err := provider.HasPending(ctx)
		if err != nil {
			return fmt.Errorf("look at the migrations: %w", err)
		}
		if pending {
			return ErrNotMigrated
		}
		return nil
	})
}

func withProvider(pool *pgxpool.Pool, do func(*goose.Provider) error, options ...goose.ProviderOption) (err error) {
	files, err := fs.Sub(migrations, "migrations")
	if err != nil {
		return fmt.Errorf("find the migrations: %w", err)
	}
	db := stdlib.OpenDBFromPool(pool)
	defer func() { err = errors.Join(err, db.Close()) }()
	provider, err := goose.NewProvider(goose.DialectPostgres, db, files, options...)
	if err != nil {
		return fmt.Errorf("prepare the migrations: %w", err)
	}
	return do(provider)
}

// EnsurePartitions creates the monthly partitions of the history and the events
// for the present month and those ahead. It can run any number of times.
func EnsurePartitions(ctx context.Context, pool *pgxpool.Pool, now time.Time) error {
	ctx, cancel := Limited(ctx)
	defer cancel()
	month := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	for range PartitionsAhead + 1 {
		next := month.AddDate(0, 1, 0)
		for _, table := range []string{"job_history", "job_history_holder", "job_event"} {
			statement := fmt.Sprintf(
				"CREATE TABLE IF NOT EXISTS %s PARTITION OF %s FOR VALUES FROM ('%s') TO ('%s')",
				table+month.Format("_2006_01"), table, month.Format(time.RFC3339), next.Format(time.RFC3339),
			)
			if _, err := pool.Exec(ctx, statement); err != nil {
				return fmt.Errorf("create the partition of %s for %s: %w", table, month.Format("2006-01"), err)
			}
		}
		month = next
	}
	return nil
}

// Unavailable says whether an error means that the database couldn't be asked, or
// was too busy to answer, so that the same call may work a moment later.
func Unavailable(err error) bool {
	if refused, ok := errors.AsType[*pgconn.PgError](err); ok {
		// Classes: connection, resources, operator (such as a shutdown), and
		// transactions undone by others; 55P03 is the lock timeout.
		return slices.Contains([]string{"08", "53", "57", "40"}, refused.Code[:2]) || refused.Code == "55P03"
	}
	_, connecting := errors.AsType[*pgconn.ConnectError](err)
	_, network := errors.AsType[net.Error](err)
	return connecting || network || pgconn.Timeout(err) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF)
}

// OutOfTime says whether an error means that a step took longer than it may.
func OutOfTime(err error) bool {
	refused, ok := errors.AsType[*pgconn.PgError](err)
	return ok && refused.Code == "57014" || pgconn.Timeout(err) // the limit of Postgres for a statement, or ours for the step
}

// InTx runs do in one transaction: all of it is saved, or nothing. The context
// that do is given ends when the transaction has taken too long.
func InTx(ctx context.Context, pool *pgxpool.Pool, do func(context.Context, *Queries) error) error {
	ctx, cancel := Limited(ctx)
	defer cancel()
	return pgx.BeginFunc(ctx, pool, func(tx pgx.Tx) error { return do(ctx, New(tx)) }) //nolint:wrapcheck // do's own error, or pgx's about the transaction
}

// Close closes the pool, but doesn't wait for ever for a connection that is
// still in use.
func Close(pool *pgxpool.Pool) {
	closed := make(chan struct{})
	go func() { defer close(closed); pool.Close() }()
	select {
	case <-closed:
	case <-time.After(5 * time.Second):
	}
}
