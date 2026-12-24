// The Jobline server and its administration.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"syscall"

	"jobline/server/internal/access"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
	"jobline/server/internal/version"
)

const usage = `Jobline, a job system.

  jobline serve                              run the server
  jobline migrate                            bring the database's layout up to date
  jobline check-config FILE                  check a configuration
  jobline keys add ROLE NAME                 make a key and print it; ROLE is client or worker
  jobline keys add -from-env VAR ROLE NAME   use the key in an environment variable instead
  jobline keys withdraw ROLE NAME            make a key useless
  jobline version

Settings, all from the environment:

  JOBLINE_DATABASE_URL   the Postgres database
  JOBLINE_CONFIG         the configuration file
  JOBLINE_LISTEN         where to listen, such as 127.0.0.1:8080
  JOBLINE_EVENTS_URL     where the project receives events
  JOBLINE_EVENTS_SECRET  what events are signed with: whsec_ and at least 24 random bytes in base64
  JOBLINE_LOG_LEVEL      debug, info (the default), warn or error
  OTEL_EXPORTER_OTLP_ENDPOINT, OTEL_...   where traces go; nowhere without it
`

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	err := run(ctx, os.Args[1:], os.Stdout)
	stop()
	if err != nil {
		fmt.Fprintln(os.Stderr, "jobline:", err)
		os.Exit(1)
	}
}

var errUsage = errors.New("unknown command; run `jobline help`")

func run(ctx context.Context, args []string, out io.Writer) error {
	command := ""
	if len(args) > 0 {
		command, args = args[0], args[1:]
	}
	switch command {
	case "serve":
		return serve(ctx)
	case "migrate":
		return migrate(ctx)
	case "check-config":
		if len(args) != 1 {
			return errUsage
		}
		_, err := config.Load(args[0])
		return err
	case "keys":
		return keys(ctx, args, out)
	case "version":
		_, err := fmt.Fprintln(out, version.Version, version.Build())
		return err //nolint:wrapcheck // nothing to add
	case "help", "-h", "--help":
		_, err := io.WriteString(out, usage)
		return err //nolint:wrapcheck // nothing to add
	default:
		return errUsage
	}
}

func migrate(ctx context.Context) error {
	url, err := required("JOBLINE_DATABASE_URL")
	if err != nil {
		return err
	}
	pool, err := store.Open(ctx, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	return store.Migrate(ctx, pool)
}

func keys(ctx context.Context, args []string, out io.Writer) error {
	if len(args) == 0 {
		return errUsage
	}
	flags := flag.NewFlagSet("keys "+args[0], flag.ContinueOnError)
	fromEnv := flags.String("from-env", "", "the environment variable that holds the key")
	if err := flags.Parse(args[1:]); err != nil {
		return fmt.Errorf("read the options: %w", err)
	}
	role := access.Role(flags.Arg(0))
	if flags.NArg() != 2 || flags.Arg(1) == "" || role != access.Client && role != access.Worker {
		return errUsage
	}
	caller := access.Caller{Role: role, Name: flags.Arg(1)}

	url, err := required("JOBLINE_DATABASE_URL")
	if err != nil {
		return err
	}
	pool, err := store.Open(ctx, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	all := access.NewKeys(pool, clock.Real{})

	switch args[0] {
	case "add":
		return addKey(ctx, all, caller, *fromEnv, out)
	case "withdraw":
		found, err := all.Withdraw(ctx, caller)
		if err == nil && !found {
			return fmt.Errorf("%s %s has no key", caller.Role, caller.Name)
		}
		return err
	default:
		return errUsage
	}
}

func addKey(ctx context.Context, all *access.Keys, caller access.Caller, fromEnv string, out io.Writer) error {
	if fromEnv != "" {
		key, err := required(fromEnv)
		if err != nil {
			return err
		}
		return all.Add(ctx, caller, key)
	}
	key := access.New()
	if err := all.Add(ctx, caller, key); err != nil {
		return err
	}
	_, err := fmt.Fprintln(out, key)
	return err //nolint:wrapcheck // nothing to add
}

func required(name string) (string, error) {
	value := os.Getenv(name)
	if value == "" {
		return "", fmt.Errorf("%s is not set", name)
	}
	return value, nil
}
