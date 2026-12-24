// Package schema checks JSON messages against Jobline's OpenAPI contracts.
//
// A schema in OpenAPI 3.1 is plain JSON Schema 2020-12, so the contracts
// themselves are the check: a limit written there holds without being repeated
// in code.
package schema

import (
	"bytes"
	"embed"
	"encoding/json/jsontext"
	"errors"
	"fmt"
	"io"
	"regexp"
	"slices"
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
	if err := readable(body); err != nil {
		return &InvalidError{Problems: []string{err.Error()}}
	}
	value, err := jsonschema.UnmarshalJSON(bytes.NewReader(body))
	if err != nil {
		return &InvalidError{Problems: []string{errNotJSON.Error()}}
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

var errNotJSON = errors.New("the body isn't JSON in UTF-8, or names a field twice")

// freeForm are the fields whose content is the project's own.
var freeForm = []string{"input", "result"}

var (
	fieldName    = regexp.MustCompile(`^[a-z][a-z0-9_]*$`)
	hugeExponent = regexp.MustCompile(`[eE][+-]?0*[1-9][0-9]{2,}$`)
)

// readable refuses what a schema lets through and the server would then read
// wrongly or couldn't save. The strict reader refuses broken UTF-8 and names
// given twice. This adds:
//
//   - names that aren't plain lower case: Go matches names without regard to
//     case, so "Size" would overwrite "size" after the check;
//   - a NUL character, which Postgres can't keep in a text;
//   - numbers of hundreds of digits or with an exponent of hundreds, which Go's
//     own numbers can't hold and the check takes seconds for.
func readable(body []byte) error {
	decoder := jsontext.NewDecoder(bytes.NewReader(body))
	for {
		token, err := decoder.ReadToken()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return errNotJSON
		}
		if token.Kind() == '0' && !isUsualNumber(token.String()) {
			return fmt.Errorf("%s: this number is beyond all measure", decoder.StackPointer())
		}
		if token.Kind() != '"' {
			continue
		}
		text := token.String()
		// Inside an object, names and values take turns; a name comes first.
		if kind, count := decoder.StackIndex(decoder.StackDepth()); kind == '{' && count%2 == 1 {
			if !fieldName.MatchString(text) {
				return fmt.Errorf("%s: field names are lower case letters, digits and _", decoder.StackPointer())
			}
			if slices.Contains(freeForm, text) {
				if err := skip(decoder, text); err != nil {
					return err
				}
			}
			continue
		}
		if strings.ContainsRune(text, 0) {
			return fmt.Errorf("%s: holds a NUL character", decoder.StackPointer())
		}
	}
}

// skip passes over the value of a free-form field, whatever it holds.
//
// Its nesting and its numbers have a limit, because whoever gets it has one. A job
// that no worker can read would block every worker it is offered to.
func skip(decoder *jsontext.Decoder, field string) error {
	const deepest = 100
	outside := decoder.StackDepth()
	for {
		token, err := decoder.ReadToken()
		if err != nil {
			return errNotJSON
		}
		if token.Kind() == '0' && len(strings.TrimPrefix(token.String(), "-")) > longestNumber {
			return fmt.Errorf("/%s: holds a number of more than 100 digits", field)
		}
		switch depth := decoder.StackDepth() - outside; {
		case depth > deepest:
			return fmt.Errorf("/%s: nested more than %d levels deep", field, deepest)
		case depth == 0:
			return nil
		}
	}
}

// longestNumber is how many characters a number may have, without its sign.
const longestNumber = 100

func isUsualNumber(text string) bool {
	return len(strings.TrimPrefix(text, "-")) <= longestNumber && !hugeExponent.MatchString(text)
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
