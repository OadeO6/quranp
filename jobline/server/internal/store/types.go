package store

// State is where a job stands.
type State string

// The states of a job. The first three are active; the others are final.
const (
	Waiting   State = "waiting"
	Given     State = "given"
	Running   State = "running"
	Done      State = "done"
	Failed    State = "failed"
	Cancelled State = "cancelled"
)

// AttemptState is where one try of a job stands.
type AttemptState string

// The states of an attempt. Jobline itself ends an attempt only as lost; every
// other end is what the worker's finish made of it.
const (
	AttemptGiven      AttemptState = "given"
	AttemptRunning    AttemptState = "running"
	AttemptDone       AttemptState = "done"
	AttemptFailed     AttemptState = "failed"
	AttemptStuck      AttemptState = "stuck"
	AttemptCancelled  AttemptState = "cancelled"
	AttemptHandedBack AttemptState = "handed_back"
	AttemptLost       AttemptState = "lost"
)

// StopReason is why a worker was asked to stop a job.
type StopReason string

// The reasons to ask.
const (
	StopReleased  StopReason = "released"
	StopStuck     StopReason = "stuck"
	StopTimeLimit StopReason = "time_limit"
)

// SessionState is where the session of a worker stands.
type SessionState string

// The states of a session.
const (
	SessionLive SessionState = "live"
	SessionLost SessionState = "lost"
	SessionGone SessionState = "gone"
)
