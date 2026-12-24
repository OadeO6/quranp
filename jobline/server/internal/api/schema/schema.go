// Package schema checks JSON messages against Jobline's OpenAPI contracts.
//
// A schema in OpenAPI 3.1 is plain JSON Schema 2020-12, so the contracts
// themselves are the check: a limit written there holds without being repeated
// in code.
package schema

import (
	"bytes"
	"embed"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"

	"github.com/santhosh-tekuri/jsonschema/v6"
	"go.yaml.in/yaml/v3"
	"golang.org/x/text/language"
	"golang.org/x/text/message"
)

//go:embed common.yaml client.yaml worker.yaml
var contracts embed.FS

// Contract is one of the contract files.
type Contract string

// The contract files.
const (
	Common Contract = "common"
	Client Contract = "client"
	Worker Contract = "worker"
)

// A Set holds the schemas of all contracts, compiled.
type Set struct {
	schemas map[string]*jsonschema.Schema
	bodies  map[string]body
}

// body is what a call has to send.
type body struct {
	contract Contract
	schema   string
}

// Load compiles every schema of every contract. It fails only when a contract
// itself is broken.
func Load() (*Set, error) {
	compiler := jsonschema.NewCompiler()
	compiler.DefaultDraft(jsonschema.Draft2020)
	compiler.AssertFormat()

	names := make(map[Contract][]string)
	set := &Set{schemas: make(map[string]*jsonschema.Schema), bodies: make(map[string]body)}
	for _, contract := range []Contract{Common, Client, Worker} {
		document, err := read(contract)
		if err != nil {
			return nil, err
		}
		if err := compiler.AddResource(url(contract), document); err != nil {
			return nil, fmt.Errorf("add contract %s: %w", contract, err)
		}
		names[contract], err = schemaNames(document)
		if err != nil {
			return nil, fmt.Errorf("contract %s: %w", contract, err)
		}
		set.addBodies(contract, document)
	}

	for contract, schemas := range names {
		for _, name := range schemas {
			compiled, err := compiler.Compile(url(contract) + "#/components/schemas/" + name)
			if err != nil {
				return nil, fmt.Errorf("compile schema %s of %s: %w", name, contract, err)
			}
			set.schemas[id(contract, name)] = compiled
		}
	}
	return set, nil
}

// Check says what is wrong with a message, or nil when it fits its schema.
func (s *Set) Check(contract Contract, name string, body []byte) error {
	compiled, ok := s.schemas[id(contract, name)]
	if !ok {
		return fmt.Errorf("the contract %s has no schema %s", contract, name)
	}
	value, err := jsonschema.UnmarshalJSON(bytes.NewReader(body))
	if err != nil {
		return &InvalidError{Problems: []string{"the body is not JSON"}}
	}
	if found := unreadable(value, ""); len(found) > 0 {
		return &InvalidError{Problems: found}
	}
	if err := compiled.Validate(value); err != nil {
		if invalid, ok := errors.AsType[*jsonschema.ValidationError](err); ok {
			return &InvalidError{Problems: problems(invalid)}
		}
		return fmt.Errorf("check a message against %s of %s: %w", name, contract, err)
	}
	return nil
}

// CheckRequest checks the body of a call, named as Go's router names it, such as
// "POST /v1/jobs/{job}/release". A call without a body in the contract fits.
func (s *Set) CheckRequest(call string, content []byte) error {
	body, ok := s.bodies[call]
	if !ok {
		return nil
	}
	return s.Check(body.contract, body.schema, content)
}

// addBodies notes which schema each call of a contract sends.
func (s *Set) addBodies(contract Contract, document any) {
	paths, _ := at(document, "paths").(map[string]any)
	for path, calls := range paths {
		calls, _ := calls.(map[string]any)
		for method, call := range calls {
			reference, _ := at(call, "requestBody", "content", "application/json", "schema", "$ref").(string)
			if name, ok := strings.CutPrefix(reference, "#/components/schemas/"); ok {
				s.bodies[strings.ToUpper(method)+" "+path] = body{contract, name}
			}
		}
	}
}

// at walks down a document, or returns nil where the way ends.
func at(node any, way ...string) any {
	for _, step := range way {
		inner, _ := node.(map[string]any)
		node = inner[step]
	}
	return node
}

// InvalidError is a message that doesn't fit its schema.
type InvalidError struct {
	// Problems names each wrong place and what is wrong there.
	Problems []string
}

func (e *InvalidError) Error() string {
	return strings.Join(e.Problems, "; ")
}

func read(contract Contract) (any, error) {
	raw, err := contracts.ReadFile(string(contract) + ".yaml")
	if err != nil {
		return nil, fmt.Errorf("read contract %s: %w", contract, err)
	}
	var document any
	if err := yaml.Unmarshal(raw, &document); err != nil {
		return nil, fmt.Errorf("parse contract %s: %w", contract, err)
	}
	return document, nil
}

func schemaNames(document any) ([]string, error) {
	schemas, ok := at(document, "components", "schemas").(map[string]any)
	if !ok {
		return nil, errors.New("it has no components.schemas")
	}
	names := make([]string, 0, len(schemas))
	for name := range schemas {
		names = append(names, name)
	}
	return names, nil
}

// freeForm are the fields whose content is the project's own.
var freeForm = []string{"input", "result"}

// unreadable finds what a schema lets through and the server would then read
// wrongly or couldn't save:
//
//   - a field name with capitals: Go matches names without regard to case, so
//     such a field would overwrite the real one after the check;
//   - a NUL character, which Postgres can't keep in a text.
func unreadable(value any, place string) []string {
	var found []string
	switch value := value.(type) {
	case map[string]any:
		for name, inner := range value {
			if name != strings.ToLower(name) {
				found = append(found, place+"/"+name+": field names have no capitals")
			}
			if !slices.Contains(freeForm, name) {
				found = append(found, unreadable(inner, place+"/"+name)...)
			}
		}
	case []any:
		for i, inner := range value {
			found = append(found, unreadable(inner, place+"/"+strconv.Itoa(i))...)
		}
	case string:
		if strings.ContainsRune(value, 0) {
			found = append(found, place+": holds a NUL character")
		}
	}
	return found
}

// problems flattens the validator's tree to its leaves, which are the causes.
func problems(err *jsonschema.ValidationError) []string {
	if len(err.Causes) == 0 {
		place := "/" + strings.Join(err.InstanceLocation, "/")
		what := err.ErrorKind.LocalizedString(message.NewPrinter(language.English))
		return []string{place + ": " + what}
	}
	var all []string
	for _, cause := range err.Causes {
		all = append(all, problems(cause)...)
	}
	return all
}

// url is where the compiler knows a contract by; it is never fetched.
func url(contract Contract) string { return "contract:///" + string(contract) + ".yaml" }

func id(contract Contract, name string) string { return string(contract) + "/" + name }
