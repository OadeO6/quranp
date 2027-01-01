package telemetry

import (
	"context"
	"fmt"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/collectors"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"jobline/server/internal/store"
)

// Metrics are the numbers Jobline shows about itself.
type Metrics struct {
	registry *prometheus.Registry
	requests *prometheus.HistogramVec
	claims   *prometheus.HistogramVec

	jobs         *prometheus.GaugeVec
	workers      prometheus.Gauge
	events       prometheus.Gauge
	oldestEvent  prometheus.Gauge
	sweeps       prometheus.Counter
	sweepsFailed prometheus.Counter
}

// NewMetrics returns the metrics of one server. The gauges read what they show
// at the moment they are asked for it.
func NewMetrics(pool *pgxpool.Pool, active func() bool) *Metrics {
	m := &Metrics{
		registry: prometheus.NewRegistry(),
		requests: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:    "jobline_http_request_seconds",
			Help:    "Time to answer a call, by route and status.",
			Buckets: []float64{.001, .0025, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30},
		}, []string{"route", "status"}),
		claims: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:    "jobline_claim_seconds",
			Help:    "Time to look for work in a pool and hand it out. Growing times mean the queue's tables need attention.",
			Buckets: []float64{.001, .0025, .005, .01, .025, .05, .1, .25, .5, 1, 5},
		}, []string{"pool"}),
		jobs: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "jobline_jobs", Help: "Active jobs, by kind, pool and state.",
		}, []string{"kind", "pool", "state"}),
		workers:      prometheus.NewGauge(prometheus.GaugeOpts{Name: "jobline_workers_live", Help: "Workers that give signs of life."}),
		events:       prometheus.NewGauge(prometheus.GaugeOpts{Name: "jobline_outbox_events", Help: "Events the project hasn't received yet."}),
		oldestEvent:  prometheus.NewGauge(prometheus.GaugeOpts{Name: "jobline_outbox_oldest_seconds", Help: "Age of the oldest event not received yet."}),
		sweeps:       prometheus.NewCounter(prometheus.CounterOpts{Name: "jobline_sweeps_total", Help: "How often the timers looked at the jobs."}),
		sweepsFailed: prometheus.NewCounter(prometheus.CounterOpts{Name: "jobline_sweeps_failed_total", Help: "How often the timers met a problem."}),
	}
	gauge := func(name, help string, read func() float64) prometheus.Collector {
		return prometheus.NewGaugeFunc(prometheus.GaugeOpts{Name: name, Help: help}, read)
	}
	m.registry.MustRegister(
		collectors.NewGoCollector(),
		collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}),
		m.requests, m.claims, m.jobs, m.workers, m.events, m.oldestEvent, m.sweeps, m.sweepsFailed,
		gauge("jobline_active", "1 while this copy holds the lock.", func() float64 {
			if active() {
				return 1
			}
			return 0
		}),
		gauge("jobline_db_connections_in_use", "Database connections in use.", func() float64 {
			return float64(pool.Stat().AcquiredConns())
		}),
		gauge("jobline_db_connections_max", "The most database connections there can be.", func() float64 {
			return float64(pool.Stat().MaxConns())
		}),
		prometheus.NewCounterFunc(prometheus.CounterOpts{
			Name: "jobline_db_connection_waits_total", Help: "How often a call waited for a free connection.",
		}, func() float64 { return float64(pool.Stat().EmptyAcquireCount()) }),
	)
	return m
}

// Request notes one answered call.
func (m *Metrics) Request(route string, status int, took time.Duration) {
	m.requests.WithLabelValues(route, strconv.Itoa(status)).Observe(took.Seconds())
}

// Claim notes one look for work in a pool.
func (m *Metrics) Claim(pool string, took time.Duration) {
	m.claims.WithLabelValues(pool).Observe(took.Seconds())
}

// Sweep notes one look of one of the timers.
func (m *Metrics) Sweep(err error) {
	m.sweeps.Inc()
	if err != nil {
		m.sweepsFailed.Inc()
	}
}

// Look counts the jobs, workers and events. The active server calls it now and
// then, so that a scrape never becomes a query.
func (m *Metrics) Look(ctx context.Context, db store.DBTX, now time.Time) error {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	queries := store.New(db)
	jobs, err := queries.CountJobs(ctx)
	if err != nil {
		return fmt.Errorf("count the jobs: %w", err)
	}
	workers, err := queries.CountWorkers(ctx)
	if err != nil {
		return fmt.Errorf("count the workers: %w", err)
	}
	outbox, err := queries.OutboxState(ctx, now)
	if err != nil {
		return fmt.Errorf("look at the outbox: %w", err)
	}
	m.jobs.Reset()
	for _, row := range jobs {
		m.jobs.WithLabelValues(row.Kind, row.Pool, string(row.State)).Set(float64(row.Jobs))
	}
	m.workers.Set(float64(workers))
	m.events.Set(float64(outbox.Waiting))
	m.oldestEvent.Set(now.Sub(outbox.Oldest).Seconds())
	return nil
}

// Forget empties what Look counted: a spare knows nothing about it.
func (m *Metrics) Forget() {
	m.jobs.Reset()
	m.workers.Set(0)
	m.events.Set(0)
	m.oldestEvent.Set(0)
}

// Handler shows the metrics in the Prometheus format.
func (m *Metrics) Handler() http.Handler {
	return promhttp.HandlerFor(m.registry, promhttp.HandlerOpts{})
}
