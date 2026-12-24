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

// PartitionsAhead is how many months of partitions exist beyond the present
// one, so that a server that can't create one has weeks to say so.
const PartitionsAhead = 2

// Open connects to the database with the limits a queue needs: short
// statements, and no transaction left open and forgotten.
func Open(ctx context.Context, url string) (*pgxpool.Pool, error) {
	settings, err := pgxpool.ParseConfig(url)
	if err != nil {
		return nil, fmt.Errorf("read the database address: %w", err)
	}
	parameters := settings.ConnConfig.RuntimeParams
	parameters["application_name"] = "jobline"
	parameters["timezone"] = "UTC"
	parameters["statement_timeout"] = "10s"
	parameters["lock_timeout"] = "5s"
	parameters["idle_in_transaction_session_timeout"] = "10s"
	settings.ConnConfig.ConnectTimeout = 5 * time.Second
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

// Migrate brings the layout up to date. Several copies may call it at once; one
// does the work and the others wait for it.
func Migrate(ctx context.Context, pool *pgxpool.Pool) error {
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
	month := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	for range PartitionsAhead + 1 {
		next := month.AddDate(0, 1, 0)
		for _, table := range []string{"job_history", "job_event"} {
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

// InTx runs do in one transaction: all of it is saved, or nothing.
func InTx(ctx context.Context, pool *pgxpool.Pool, do func(*Queries) error) error {
	err := pgx.BeginFunc(ctx, pool, func(tx pgx.Tx) error { return do(New(tx)) })
	if err != nil {
		return fmt.Errorf("transaction: %w", err)
	}
	return nil
}
