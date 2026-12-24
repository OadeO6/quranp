// Package telemetry is the groundwork for following Jobline from outside: trace
// context, logs and metrics.
package telemetry

import (
	"context"

	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"
)

const traceparentKey = "traceparent"

var w3c propagation.TraceContext

// Traceparent writes the present span as a W3C traceparent, or "" without one.
func Traceparent(ctx context.Context) string {
	carrier := propagation.MapCarrier{}
	w3c.Inject(ctx, carrier)
	return carrier[traceparentKey]
}

// Continue returns a context whose next span belongs to the trace of a
// traceparent that was saved earlier. An empty or broken one changes nothing.
func Continue(ctx context.Context, traceparent string) context.Context {
	return w3c.Extract(ctx, propagation.MapCarrier{traceparentKey: traceparent})
}

// SameTrace says whether the present span belongs to the trace of a saved
// traceparent.
func SameTrace(ctx context.Context, traceparent string) bool {
	present := trace.SpanContextFromContext(ctx)
	without := trace.ContextWithSpanContext(ctx, trace.SpanContext{})
	saved := trace.SpanContextFromContext(Continue(without, traceparent))
	return saved.IsValid() && present.TraceID() == saved.TraceID()
}
