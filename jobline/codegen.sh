#!/usr/bin/env bash
# Generates code from the contracts in api/ and from the server's SQL. Run it after
# changing either.
#
# It needs Go, and `datamodel-codegen` on the PATH. It only touches this folder,
# so it works the same wherever the folder lives.
set -euo pipefail
cd "$(dirname "$0")"
contracts="$PWD/api"

rm -f server/internal/api/*/*.gen.go server/internal/api/schema/*.yaml
for side in common client worker; do
  go -C server tool -modfile=tools/go.mod oapi-codegen \
    -config "internal/api/$side/oapi.yaml" \
    -o "internal/api/$side/$side.gen.go" \
    "$contracts/$side.yaml"
done

# The queries, written as SQL, against the layout the migrations make.
rm -f server/internal/store/*.gen.go
go -C server tool -modfile=tools/go.mod sqlc generate

# The server checks messages and its configuration against the contracts
# themselves. Go can only embed files of its own module, hence these copies.
cp api/common.yaml api/client.yaml api/worker.yaml server/internal/api/schema/
cp api/config.schema.json server/internal/config/

# Nothing generated earlier stays behind when its contract goes.
rm -f python/*/src/*/api_models.py

for side in client worker; do
  datamodel-codegen \
    --input "api/$side.yaml" \
    --input-file-type openapi \
    --openapi-scopes schemas \
    --output "python/jobline-$side/src/jobline_$side/api_models.py" \
    --output-model-type pydantic_v2.BaseModel \
    --target-python-version 3.12 \
    --formatters builtin \
    --custom-file-header "# Generated from jobline/api/$side.yaml by jobline/codegen.sh. Do not edit." \
    --use-annotated \
    --use-standard-collections \
    --use-union-operator \
    --use-schema-description \
    --use-field-description \
    --use-double-quotes \
    --collapse-root-models \
    --capitalise-enum-members \
    --output-datetime-class AwareDatetime \
    --disable-timestamp
done
