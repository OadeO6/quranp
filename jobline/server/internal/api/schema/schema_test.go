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

	"go.yaml.in/yaml/v3"

	"jobline/server/internal/api/client"
	"jobline/server/internal/api/schema"
	"jobline/server/internal/api/worker"
)

const examples = "../../../../api/examples"

// messages maps each schema that travels as a message to the Go type generated
// for it. A test holds this list against the contracts.
var messages = map[string]reflect.Type{
	"client/Problem":         reflect.TypeFor[client.Problem](),
	"client/NewJob":          reflect.TypeFor[client.NewJob](),
	"client/Job":             reflect.TypeFor[client.Job](),
	"client/Release":         reflect.TypeFor[client.Release](),
	"client/ReleaseByKey":    reflect.TypeFor[client.ReleaseByKey](),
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
	"worker/Problem":         reflect.TypeFor[worker.Problem](),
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
	for _, folder := range []string{"invalid", "invalid-for-the-server"} {
		for name, e := range read(t, folder) {
			t.Run(name, func(t *testing.T) {
				if _, invalid := errors.AsType[*schema.InvalidError](check(set, e)); !invalid {
					t.Error("not refused as invalid")
				}
			})
		}
	}
}

func TestEveryMessageOfTheContractsIsTestedWithAnExample(t *testing.T) {
	shown := make(map[string]bool)
	for _, e := range read(t, "valid") {
		shown[e.schema] = true
	}
	for _, contract := range []string{"client", "worker"} {
		sent := make(map[string]bool)
		document := parse(t, contract)
		collectMessages(document["paths"], sent)
		collectMessages(document["webhooks"], sent)
		if len(sent) == 0 {
			t.Fatalf("found no messages in %s", contract)
		}
		sent["Problem"] = true // reached through a shared response
		for name := range sent {
			name = contract + "/" + name
			if !shown[name] {
				t.Errorf("no example of %s", name)
			}
			if _, ok := messages[name]; !ok {
				t.Errorf("%s isn't checked against its Go type", name)
			}
		}
	}
}

// collectMessages finds the schemas that bodies refer to.
func collectMessages(node any, found map[string]bool) {
	switch node := node.(type) {
	case map[string]any:
		if body, ok := node["schema"].(map[string]any); ok {
			if reference, ok := body["$ref"].(string); ok {
				found[reference[strings.LastIndex(reference, "/")+1:]] = true
			}
		}
		for _, inner := range node {
			collectMessages(inner, found)
		}
	case []any:
		for _, inner := range node {
			collectMessages(inner, found)
		}
	}
}

// In { description: One, two. } YAML reads "two." as a second key without a
// value, and the description quietly loses its end.
func TestNoTextOfTheContractsIsCutOff(t *testing.T) {
	var look func(node any, place string)
	look = func(node any, place string) {
		switch node := node.(type) {
		case map[string]any:
			for name, inner := range node {
				look(inner, place+"/"+name)
			}
		case []any:
			for _, inner := range node {
				look(inner, place)
			}
		case nil:
			t.Errorf("%s has no value: is a text before it missing its quotes?", place)
		}
	}
	for _, contract := range []string{"common", "client", "worker"} {
		look(parse(t, contract), contract)
	}
}

func parse(t *testing.T, contract string) map[string]any {
	t.Helper()
	raw, err := os.ReadFile(contract + ".yaml")
	if err != nil {
		t.Fatal(err)
	}
	var document map[string]any
	if err := yaml.Unmarshal(raw, &document); err != nil {
		t.Fatal(err)
	}
	return document
}

func TestEveryCallWithABodyIsChecked(t *testing.T) {
	set := load(t)
	for _, contract := range []string{"client", "worker"} {
		paths, _ := parse(t, contract)["paths"].(map[string]any)
		for path, calls := range paths {
			if calls, _ := calls.(map[string]any); calls["post"] == nil {
				continue
			}
			call := "POST " + path
			if _, invalid := errors.AsType[*schema.InvalidError](set.CheckRequest(call, []byte(`[]`))); !invalid {
				t.Errorf("%s lets anything through", call)
			}
		}
	}
	if err := set.CheckRequest("GET /v1/jobs/{job}", nil); err != nil {
		t.Errorf("a call without a body was refused: %v", err)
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
