package config

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

const whole = `
workers: {report_every: 2s, lost_after: 6s, ask_wait: 5s}
events: {timeout: 3s, first_wait: 100ms, longest_wait: 1m}
pools:
  cpu: {dispatch: placed, build: b1, unavailable_after: 2m}
  gpu: {dispatch: placed}
  mail: {dispatch: direct}
kinds:
  process:
    pools: [cpu, gpu]
    moves: [{from: cpu, to: gpu}]
    same_key: join
    tries: 2
    lost_free: 0
    waits: [10s, 1m30s]
    limits: {start: 1s, run: 10m, stop: 2s, first_mark: 30s, mark: 2m}
  mail:
    pools: [mail]
    tries: 3
    limits: {run: 1m}
`

func parse(t *testing.T, raw string) *Config {
	t.Helper()
	config, err := Parse([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	return config
}

func TestEveryValueIsRead(t *testing.T) {
	config := parse(t, whole)
	process := config.Kinds["process"]
	switch {
	case config.Workers != Workers{Duration(2 * time.Second), Duration(6 * time.Second), Duration(5 * time.Second)},
		config.Events != Events{Duration(3 * time.Second), Duration(100 * time.Millisecond), Duration(time.Minute)},
		config.Pools["cpu"] != Pool{Placed, "b1", Duration(2 * time.Minute)},
		config.Pools["mail"] != Pool{Direct, "", 0},
		process.SameKey != Join, process.Tries != 2, *process.LostFree != 0,
		process.Limits != Limits{
			Duration(time.Second), Duration(10 * time.Minute), Duration(2 * time.Second),
			Duration(30 * time.Second), Duration(2 * time.Minute),
		}:
		t.Errorf("something was read wrong: %+v", config)
	}
	if !process.AllowsMove("cpu", "gpu") || process.AllowsMove("gpu", "cpu") {
		t.Error("only the move from cpu to gpu was allowed")
	}
}

func TestTheLastWaitRepeats(t *testing.T) {
	kind := parse(t, whole).Kinds["process"]
	for tries, want := range map[int]time.Duration{1: 10 * time.Second, 2: 90 * time.Second, 3: 90 * time.Second, 50: 90 * time.Second} {
		if got := kind.WaitAfter(tries); got != want {
			t.Errorf("after %d tries: got %s, want %s", tries, got, want)
		}
	}
	if got := parse(t, whole).Kinds["mail"].WaitAfter(1); got != 0 {
		t.Errorf("without waits the next try comes at once, not after %s", got)
	}
}

// The schema tells a project's author the defaults; the code applies them.
func TestDefaultsAreTheOnesTheSchemaAnnounces(t *testing.T) {
	type property struct {
		Default    any                 `json:"default"`
		Properties map[string]property `json:"properties"`
	}
	var schema struct {
		Properties struct {
			Workers property `json:"workers"`
			Events  property `json:"events"`
			Kinds   struct {
				Each property `json:"additionalProperties"`
			} `json:"kinds"`
		} `json:"properties"`
	}
	if err := json.Unmarshal(schemaFile, &schema); err != nil {
		t.Fatal(err)
	}
	config := parse(t, "pools: {p: {dispatch: direct}}\nkinds: {k: {pools: [p], tries: 1, limits: {run: 1s}}}")
	kind := config.Kinds["k"]
	kindSchema := schema.Properties.Kinds.Each.Properties

	durations := []struct {
		name  string
		where map[string]property
		got   Duration
	}{
		{"report_every", schema.Properties.Workers.Properties, config.Workers.ReportEvery},
		{"lost_after", schema.Properties.Workers.Properties, config.Workers.LostAfter},
		{"ask_wait", schema.Properties.Workers.Properties, config.Workers.AskWait},
		{"timeout", schema.Properties.Events.Properties, config.Events.Timeout},
		{"first_wait", schema.Properties.Events.Properties, config.Events.FirstWait},
		{"longest_wait", schema.Properties.Events.Properties, config.Events.LongestWait},
		{"start", kindSchema["limits"].Properties, kind.Limits.Start},
		{"stop", kindSchema["limits"].Properties, kind.Limits.Stop},
	}
	for _, d := range durations {
		text, _ := d.where[d.name].Default.(string)
		want, err := time.ParseDuration(text)
		if err != nil {
			t.Errorf("%s: the schema announces no default", d.name)
		} else if d.got.Std() != want {
			t.Errorf("%s: got %s, the schema says %s", d.name, d.got.Std(), want)
		}
	}
	if string(kind.SameKey) != kindSchema["same_key"].Default {
		t.Errorf("same_key: got %s", kind.SameKey)
	}
	if want, _ := kindSchema["lost_free"].Default.(float64); *kind.LostFree != int(want) {
		t.Errorf("lost_free: got %d", *kind.LostFree)
	}
}

func TestMistakesAreRefused(t *testing.T) {
	mistakes := map[string][2]string{
		"unknown setting":          {"tries: 2", "tries: 2\n    trys: 3"},
		"unknown dispatch":         {"dispatch: direct", "dispatch: random"},
		"no such pool":             {"pools: [mail]", "pools: [post]"},
		"move out of its pools":    {"{from: cpu, to: gpu}", "{from: cpu, to: mail}"},
		"build on a direct pool":   {"{dispatch: direct}", "{dispatch: direct, build: b1}"},
		"first mark without mark":  {", mark: 2m}", "}"},
		"a duration without unit":  {"run: 1m", "run: 60"},
		"no tries":                 {"tries: 3", "tries: 0"},
		"a limit of nothing":       {"run: 1m", "run: 0m0.0s"},
		"longer than time goes":    {"run: 1m", "run: 999999999h"},
		"lost after one report":    {"lost_after: 6s", "lost_after: 5s"},
		"longest wait is shortest": {"longest_wait: 1m", "longest_wait: 1ms"},
		"moves in a circle":        {"{from: cpu, to: gpu}", "{from: cpu, to: gpu}, {from: gpu, to: cpu}"},
		"unable while only late":   {"unavailable_after: 2m", "unavailable_after: 6s"},
	}
	for name, change := range mistakes {
		t.Run(name, func(t *testing.T) {
			broken := strings.Replace(whole, change[0], change[1], 1)
			if broken == whole {
				t.Fatal("the mistake wasn't planted")
			}
			if _, err := Parse([]byte(broken)); err == nil {
				t.Error("accepted")
			}
		})
	}
}
