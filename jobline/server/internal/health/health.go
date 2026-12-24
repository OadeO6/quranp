// Package health answers the two questions asked about a program from outside:
// is it alive, and can it do its work?
package health

import (
	"context"
	"encoding/json"
	"net/http"
	"sync"
	"time"
)

const (
	// checkTimeout keeps the whole answer under two seconds, whatever hangs.
	checkTimeout = 1500 * time.Millisecond
	// freshFor keeps frequent questions from becoming a load on what is checked.
	freshFor = time.Second
)

// Check looks at one thing the program depends on.
type Check func(context.Context) error

// Report is what the checks found.
type Report struct {
	Ready  bool              `json:"-"`
	Status string            `json:"status"`
	Checks map[string]Result `json:"checks,omitempty"`
}

// Result is what one check found.
type Result struct {
	OK           bool    `json:"ok"`
	Milliseconds float64 `json:"ms"`
	Error        string  `json:"error,omitempty"`
}

// Readiness runs checks side by side.
type Readiness struct {
	checks map[string]Check

	mu     sync.Mutex
	last   Report
	lastAt time.Time
}

// NewReadiness returns a Readiness that runs these checks.
func NewReadiness(checks map[string]Check) *Readiness { return &Readiness{checks: checks} }

// Report runs every check, or returns the last report if it is under a second
// old. Callers that come at once share one run, so it goes on when the first of
// them leaves.
func (r *Readiness) Report(ctx context.Context) Report {
	r.mu.Lock()
	defer r.mu.Unlock()
	if time.Since(r.lastAt) < freshFor {
		return r.last
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), checkTimeout)
	defer cancel()

	type named struct {
		name string
		Result
	}
	results := make(chan named, len(r.checks))
	for name, check := range r.checks {
		go func() {
			start := time.Now()
			err := run(ctx, check)
			result := Result{OK: err == nil, Milliseconds: float64(time.Since(start).Microseconds()) / 1000}
			if err != nil {
				result.Error = err.Error()
			}
			results <- named{name, result}
		}()
	}
	report := Report{Ready: true, Status: "ok", Checks: make(map[string]Result)}
	for range r.checks {
		result := <-results
		report.Checks[result.name] = result.Result
		if !result.OK {
			report.Ready, report.Status = false, "unavailable"
		}
	}
	r.last, r.lastAt = report, time.Now()
	return report
}

// run returns when the check does or its time is over, even if the check
// ignores its context.
func run(ctx context.Context, check Check) error {
	done := make(chan error, 1)
	go func() { done <- check(ctx) }()
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
		return context.Cause(ctx) //nolint:wrapcheck // "context deadline exceeded" says it
	}
}

// Alive answers without looking at anything else.
func Alive(version, build string) http.HandlerFunc {
	body := map[string]string{"status": "ok", "version": version, "build": build}
	return func(w http.ResponseWriter, _ *http.Request) { write(w, http.StatusOK, body) }
}

// Ready answers whether the program can work: 200, or 503. Only a caller that
// mayKnow learns what each check found.
func Ready(readiness *Readiness, mayKnow func(*http.Request) bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		report := readiness.Report(r.Context())
		status := http.StatusOK
		if !report.Ready {
			status = http.StatusServiceUnavailable
		}
		if !mayKnow(r) {
			report.Checks = nil
		}
		write(w, status, report)
	}
}

func write(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body) // the caller may have gone, which is no fault of ours
}
