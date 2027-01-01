// Package config reads what a project declares about its jobs: the pools, the
// kinds and their rules.
package config

import (
	"bytes"
	_ "embed"
	"errors"
	"fmt"
	"os"
	"slices"
	"time"

	"github.com/santhosh-tekuri/jsonschema/v6"
	"go.yaml.in/yaml/v3"
)

//go:embed config.schema.json
var schemaFile []byte

// Config is a checked configuration. Every value a project left out has its
// default filled in.
type Config struct {
	Workers Workers         `yaml:"workers"`
	Events  Events          `yaml:"events"`
	Pools   map[string]Pool `yaml:"pools"`
	Kinds   map[string]Kind `yaml:"kinds"`
}

// Workers says how workers and the server keep in touch.
type Workers struct {
	ReportEvery Duration `yaml:"report_every"`
	LostAfter   Duration `yaml:"lost_after"`
	AskWait     Duration `yaml:"ask_wait"`
}

// Events says how the delivery of events is repeated.
type Events struct {
	Timeout     Duration `yaml:"timeout"`
	FirstWait   Duration `yaml:"first_wait"`
	LongestWait Duration `yaml:"longest_wait"`
}

// Dispatch is how the jobs of a pool reach its workers.
type Dispatch string

// The ways of dispatch.
const (
	Direct Dispatch = "direct"
	Placed Dispatch = "placed"
)

// Pool is a group of workers and the queue that feeds them.
type Pool struct {
	Dispatch Dispatch `yaml:"dispatch"`
	Build    string   `yaml:"build"`
	// UnavailableAfter is zero for a pool whose jobs wait however long it takes.
	UnavailableAfter Duration `yaml:"unavailable_after"`
}

// SameKey is what a second enqueue of a key gets.
type SameKey string

// What a second enqueue can get.
const (
	Reuse SameKey = "reuse"
	Join  SameKey = "join"
)

// Kind is one kind of job and its rules.
type Kind struct {
	Pools    []string   `yaml:"pools"`
	Moves    []Move     `yaml:"moves"`
	SameKey  SameKey    `yaml:"same_key"`
	Tries    int        `yaml:"tries"`
	LostFree *int       `yaml:"lost_free"`
	Waits    []Duration `yaml:"waits"`
	Limits   Limits     `yaml:"limits"`
}

// Move allows a waiting job to change pools when a holder asks for the other.
type Move struct {
	From string `yaml:"from"`
	To   string `yaml:"to"`
}

// Limits are the longest times of an attempt. FirstMark and Mark are zero for a
// kind that doesn't report progress.
type Limits struct {
	Start     Duration `yaml:"start"`
	Run       Duration `yaml:"run"`
	Stop      Duration `yaml:"stop"`
	FirstMark Duration `yaml:"first_mark"`
	Mark      Duration `yaml:"mark"`
}

// Duration is a time.Duration written as in 30s or 1m30s.
type Duration time.Duration

// UnmarshalYAML reads a duration from its text.
func (d *Duration) UnmarshalYAML(node *yaml.Node) error {
	parsed, err := time.ParseDuration(node.Value)
	if err != nil {
		return fmt.Errorf("line %d: %w", node.Line, err)
	}
	*d = Duration(parsed)
	return nil
}

// Std returns the standard library's form.
func (d Duration) Std() time.Duration { return time.Duration(d) }

// AllowsPool says whether jobs of this kind may run in a pool.
func (k Kind) AllowsPool(pool string) bool { return slices.Contains(k.Pools, pool) }

// AllowsMove says whether a waiting job may change from one pool to another.
func (k Kind) AllowsMove(from, to string) bool { return slices.Contains(k.Moves, Move{from, to}) }

// leadsBack says whether a job can come back to a pool by moving on and on.
func (k Kind) leadsBack(start string) bool {
	seen := []string{start}
	for next := 0; next < len(seen); next++ {
		for _, move := range k.Moves {
			if move.From != seen[next] || move.To == move.From {
				continue
			}
			if move.To == start {
				return true
			}
			if !slices.Contains(seen, move.To) {
				seen = append(seen, move.To)
			}
		}
	}
	return false
}

// WaitAfter is the wait before the next try, after so many that counted.
func (k Kind) WaitAfter(tries int) time.Duration {
	if len(k.Waits) == 0 || tries < 1 {
		return 0
	}
	return k.Waits[min(tries, len(k.Waits))-1].Std()
}

// Load reads and checks a configuration file.
func Load(path string) (*Config, error) {
	raw, err := os.ReadFile(path) //nolint:gosec // the operator names the file
	if err != nil {
		return nil, fmt.Errorf("read the configuration: %w", err)
	}
	config, err := Parse(raw)
	if err != nil {
		return nil, fmt.Errorf("configuration %s: %w", path, err)
	}
	return config, nil
}

// Parse checks a configuration against the schema and against itself.
func Parse(raw []byte) (*Config, error) {
	var document any
	if err := yaml.Unmarshal(raw, &document); err != nil {
		return nil, fmt.Errorf("not YAML: %w", err)
	}
	if err := matchSchema(document); err != nil {
		return nil, err
	}
	config := &Config{}
	if err := yaml.Unmarshal(raw, config); err != nil {
		return nil, fmt.Errorf("read the values: %w", err)
	}
	config.fillDefaults()
	if err := config.check(); err != nil {
		return nil, err
	}
	return config, nil
}

func matchSchema(document any) error {
	schema, err := jsonschema.UnmarshalJSON(bytes.NewReader(schemaFile))
	if err != nil {
		return fmt.Errorf("read the schema: %w", err)
	}
	const name = "config:///schema.json"
	compiler := jsonschema.NewCompiler()
	if err := compiler.AddResource(name, schema); err != nil {
		return fmt.Errorf("add the schema: %w", err)
	}
	compiled, err := compiler.Compile(name)
	if err != nil {
		return fmt.Errorf("compile the schema: %w", err)
	}
	if err := compiled.Validate(document); err != nil {
		return fmt.Errorf("doesn't match the schema: %w", err)
	}
	return nil
}

// fillDefaults must agree with the defaults the schema announces; a test holds
// the two together.
func (c *Config) fillDefaults() {
	orElse(&c.Workers.ReportEvery, 10*time.Second)
	orElse(&c.Workers.LostAfter, 30*time.Second)
	orElse(&c.Workers.AskWait, 25*time.Second)
	orElse(&c.Events.Timeout, 10*time.Second)
	orElse(&c.Events.FirstWait, time.Second)
	orElse(&c.Events.LongestWait, 5*time.Minute)
	for name, kind := range c.Kinds {
		if kind.SameKey == "" {
			kind.SameKey = Reuse
		}
		if kind.LostFree == nil {
			kind.LostFree = new(1)
		}
		orElse(&kind.Limits.Start, 30*time.Second)
		orElse(&kind.Limits.Stop, 30*time.Second)
		c.Kinds[name] = kind
	}
}

func orElse(d *Duration, fallback time.Duration) {
	if *d == 0 {
		*d = Duration(fallback)
	}
}

// check finds what a schema can't: names that point nowhere, and times that
// contradict each other.
func (c *Config) check() error {
	var problems []error
	// Two reports may get lost before a worker counts as lost.
	if c.Workers.LostAfter < 3*c.Workers.ReportEvery {
		problems = append(problems, errors.New("workers: lost_after must be at least 3 times report_every"))
	}
	if c.Events.LongestWait < c.Events.FirstWait {
		problems = append(problems, errors.New("events: longest_wait is shorter than first_wait"))
	}
	for name, pool := range c.Pools {
		// Otherwise a pool could count as unable while its worker is only late.
		if pool.UnavailableAfter != 0 && pool.UnavailableAfter <= c.Workers.LostAfter {
			problems = append(problems, fmt.Errorf("pool %s: unavailable_after must be longer than lost_after", name))
		}
	}
	for name, kind := range c.Kinds {
		for _, pool := range kind.Pools {
			if _, ok := c.Pools[pool]; !ok {
				problems = append(problems, fmt.Errorf("kind %s: there is no pool %s", name, pool))
			}
		}
		for _, move := range kind.Moves {
			if !kind.AllowsPool(move.From) || !kind.AllowsPool(move.To) || move.From == move.To {
				problems = append(problems, fmt.Errorf("kind %s: the move from %s to %s isn't between two of its pools", name, move.From, move.To))
			}
			// Such a job would go round and round while it waits.
			if kind.leadsBack(move.From) {
				problems = append(problems, fmt.Errorf("kind %s: the moves from %s lead back to it", name, move.From))
			}
		}
	}
	return errors.Join(problems...)
}
