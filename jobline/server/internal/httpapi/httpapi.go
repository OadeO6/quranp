// Package httpapi is Jobline's front door: it checks who is calling and what
// they send, hands the call on, and writes the answer. No rule about jobs lives
// here.
package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"

	"jobline/server/internal/access"
	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/schema"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/health"
	"jobline/server/internal/jobs"
	"jobline/server/internal/store"
	"jobline/server/internal/telemetry"
	"jobline/server/internal/version"
)

// maxBody is the largest message taken: a full input or result, with room for
// what is around it.
const maxBody = 1 << 20

// Parts are what the front door hands calls on to.
type Parts struct {
	Jobs      *jobs.Service
	Asker     Asker
	AskWait   time.Duration
	Keys      *access.Keys
	Schemas   *schema.Set
	Readiness *health.Readiness
	Metrics   *telemetry.Metrics
	Log       *slog.Logger
	// Active says whether this copy is the active one; a spare refuses work.
	Active func() bool
}

type door struct{ Parts }

// New returns the handler of everything Jobline serves.
func New(parts Parts) http.Handler {
	d := &door{parts}
	mux := http.NewServeMux()
	mux.Handle("GET /healthz", health.Alive(version.Version, version.Build()))
	mux.Handle("GET /readyz", health.Ready(d.Readiness, d.mayKnow))
	mux.Handle("GET /metrics", d.Metrics.Handler())
	client.HandlerWithOptions(
		client.NewStrictHandlerWithOptions(clientSide{d.Jobs}, nil, client.StrictHTTPServerOptions{
			RequestErrorHandlerFunc: d.unreadable, ResponseErrorHandlerFunc: d.failed,
		}),
		client.StdHTTPServerOptions{
			BaseRouter: mux, ErrorHandlerFunc: d.badAddress,
			// The last one is the outermost.
			Middlewares: []client.MiddlewareFunc{d.checkCall, d.only(access.Client), d.limit, d.whileActive, d.observe, d.trace},
		},
	)
	worker.HandlerWithOptions(
		worker.NewStrictHandlerWithOptions(workerSide{d.Jobs, d.Asker, d.AskWait}, nil, worker.StrictHTTPServerOptions{
			RequestErrorHandlerFunc: d.unreadable, ResponseErrorHandlerFunc: d.failed,
		}),
		worker.StdHTTPServerOptions{
			BaseRouter: mux, ErrorHandlerFunc: d.badAddress,
			Middlewares: []worker.MiddlewareFunc{d.checkCall, d.only(access.Worker), d.limit, d.whileActive, d.observe, d.trace},
		},
	)
	mux.HandleFunc("/", func(w http.ResponseWriter, _ *http.Request) {
		writeProblem(w, http.StatusNotFound, common.Invalid, "there is no such call")
	})
	return mux
}

// quiet are the calls that come all the time and say nothing by themselves:
// they start no trace of their own and are logged only at debug level.
var quiet = []string{askCall, "POST /v1/worker/report"}

const askCall = "POST /v1/worker/ask"

func (d *door) trace(next http.Handler) http.Handler {
	return otelhttp.NewHandler(
		next, "",
		otelhttp.WithSpanNameFormatter(func(_ string, r *http.Request) string { return r.Pattern }),
		otelhttp.WithFilter(func(r *http.Request) bool {
			return !slices.Contains(quiet, r.Pattern) || r.Header.Get("traceparent") != ""
		}),
	)
}

func (d *door) observe(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		answer := &statusKeeper{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(answer, r)
		took := time.Since(start)
		d.Metrics.Request(r.Pattern, answer.status, took)
		level := slog.LevelInfo
		switch {
		case slices.Contains(quiet, r.Pattern) && answer.status < http.StatusBadRequest, !d.Active():
			level = slog.LevelDebug // also what a spare refuses, which is all it gets
		case answer.status >= http.StatusInternalServerError:
			level = slog.LevelWarn
		}
		d.Log.Log(r.Context(), level, "call", "route", r.Pattern, "status", answer.status, "ms", took.Milliseconds())
	})
}

type statusKeeper struct {
	http.ResponseWriter
	status int
}

func (k *statusKeeper) WriteHeader(status int) {
	k.status = status
	k.ResponseWriter.WriteHeader(status)
}

func (d *door) whileActive(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !d.Active() {
			writeProblem(w, http.StatusServiceUnavailable, common.NotActive, "another copy is active, or none is yet")
			return
		}
		next.ServeHTTP(w, r)
	})
}

// limit makes sure that no call hangs, whatever happens to the database.
func (d *door) limit(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		longest := 2 * store.StepTimeout // the key, and then the work
		if r.Pattern == askCall {
			longest += d.AskWait
		}
		ctx, cancel := context.WithTimeout(r.Context(), longest)
		defer cancel()
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

type callerKey struct{}

// only lets callers with one role through, and notes who it is.
func (d *door) only(role access.Role) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			caller, err := d.Keys.Caller(r.Context(), bearer(r))
			switch {
			case errors.Is(err, access.ErrUnknownKey):
				w.Header().Set("WWW-Authenticate", "Bearer")
				writeProblem(w, http.StatusUnauthorized, common.Unauthorized, "this key is unknown")
			case err != nil:
				d.failed(w, r, err)
			case caller.Role != role:
				writeProblem(w, http.StatusForbidden, common.Unauthorized, "this key is for the "+string(caller.Role)+"s' side")
			default:
				next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), callerKey{}, caller)))
			}
		})
	}
}

func bearer(r *http.Request) string {
	key, _ := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	return key
}

// mayKnow says whether a caller may see what each health check found. It must
// also work while the database is down.
func (d *door) mayKnow(r *http.Request) bool {
	key := bearer(r)
	if key == "" {
		return false
	}
	ctx, cancel := context.WithTimeout(r.Context(), 200*time.Millisecond)
	defer cancel()
	caller, err := d.Keys.Caller(ctx, key)
	if err != nil && !errors.Is(err, access.ErrUnknownKey) {
		var known bool
		caller, known = d.Keys.Remembered(key)
		return known && caller.Role == access.Client
	}
	return err == nil && caller.Role == access.Client
}

// checkCall holds a call against the contract before anything reads it.
func (d *door) checkCall(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !readableAddress(r) {
			d.badRequest(w, r, errors.New("the address isn't UTF-8, or holds a NUL character"))
			return
		}
		if r.Method != http.MethodPost {
			next.ServeHTTP(w, r)
			return
		}
		body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxBody))
		if _, tooLarge := errors.AsType[*http.MaxBytesError](err); tooLarge {
			writeProblem(w, http.StatusRequestEntityTooLarge, common.Invalid, "the message is over 1 MiB")
			return
		}
		if err != nil {
			d.badRequest(w, r, err)
			return
		}
		if err := d.Schemas.CheckRequest(r.Pattern, body); err != nil {
			d.badRequest(w, r, err)
			return
		}
		r.Body = io.NopCloser(bytes.NewReader(body))
		next.ServeHTTP(w, r)
	})
}

// readableAddress says whether what the path and the query name could be the name
// of anything: Postgres keeps neither broken UTF-8 nor NUL characters.
func readableAddress(r *http.Request) bool {
	readable := func(text string) bool { return utf8.ValidString(text) && !strings.ContainsRune(text, 0) }
	for _, values := range r.URL.Query() {
		if !readable(strings.Join(values, "")) {
			return false
		}
	}
	return readable(r.URL.Path)
}

func (d *door) badRequest(w http.ResponseWriter, _ *http.Request, err error) {
	writeProblem(w, http.StatusBadRequest, common.Invalid, err.Error())
}

// badAddress answers a call whose path or query can't be read.
func (d *door) badAddress(w http.ResponseWriter, r *http.Request, err error) {
	d.Log.InfoContext(r.Context(), "an address couldn't be read", "route", r.Pattern, "error", err)
	writeProblem(w, http.StatusBadRequest, common.Invalid, "a value in the address isn't as it should be")
}

// unreadable answers a message that fits the contract but not Go's types.
func (d *door) unreadable(w http.ResponseWriter, r *http.Request, err error) {
	d.Log.InfoContext(r.Context(), "a message couldn't be read", "route", r.Pattern, "error", err)
	writeProblem(w, http.StatusBadRequest, common.Invalid, "a value in the message is out of range")
}

// failed answers a call that went wrong inside. What isn't the caller's doing
// is logged, and the caller only learns that it can try again.
func (d *door) failed(w http.ResponseWriter, r *http.Request, err error) {
	invalid, ok := errors.AsType[*jobs.InvalidError](err)
	switch {
	case ok:
		writeProblem(w, http.StatusBadRequest, common.Invalid, invalid.Message)
	case errors.Is(err, jobs.ErrNotFound):
		writeProblem(w, http.StatusNotFound, common.JobNotFound, jobs.ErrNotFound.Error())
	case errors.Is(err, jobs.ErrAttemptOver):
		writeProblem(w, http.StatusConflict, common.AttemptOver, jobs.ErrAttemptOver.Error())
	case errors.Is(err, jobs.ErrSessionOver):
		writeProblem(w, http.StatusConflict, common.SessionOver, jobs.ErrSessionOver.Error())
	case errors.Is(r.Context().Err(), context.Canceled):
		// The caller has gone; nobody reads this answer.
		writeProblem(w, http.StatusServiceUnavailable, common.Unavailable, "")
	case store.Unavailable(err):
		d.Log.WarnContext(r.Context(), "the database couldn't be asked", "route", r.Pattern, "error", err)
		writeProblem(w, http.StatusServiceUnavailable, common.Unavailable, "the database can't be asked now; try again")
	default:
		d.Log.ErrorContext(r.Context(), "a call failed", "route", r.Pattern, "error", err)
		writeProblem(w, http.StatusInternalServerError, common.Internal, "")
	}
}

func writeProblem(w http.ResponseWriter, status int, code common.ProblemCode, detail string) {
	problem := common.Problem{Type: "about:blank", Title: http.StatusText(status), Status: status, Code: string(code)}
	if detail != "" {
		problem.Detail = &detail
	}
	w.Header().Set("Content-Type", "application/problem+json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(problem) // the caller may have gone, which is no fault of ours
}
