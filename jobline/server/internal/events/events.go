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
	// aheadOf is how many that are due are read from the outbox at once. When very many
	// wait, looking for each by itself would take longer than sending it.
	aheadOf = 200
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
//
// What is read from the outbox, and what is taken off it, goes many at a time as soon as
// there are many. An event that arrived and isn't taken off when this ends is sent again.
func (d *Deliverer) Run(ctx context.Context) {
	ticker := time.NewTicker(lookEvery)
	defer ticker.Stop()
	var (
		due        []store.Outbox         // read, and not yet sent
		busy       = make(map[int64]bool) // the jobs whose first event is due, on its way, or not yet noted
		onTheirWay int                    // how many are being sent
		ended      = make(chan sent, atOnce)
		arrived    []store.Outbox // still to be taken off the outbox
		noting     bool           // some are being taken off
		noted      = make(chan takenOff, 1)
		look       = true
	)
	for {
		if look && len(due) == 0 && onTheirWay < atOnce {
			var err error
			if due, err = d.look(ctx, busy); err != nil && ctx.Err() == nil {
				d.log.WarnContext(ctx, "couldn't look at the outbox, trying again", "error", err)
			}
			look = len(due) == aheadOf // or else there is nothing more until something happens
		}
		for len(due) > 0 && onTheirWay < atOnce && ctx.Err() == nil {
			event := due[0]
			due = due[1:]
			onTheirWay++
			go func() { ended <- d.deliver(ctx, event) }()
		}
		if len(arrived) > 0 && !noting {
			these := arrived
			arrived, noting = nil, true
			go func() { noted <- d.takeOff(ctx, these) }()
		}
		select {
		case <-ctx.Done():
			d.finish(ctx, onTheirWay, ended, arrived, noting, noted)
			return
		case one := <-ended:
			onTheirWay--
			if one.arrived {
				arrived = append(arrived, one.event)
			} else {
				delete(busy, one.event.JobID)
				look = true
			}
		case these := <-noted:
			noting = false
			for _, event := range these.events {
				delete(busy, event.JobID)
			}
			look = true // the next event of one of these jobs may be due
		case <-d.wake:
			look = true
		case <-ticker.C:
			look = true
		}
	}
}

// sent is an event that was sent, and whether it arrived.
type sent struct {
	event   store.Outbox
	arrived bool
}

// look reads the events that are due, of each job the first. Their jobs are busy from
// here on.
func (d *Deliverer) look(ctx context.Context, busy map[int64]bool) ([]store.Outbox, error) {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	// Never nil, which Postgres would take for "unknown" and find nothing.
	others := slices.AppendSeq([]int64{}, maps.Keys(busy))
	due, err := store.New(d.db).DueEvents(ctx, store.DueEventsParams{Now: d.clock.Now(), Busy: others, AtMost: aheadOf})
	if err != nil {
		return nil, fmt.Errorf("look for due events: %w", err)
	}
	for _, event := range due {
		busy[event.JobID] = true
	}
	return due, nil
}

// finish waits for what is still going on when the server stops, and takes a moment to
// note what has arrived: or else all of that is sent again.
func (d *Deliverer) finish(ctx context.Context, onTheirWay int, ended <-chan sent, arrived []store.Outbox, noting bool, noted <-chan takenOff) {
	for range onTheirWay {
		if one := <-ended; one.arrived {
			arrived = append(arrived, one.event)
		}
	}
	if noting {
		if these := <-noted; !these.done {
			arrived = append(arrived, these.events...)
		}
	}
	if len(arrived) > 0 {
		last, cancel := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
		d.takeOff(last, arrived)
	}
}

// takenOff are events that arrived, and whether they were taken off the outbox.
type takenOff struct {
	events []store.Outbox
	done   bool
}

func (d *Deliverer) takeOff(ctx context.Context, arrived []store.Outbox) takenOff {
	ids := make([]int64, 0, len(arrived))
	for _, event := range arrived {
		ids = append(ids, event.ID)
	}
	noting, cancel := store.Limited(ctx)
	defer cancel()
	err := store.New(d.db).EventsArrived(noting, ids)
	if err != nil && !errors.Is(ctx.Err(), context.Canceled) {
		d.log.WarnContext(ctx, "couldn't note that events arrived; they are sent again", "events", len(ids), "first", arrived[0].EventID, "error", err)
	}
	return takenOff{arrived, err == nil}
}

// deliver sends one event. If it doesn't arrive, it notes when to try again.
func (d *Deliverer) deliver(ctx context.Context, event store.Outbox) sent {
	if event.Traceparent != nil {
		ctx = telemetry.Continue(ctx, *event.Traceparent)
	}
	problem := d.post(ctx, event)
	if problem == nil {
		return sent{event, true}
	}
	if ctx.Err() != nil {
		return sent{event, false} // the server is stopping: this says nothing about the receiver
	}
	wait := d.waitAfter(event.Tries + 1)
	d.log.WarnContext(ctx, "an event didn't arrive", "event", event.EventID, "tries", event.Tries+1, "next_in", wait.String(), "error", problem)
	noting, cancel := store.Limited(ctx)
	defer cancel()
	err := store.New(d.db).EventFailed(noting, store.EventFailedParams{ID: event.ID, JobID: event.JobID, NextTryAt: d.clock.Now().Add(wait)})
	if err != nil && ctx.Err() == nil {
		d.log.WarnContext(ctx, "couldn't put an event off; it is sent again", "event", event.EventID, "error", err)
	}
	return sent{event, false}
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
