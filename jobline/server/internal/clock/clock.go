// Package clock tells the time. Every rule of Jobline that depends on time asks
// a Clock, so a test can let an hour pass in a moment.
package clock

import (
	"sync"
	"time"
)

// A Clock tells the time now.
type Clock interface {
	Now() time.Time
}

// Real is the machine's clock, in UTC and in microseconds, as Postgres keeps it:
// a time read back from the database equals the one that was written.
type Real struct{}

// Now returns the present time.
func (Real) Now() time.Time { return time.Now().UTC().Truncate(time.Microsecond) }

// Simulated is a clock that only moves when told to.
type Simulated struct {
	mu  sync.Mutex
	now time.Time
}

// NewSimulated returns a clock that stands at start.
func NewSimulated(start time.Time) *Simulated {
	return &Simulated{now: start.UTC().Truncate(time.Microsecond)}
}

// Now returns where the clock stands.
func (c *Simulated) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

// Advance moves the clock forward.
func (c *Simulated) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}
