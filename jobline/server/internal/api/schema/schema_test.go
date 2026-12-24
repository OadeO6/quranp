package schema_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/common"
	"jobline/server/internal/api/schema"
	"jobline/server/internal/api/worker"
)

const examples = "../../../../api/examples"

// messages maps each schema that travels as a whole message, or that other
// messages carry, to the Go type generated for it.
var messages = map[string]reflect.Type{
	"common/Problem":         reflect.TypeFor[common.Problem](),
	"client/NewJob":          reflect.TypeFor[client.NewJob](),
	"client/Job":             reflect.TypeFor[client.Job](),
	"client/Release":         reflect.TypeFor[client.Release](),
	"client/Rerun":           reflect.TypeFor[client.Rerun](),
	"client/RerunMany":       reflect.TypeFor[client.RerunMany](),
	"client/Reran":           reflect.TypeFor[client.Reran](),
	"client/FailedPage":      reflect.TypeFor[client.FailedPage](),
	"client/JobChangedEvent": reflect.TypeFor[client.JobChangedEvent](),
	"worker/Hello":           reflect.TypeFor[worker.Hello](),
	"worker/Welcome":         reflect.TypeFor[worker.Welcome](),
	"worker/Ask":             reflect.TypeFor[worker.Ask](),
	"worker/Given":           reflect.TypeFor[worker.Given](),
	"worker/Started":         reflect.TypeFor[worker.Started](),
	"worker/AttemptVerdict":  reflect.TypeFor[worker.AttemptVerdict](),
	"worker/Report":          reflect.TypeFor[worker.Report](),
	"worker/Verdicts":        reflect.TypeFor[worker.Verdicts](),
	"worker/Finish":          reflect.TypeFor[worker.Finish](),
	"worker/Bye":             reflect.TypeFor[worker.Bye](),
}

type example struct {
	schema string // such as client/NewJob
	body   []byte
}

func load(t *testing.T) *schema.Set {
	t.Helper()
	set, err := schema.Load()
	if err != nil {
		t.Fatal(err)
	}
	return set
}

func read(t *testing.T, folder string) map[string]example {
	t.Helper()
	found := make(map[string]example)
	root := filepath.Join(examples, folder)
	err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return err
		}
		body, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		name, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		name = filepath.ToSlash(name)
		schemaName, _, _ := strings.Cut(name, ".")
		found[name] = example{schema: schemaName, body: body}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(found) == 0 {
		t.Fatalf("no examples under %s", root)
	}
	return found
}

func check(set *schema.Set, e example) error {
	contract, name, _ := strings.Cut(e.schema, "/")
	return set.Check(schema.Contract(contract), name, e.body)
}

func TestValidExamplesSurviveTheGoTypes(t *testing.T) {
	set := load(t)
	for name, e := range read(t, "valid") {
		t.Run(name, func(t *testing.T) {
			if err := check(set, e); err != nil {
				t.Fatalf("refused: %v", err)
			}
			goType, ok := messages[e.schema]
			if !ok {
				t.Fatalf("%s is not in the list of messages", e.schema)
			}
			value := reflect.New(goType).Interface()
			decoder := json.NewDecoder(bytes.NewReader(e.body))
			decoder.DisallowUnknownFields()
			if err := decoder.Decode(value); err != nil {
				t.Fatal(err)
			}
			again, err := json.Marshal(value)
			if err != nil {
				t.Fatal(err)
			}
			if want, got := exact(t, e.body), exact(t, again); !reflect.DeepEqual(want, got) {
				t.Errorf("changed on the way\nwant %v\ngot  %v", want, got)
			}
		})
	}
}

func TestInvalidExamplesAreRefused(t *testing.T) {
	set := load(t)
	for name, e := range read(t, "invalid") {
		t.Run(name, func(t *testing.T) {
			if _, invalid := errors.AsType[*schema.InvalidError](check(set, e)); !invalid {
				t.Error("not refused as invalid")
			}
		})
	}
}

func TestEveryMessageHasAnExample(t *testing.T) {
	shown := make(map[string]bool)
	for _, e := range read(t, "valid") {
		shown[e.schema] = true
	}
	for name := range messages {
		if !shown[name] {
			t.Errorf("no example of %s", name)
		}
	}
}

func TestTheProblemNamesTheWrongPlace(t *testing.T) {
	err := load(t).Check(schema.Client, "NewJob", []byte(`{"kind":"a","key":"","holder":"h","input":{}}`))
	if err == nil || !strings.HasPrefix(err.Error(), "/key: ") {
		t.Errorf("got %v", err)
	}
}

// exact reads JSON without rounding large numbers.
func exact(t *testing.T, body []byte) any {
	t.Helper()
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		t.Fatal(err)
	}
	return value
}
