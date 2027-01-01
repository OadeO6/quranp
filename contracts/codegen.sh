#!/usr/bin/env bash
# Generates the Pydantic models of quranp-contracts from the schemas in jobs/ and result/. Run it
# after changing one. It needs `datamodel-codegen` on the PATH.
set -euo pipefail
cd "$(dirname "$0")"
models=python/quranp-contracts/src/quranp_contracts

# Nothing generated earlier stays behind when its schema goes.
find "$models" -name '*.py' ! -name '__init__.py' -delete

for schema in jobs/*.schema.json result/*.schema.json; do
  name=$(basename "$schema" .schema.json)
  datamodel-codegen \
    --input "$schema" \
    --input-file-type jsonschema \
    --output "$models/${name//./_}.py" \
    --output-model-type pydantic_v2.BaseModel \
    --target-python-version 3.12 \
    --formatters builtin \
    --custom-file-header "# Generated from contracts/$schema by contracts/codegen.sh. Do not edit." \
    --use-annotated \
    --use-standard-collections \
    --use-union-operator \
    --use-schema-description \
    --use-field-description \
    --use-double-quotes \
    --use-title-as-name \
    --collapse-root-models \
    --capitalise-enum-members \
    --enum-field-as-literal all \
    --disable-timestamp
done
