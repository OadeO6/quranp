// Package events delivers what Jobline has to tell its project: the outbox's
// events, one after another for each job, repeated until they arrive.
package events

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"maps"
	"math/rand/v2"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"time"

	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"

	"jobline/server/internal/clock"
	"jobline/server/internal/config"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
)

const (
	// atOnce is how many events are on their way at the same time.
	atOnce = 16
	// lookEvery is how often the outbox is looked at without being woken.
	lookEvery = time.Second

	secretPrefix = "whsec_"
	minSecret    = 24
)

// Secret is what events are signed with.
type Secret []byte

// ParseSecret reads a secret in the form Standard Webhooks gives it.
func ParseSecret(text string) (Secret, error) {
	encoded, ok := strings.CutPrefix(text, secretPrefix)
	if !ok {
		return nil, errors.New("a signing secret starts with " + secretPrefix)
	}
	secret, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil, errors.New("the signing secret isn't base64")
	}
	if len(secret) < minSecret {
		return nil, fmt.Errorf("the signing secret has %d bytes, fewer than %d", len(secret), minSecret)
	}
	return secret, nil
}

// Sign returns the signature of a message, as Standard Webhooks describes it.
func (s Secret) Sign(id string, at time.Time, body []byte) string {
	mac := hmac.New(sha256.New, s)
	// Writing to a hash never fails.
	_, _ = fmt.Fprintf(mac, "%s.%d.", id, at.Unix())
	_, _ = mac.Write(body)
	return "v1," + base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

// Deliverer sends events to the project.
type Deliverer struct {
	db     store.DBTX
	config config.Events
	url    string
	secret Secret
	clock  clock.Clock
	log    *slog.Logger
	client *http.Client
	wake   chan struct{}
}

// NewDeliverer returns a Deliverer that sends to url.
func NewDeliverer(db store.DBTX, config config.Events, url string, secret Secret, clock clock.Clock, log *slog.Logger) *Deliverer {
	transport := http.DefaultTransport.(*http.Transport).Clone() //nolint:errcheck,forcetypeassert // it is one
	transport.MaxIdleConnsPerHost = atOnce
	return &Deliverer{
		db: db, config: config, url: url, secret: secret, clock: clock, log: log, wake: make(chan struct{}, 1),
		client: &http.Client{
			Transport: otelhttp.NewTransport(transport),
			Timeout:   config.Timeout.Std(),
			// A redirect would send the event somewhere nobody chose.
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}
}

// EventsWaiting wakes the deliverer. It never waits.
func (d *Deliverer) EventsWaiting() {
	select {
	case d.wake <- struct{}{}:
	default: // it will look anyway
	}
}

// Run delivers events until ctx ends. Each of the places for an event on its way
// is filled again as soon as it is free, so one that hangs holds up only the
// events of its own job.
func (d *Deliverer) Run(ctx context.Context) {
	ticker := time.NewTicker(lookEvery)
	defer ticker.Stop()
	onTheirWay := make(map[int64]bool) // by job
	done := make(chan int64)
	for {
		if err := d.send(ctx, onTheirWay, done); err != nil && ctx.Err() == nil {
			d.log.WarnContext(ctx, "couldn't look at the outbox, trying again", "error", err)
		}
		select {
		case <-ctx.Done():
			for range onTheirWay {
				<-done
			}
			return
		case job := <-done:
			delete(onTheirWay, job)
		case <-d.wake:
		case <-ticker.C:
		}
	}
}

// send starts as many events that are due as there are free places.
func (d *Deliverer) send(ctx context.Context, onTheirWay map[int64]bool, done chan<- int64) error {
	free := atOnce - len(onTheirWay)
	if free == 0 {
		return nil
	}
	// Never nil, which Postgres would take for "unknown" and find nothing.
	busy := slices.AppendSeq([]int64{}, maps.Keys(onTheirWay))
	looking, cancel := store.Limited(ctx)
	defer cancel()
	due, err := store.New(d.db).DueEvents(looking, store.DueEventsParams{Now: d.clock.Now(), Busy: busy, AtMost: free})
	if err != nil {
		return fmt.Errorf("look for due events: %w", err)
	}
	for _, event := range due {
		onTheirWay[event.JobID] = true
		go func() {
			if err := d.deliver(ctx, event); err != nil && ctx.Err() == nil {
				d.log.WarnContext(ctx, "couldn't note what became of an event; it is sent again", "event", event.EventID, "error", err)
			}
			done <- event.JobID
		}()
	}
	return nil
}

// deliver sends one event, and notes whether it arrived or when to try again.
func (d *Deliverer) deliver(ctx context.Context, event store.Outbox) error {
	if event.Traceparent != nil {
		ctx = telemetry.Continue(ctx, *event.Traceparent)
	}
	queries := store.New(d.db)
	problem := d.post(ctx, event)
	noting, cancel := store.Limited(ctx)
	defer cancel()
	if problem == nil {
		if err := queries.EventArrived(noting, event.ID); err != nil {
			return fmt.Errorf("take an event off the outbox: %w", err)
		}
		return nil
	}
	if ctx.Err() != nil {
		return nil // the server is stopping: this says nothing about the receiver
	}
	wait := d.waitAfter(event.Tries + 1)
	d.log.WarnContext(ctx, "an event didn't arrive", "event", event.EventID, "tries", event.Tries+1, "next_in", wait.String(), "error", problem)
	err := queries.EventFailed(noting, store.EventFailedParams{ID: event.ID, JobID: event.JobID, NextTryAt: d.clock.Now().Add(wait)})
	if err != nil {
		return fmt.Errorf("put an event off: %w", err)
	}
	return nil
}

func (d *Deliverer) post(ctx context.Context, event store.Outbox) error {
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, d.url, bytes.NewReader(event.Body))
	if err != nil {
		return fmt.Errorf("make the call: %w", err)
	}
	at := d.clock.Now()
	request.Header.Set("Content-Type", "application/cloudevents+json")
	request.Header.Set("Webhook-Id", event.EventID)
	request.Header.Set("Webhook-Timestamp", strconv.FormatInt(at.Unix(), 10))
	request.Header.Set("Webhook-Signature", d.secret.Sign(event.EventID, at, event.Body))
	answer, err := d.client.Do(request)
	if err != nil {
		return fmt.Errorf("call the receiver: %w", err)
	}
	defer answer.Body.Close()                                       //nolint:errcheck // nothing is lost with it
	_, _ = io.Copy(io.Discard, io.LimitReader(answer.Body, 64<<10)) // so that the connection can be used again
	if answer.StatusCode < 200 || answer.StatusCode > 299 {
		return fmt.Errorf("the receiver answered %d", answer.StatusCode)
	}
	return nil
}

// waitAfter doubles the wait with every try up to the longest, and shortens it
// by up to a fifth, so that events that failed together don't return together.
func (d *Deliverer) waitAfter(tries int) time.Duration {
	wait, longest := d.config.FirstWait.Std(), d.config.LongestWait.Std()
	for range tries - 1 {
		if wait >= longest {
			break
		}
		wait *= 2
	}
	wait = min(wait, longest)
	return wait - time.Duration(rand.Int64N(int64(wait)/5+1)) //nolint:gosec // spreading load needs no secret
}
