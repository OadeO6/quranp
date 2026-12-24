package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"jobline/server/internal/access"
	"jobline/server/internal/api/schema"
	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/dispatch"
	"jobline/server/internal/events"
	"jobline/server/internal/health"
	"jobline/server/internal/httpapi"
	"jobline/server/internal/jobs"
	"jobline/server/internal/leader"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
	"jobline/server/internal/version"
)

// finishWithin is how long calls in progress may take once the server is told
// to stop.
const finishWithin = 10 * time.Second

// serve builds the server from its settings and runs it until ctx ends.
func serve(ctx context.Context) (err error) {
	log, err := newLogger()
	if err != nil {
		return err
	}
	url, err := required("JOBLINE_DATABASE_URL")
	if err != nil {
		return err
	}
	listen, err := required("JOBLINE_LISTEN")
	if err != nil {
		return err
	}
	configFile, err := required("JOBLINE_CONFIG")
	if err != nil {
		return err
	}
	eventsURL, err := required("JOBLINE_EVENTS_URL")
	if err != nil {
		return err
	}
	secretText, err := required("JOBLINE_EVENTS_SECRET")
	if err != nil {
		return err
	}
	secret, err := events.ParseSecret(secretText)
	if err != nil {
		return fmt.Errorf("JOBLINE_EVENTS_SECRET: %w", err)
	}
	settings, err := config.Load(configFile)
	if err != nil {
		return err
	}
	schemas, err := schema.Load()
	if err != nil {
		return err
	}
	stopTracing, err := telemetry.StartTracing(ctx, "jobline", version.Version)
	if err != nil {
		return err
	}
	defer func() {
		last, cancel := context.WithTimeout(context.WithoutCancel(ctx), 2*time.Second)
		defer cancel()
		if err := stopTracing(last); err != nil {
			log.WarnContext(last, "the last traces weren't sent", "error", err)
		}
	}()
	pool, err := store.Open(ctx, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	lock, err := leader.New(url, log)
	if err != nil {
		return err
	}

	metrics := telemetry.NewMetrics(pool, lock.Active)
	deliverer := events.NewDeliverer(pool, settings.Events, eventsURL, secret, clock.Real{}, log)
	// The service signals the dispatcher, and the dispatcher hands out through the
	// service.
	var service *jobs.Service
	dispatcher := dispatch.New(func(ctx context.Context, pool string, asking []jobs.Slots) (jobs.Handout, error) {
		return service.HandOut(ctx, pool, asking)
	}, metrics.Claim, log)
	service = jobs.NewService(pool, settings, clock.Real{}, signals{dispatcher, deliverer})
	server := &http.Server{
		Handler: httpapi.New(httpapi.Parts{
			Jobs: service, Asker: dispatcher, AskWait: settings.Workers.AskWait.Std(), Keys: access.NewKeys(pool, clock.Real{}), Schemas: schemas,
			Readiness: health.NewReadiness(map[string]health.Check{
				"database": pool.Ping,
				"active":   func(context.Context) error { return lock.Standing() },
			}),
			Metrics: metrics, Log: log, Active: lock.Active,
		}),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      settings.Workers.AskWait.Std() + 30*time.Second,
		IdleTimeout:       2 * time.Minute,
		ErrorLog:          slog.NewLogLogger(log.Handler(), slog.LevelWarn),
	}

	// Told to stop, the server ends the open asks first, or they would hold it up.
	defer context.AfterFunc(ctx, dispatcher.Close)()

	// The lock outlives the last call, so its context ends later than ctx.
	leading, resign := context.WithCancel(context.WithoutCancel(ctx))
	resigned := make(chan struct{})
	term := &term{pool, service, dispatcher, deliverer, metrics, log}
	go func() {
		defer close(resigned)
		lock.Run(leading, term.lead)
	}()
	defer func() {
		resign()
		<-resigned
	}()
	return listenUntil(ctx, server, listen, log)
}

// signals hands on what the service says to whom it concerns.
type signals struct {
	*dispatch.Dispatcher
	*events.Deliverer
}

const (
	// sweepEvery is how exactly time limits are kept.
	sweepEvery = time.Second
	lookEvery  = 5 * time.Second
	tidyEvery  = time.Hour
	// keepFor is how long ended sessions and old turns are remembered.
	keepFor = 7 * 24 * time.Hour
)

// term is what the active copy does while it holds the lock.
type term struct {
	pool       *pgxpool.Pool
	service    *jobs.Service
	dispatcher *dispatch.Dispatcher
	deliverer  *events.Deliverer
	metrics    *telemetry.Metrics
	log        *slog.Logger
}

func (t *term) lead(ctx context.Context, ready func()) error {
	since := clock.Real{}.Now()
	if err := store.CheckMigrated(ctx, t.pool); err != nil {
		return err
	}
	if err := t.tidy(ctx); err != nil {
		return err
	}
	if err := t.service.CheckConfig(ctx); err != nil {
		return err
	}
	ready()
	defer t.metrics.Forget()

	var loops sync.WaitGroup
	loops.Go(func() { t.dispatcher.Run(ctx) })
	loops.Go(func() { t.deliverer.Run(ctx) })
	loops.Go(func() {
		t.every(ctx, sweepEvery, "timers", func(ctx context.Context) error {
			err := t.service.Sweep(ctx, since)
			t.metrics.Sweep(err)
			return err
		})
	})
	loops.Go(func() {
		t.every(ctx, lookEvery, "metrics", func(ctx context.Context) error {
			return t.metrics.Look(ctx, t.pool, clock.Real{}.Now())
		})
	})
	loops.Go(func() { t.every(ctx, tidyEvery, "tidy", t.tidy) })
	loops.Wait()
	return nil
}

// every does something again and again until ctx ends. A failure is logged and
// the next round tries again.
func (t *term) every(ctx context.Context, pause time.Duration, loop string, do func(context.Context) error) {
	ticker := time.NewTicker(pause)
	defer ticker.Stop()
	for {
		if err := do(ctx); err != nil && ctx.Err() == nil {
			t.log.ErrorContext(ctx, "a loop met a problem, going on", "loop", loop, "error", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// tidy makes room for the months to come and forgets what is no longer needed.
func (t *term) tidy(ctx context.Context) error {
	now := clock.Real{}.Now()
	if err := store.EnsurePartitions(ctx, t.pool, now); err != nil {
		return err
	}
	queries := store.New(t.pool)
	if err := queries.ForgetOldSessions(ctx, now.Add(-keepFor)); err != nil {
		return fmt.Errorf("forget old sessions: %w", err)
	}
	if err := queries.ForgetOldTurns(ctx, now.Add(-keepFor)); err != nil {
		return fmt.Errorf("forget old turns: %w", err)
	}
	return nil
}

func listenUntil(ctx context.Context, server *http.Server, address string, log *slog.Logger) error {
	listener, err := (&net.ListenConfig{}).Listen(ctx, "tcp", address)
	if err != nil {
		return fmt.Errorf("listen: %w", err)
	}
	log.InfoContext(ctx, "listening", "address", listener.Addr().String(), "version", version.Version, "build", version.Build())
	failed := make(chan error, 1)
	go func() { failed <- server.Serve(listener) }()
	select {
	case err := <-failed:
		return fmt.Errorf("serve: %w", err)
	case <-ctx.Done():
	}
	log.InfoContext(ctx, "stopping: finishing the calls in progress")
	last, cancel := context.WithTimeout(context.WithoutCancel(ctx), finishWithin)
	defer cancel()
	if err := server.Shutdown(last); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("stop serving: %w", err)
	}
	return nil
}

func newLogger() (*slog.Logger, error) {
	level := slog.LevelInfo
	if name := os.Getenv("JOBLINE_LOG_LEVEL"); name != "" {
		if err := level.UnmarshalText([]byte(name)); err != nil {
			return nil, fmt.Errorf("JOBLINE_LOG_LEVEL: %w", err)
		}
	}
	return telemetry.NewLogger(os.Stdout, level), nil
}
