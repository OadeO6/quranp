package httpapi

import (
	"context"
	"time"

	"jobline/server/internal/access"
	"jobline/server/internal/api/worker"
	"jobline/server/internal/jobs"
)

// Asker holds an ask open until there is work or the wait is over.
type Asker interface {
	Ask(ctx context.Context, slots jobs.Slots, wait time.Duration) []worker.GivenJob
	// Leave ends the open ask of a session.
	Leave(worker, session string)
}

// workerSide answers the calls of worker.yaml.
type workerSide struct {
	jobs    *jobs.Service
	asker   Asker
	askWait time.Duration
}

var _ worker.StrictServerInterface = workerSide{}

// callerName is the name the caller's key belongs to; only ever read behind the
// check of the key.
func callerName(ctx context.Context) string {
	caller, _ := ctx.Value(callerKey{}).(access.Caller)
	return caller.Name
}

func (w workerSide) Hello(ctx context.Context, call worker.HelloRequestObject) (worker.HelloResponseObject, error) {
	welcome, err := w.jobs.Hello(ctx, callerName(ctx), *call.Body)
	return worker.Hello200JSONResponse(welcome), err
}

func (w workerSide) Ask(ctx context.Context, call worker.AskRequestObject) (worker.AskResponseObject, error) {
	session, err := w.jobs.Asking(ctx, callerName(ctx), call.Body.Session)
	if err != nil {
		return nil, err
	}
	given := w.asker.Ask(ctx, jobs.Slots{Session: *session, Free: call.Body.Free, Holding: call.Body.Holding}, w.askWait)
	if given == nil {
		given = []worker.GivenJob{}
	}
	return worker.Ask200JSONResponse{Jobs: given}, nil
}

func (w workerSide) Started(ctx context.Context, call worker.StartedRequestObject) (worker.StartedResponseObject, error) {
	verdict, err := w.jobs.Started(ctx, callerName(ctx), *call.Body)
	return worker.Started200JSONResponse(verdict), err
}

func (w workerSide) Report(ctx context.Context, call worker.ReportRequestObject) (worker.ReportResponseObject, error) {
	verdicts, err := w.jobs.Report(ctx, callerName(ctx), *call.Body)
	return worker.Report200JSONResponse(verdicts), err
}

func (w workerSide) Finish(ctx context.Context, call worker.FinishRequestObject) (worker.FinishResponseObject, error) {
	return worker.Finish204Response{}, w.jobs.Finish(ctx, callerName(ctx), *call.Body)
}

func (w workerSide) Bye(ctx context.Context, call worker.ByeRequestObject) (worker.ByeResponseObject, error) {
	name := callerName(ctx)
	if err := w.jobs.Bye(ctx, name, *call.Body); err != nil {
		return nil, err
	}
	w.asker.Leave(name, call.Body.Session)
	return worker.Bye204Response{}, nil
}
