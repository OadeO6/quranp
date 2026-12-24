// Package storetest gives each test a database of its own on a real Postgres.
package storetest

import (
	"context"
	"crypto/rand"
	"fmt"
	"io"
	"log"
	"net"
	"net/netip"
	"strings"
	"sync"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	hostconfig "github.com/moby/moby/api/types/container"
	"github.com/moby/moby/api/types/network"
	"github.com/testcontainers/testcontainers-go"
	"github.com/testcontainers/testcontainers-go/modules/postgres"

	"jobline/server/internal/store"
)

const (
	image    = "postgres:18.7-trixie"
	template = "jobline_template"
)

// server starts one Postgres for all tests of a package; testcontainers removes
// it when the test program ends, however it ends.
var server = sync.OnceValues(func() (string, error) {
	ctx := context.Background()
	_, url, err := start(ctx)
	if err != nil {
		return "", err
	}
	if err := prepareTemplate(ctx, url); err != nil {
		return "", err
	}
	return url, nil
})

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

// prepareTemplate migrates one database that every test's database is a copy of.
func prepareTemplate(ctx context.Context, url string) error {
	if err := execute(ctx, url, "CREATE DATABASE "+template); err != nil {
		return err
	}
	pool, err := store.Open(ctx, withDatabase(url, template))
	if err != nil {
		return fmt.Errorf("open the template: %w", err)
	}
	defer pool.Close()
	if err := store.Migrate(ctx, pool); err != nil {
		return fmt.Errorf("migrate the template: %w", err)
	}
	return nil
}

// NewURL returns the address of a new database with Jobline's layout.
func NewURL(t testing.TB) string {
	t.Helper()
	url, err := server()
	if err != nil {
		t.Fatal(err)
	}
	name := "test_" + strings.ToLower(rand.Text())
	if err := execute(t.Context(), url, fmt.Sprintf("CREATE DATABASE %s TEMPLATE %s", name, template)); err != nil {
		t.Fatal(err)
	}
	return withDatabase(url, name)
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
