// Package storetest gives each test a database of its own on a real Postgres.
package storetest

import (
	"context"
	"fmt"
	"io"
	"log"
	"math/rand/v2"
	"net"
	"net/netip"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	hostconfig "github.com/moby/moby/api/types/container"
	"github.com/moby/moby/api/types/network"
	"github.com/testcontainers/testcontainers-go"
	"github.com/testcontainers/testcontainers-go/modules/postgres"

	"jobline/server/internal/store"
)

const image = "postgres:18.7-trixie"

// shared is the server that the tests of one program share, and what this
// program has on it.
//
// Several programs may use the server at the same time, and it may outlive them
// all. So each holds a lock on it for as long as it lives, and names its databases
// after that lock. Every program begins by dropping those whose lock nobody holds:
// one that was killed could take nothing with it. The Python libraries' tests go
// by the same names and locks (jobline_testing.databases).
type shared struct {
	url  string
	run  int64
	held *pgx.Conn // never used again: the lock is free when it ends
	made atomic.Int64
}

// server starts one Postgres for all tests of a package; testcontainers removes
// it when the test program ends, however it ends. If TEST_POSTGRES names a server,
// such as postgresql://user:password@127.0.0.1:5432, the tests use that one, which
// saves the start on a slow machine.
var server = sync.OnceValues(func() (*shared, error) {
	ctx := context.Background()
	url, err := os.Getenv("TEST_POSTGRES")+"/postgres?sslmode=disable", error(nil)
	if os.Getenv("TEST_POSTGRES") == "" {
		_, url, err = start(ctx)
	}
	if err != nil {
		return nil, err
	}
	s := &shared{url: url, run: rand.Int64()} //nolint:gosec // a name, and nothing secret
	if s.held, err = pgx.Connect(ctx, url); err != nil {
		return nil, fmt.Errorf("connect: %w", err)
	}
	if _, err := s.held.Exec(ctx, "SELECT pg_advisory_lock($1)", s.run); err != nil {
		return nil, fmt.Errorf("take this program's lock: %w", err)
	}
	if err := s.dropLeftovers(ctx); err != nil {
		return nil, err
	}
	return s, s.prepareTemplate(ctx)
})

var ofARun = regexp.MustCompile("^test_([0-9a-f]{16})_")

// name is that of a database of this program.
func (s *shared) name(which string) string { return fmt.Sprintf("test_%016x_%s", s.run, which) }

// dropLeftovers drops the databases of programs that aren't there any more.
func (s *shared) dropLeftovers(ctx context.Context) error {
	rows, err := s.held.Query(ctx, "SELECT datname::text FROM pg_database")
	if err != nil {
		return fmt.Errorf("list the databases: %w", err)
	}
	names, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return fmt.Errorf("list the databases: %w", err)
	}
	ofRuns := make(map[int64][]string)
	for _, name := range names {
		if found := ofARun.FindStringSubmatch(name); found != nil {
			run, err := strconv.ParseInt(found[1], 16, 64)
			if err != nil {
				continue // it begins like one of ours, and isn't
			}
			ofRuns[run] = append(ofRuns[run], name)
		}
	}
	for run, names := range ofRuns {
		var free bool
		if err := s.held.QueryRow(ctx, "SELECT pg_try_advisory_lock($1)", run).Scan(&free); err != nil {
			return fmt.Errorf("ask for a lock: %w", err)
		}
		if !free {
			continue // it is alive, or somebody else is dropping them
		}
		for _, name := range names {
			if err := drop(ctx, s.url, name); err != nil {
				return err
			}
		}
		if _, err := s.held.Exec(ctx, "SELECT pg_advisory_unlock($1)", run); err != nil {
			return fmt.Errorf("give a lock back: %w", err)
		}
	}
	return nil
}

func drop(ctx context.Context, url, name string) error {
	return execute(ctx, url, "DROP DATABASE IF EXISTS "+name+" WITH (FORCE)")
}

func start(ctx context.Context, more ...testcontainers.ContainerCustomizer) (*postgres.PostgresContainer, string, error) {
	options := append([]testcontainers.ContainerCustomizer{
		postgres.WithUsername("postgres"), postgres.WithPassword("postgres"),
		postgres.BasicWaitStrategies(),
		// Without fsync commits are quick, and only a crash of the whole machine loses
		// any. synchronous_commit stays on: some tests kill the server.
		testcontainers.WithCmdArgs("-c", "fsync=off", "-c", "max_connections=300"),
		testcontainers.WithLogger(log.New(io.Discard, "", 0)),
	}, more...)
	container, err := postgres.Run(ctx, image, options...)
	if err != nil {
		return nil, "", fmt.Errorf("start Postgres: %w", err)
	}
	url, err := container.ConnectionString(ctx, "sslmode=disable")
	if err != nil {
		return nil, "", fmt.Errorf("ask for the address: %w", err)
	}
	return container, url, nil
}

// StartPostgres starts a Postgres of the test's own, which it can stop and start
// again at the same address. Its database is empty.
func StartPostgres(t *testing.T) (*postgres.PostgresContainer, string) {
	t.Helper()
	port, err := freePort(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	container, url, err := start(t.Context(), testcontainers.WithHostConfigModifier(func(host *hostconfig.HostConfig) {
		host.PortBindings = network.PortMap{
			network.MustParsePort("5432/tcp"): []network.PortBinding{{HostIP: netip.MustParseAddr("127.0.0.1"), HostPort: port}},
		}
	}))
	testcontainers.CleanupContainer(t, container)
	if err != nil {
		t.Fatal(err)
	}
	return container, url
}

func freePort(ctx context.Context) (string, error) {
	listener, err := (&net.ListenConfig{}).Listen(ctx, "tcp", "127.0.0.1:0")
	if err != nil {
		return "", fmt.Errorf("look for a free port: %w", err)
	}
	defer listener.Close() //nolint:errcheck // it was only to learn the number
	_, port, err := net.SplitHostPort(listener.Addr().String())
	if err != nil {
		return "", fmt.Errorf("read the port: %w", err)
	}
	return port, nil
}

const template = "template"

// prepareTemplate migrates one database that every test's database is a copy of.
func (s *shared) prepareTemplate(ctx context.Context) error {
	if err := execute(ctx, s.url, "CREATE DATABASE "+s.name(template)); err != nil {
		return err
	}
	pool, err := store.Open(ctx, withDatabase(s.url, s.name(template)))
	if err != nil {
		return fmt.Errorf("open the template: %w", err)
	}
	defer pool.Close()
	if err := store.Migrate(ctx, pool); err != nil {
		return fmt.Errorf("migrate the template: %w", err)
	}
	return nil
}

// NewURL returns the address of a new database with Jobline's layout. It is
// dropped when the test ends.
func NewURL(t testing.TB) string {
	t.Helper()
	s, err := server()
	if err != nil {
		t.Fatal(err)
	}
	name := s.name(strconv.FormatInt(s.made.Add(1), 10))
	if err := execute(t.Context(), s.url, fmt.Sprintf("CREATE DATABASE %s TEMPLATE %s", name, s.name(template))); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		// The test's own context is over by now.
		ctx, cancel := context.WithTimeout(context.WithoutCancel(t.Context()), time.Minute)
		defer cancel()
		if err := drop(ctx, s.url, name); err != nil {
			// That says nothing about what was tested, and the next program drops it.
			t.Logf("a database stays behind for now: %v", err)
		}
	})
	return withDatabase(s.url, name)
}

// New returns an open pool on a new database with Jobline's layout.
func New(t *testing.T) *pgxpool.Pool {
	t.Helper()
	return Open(t, NewURL(t))
}

// Open opens a database that NewURL made, until the test ends.
func Open(t *testing.T, url string) *pgxpool.Pool {
	t.Helper()
	pool, err := store.Open(t.Context(), url)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return pool
}

func execute(ctx context.Context, url, statement string) error {
	conn, err := pgx.Connect(ctx, url)
	if err != nil {
		return fmt.Errorf("connect: %w", err)
	}
	defer conn.Close(ctx) //nolint:errcheck // the statement's own error is what matters
	if _, err := conn.Exec(ctx, statement); err != nil {
		return fmt.Errorf("%s: %w", statement, err)
	}
	return nil
}

func withDatabase(url, name string) string {
	return strings.Replace(url, "/postgres?", "/"+name+"?", 1)
}
