#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$BASH_SOURCE")/.." && pwd)"
OUTPUT_DIR="$ROOT_DIR/sdk/go/generated"

usage() {
  echo "usage: $0 [--output-dir <path>]" >&2
  exit 2
}

if [[ $# -gt 0 ]]; then
  [[ $# -eq 2 && "$1" == "--output-dir" ]] || usage
  OUTPUT_DIR="$2"
  if [[ "$OUTPUT_DIR" != /* ]]; then
    OUTPUT_DIR="$ROOT_DIR/$OUTPUT_DIR"
  fi
fi

generate_client() {
  local config_path="$1"
  local spec_path="$2"
  local output_path="$3"
  local temporary_config
  temporary_config="$(mktemp)"
  sed "s|^output:.*$|output: $output_path|" "$ROOT_DIR/$config_path" > "$temporary_config"
  (
    cd "$ROOT_DIR"
    go run github.com/oapi-codegen/oapi-codegen/v2/cmd/oapi-codegen@v2.8.0 \
      --config "$temporary_config" \
      "$ROOT_DIR/$spec_path"
  )
  rm -f "$temporary_config"
}

mkdir -p "$OUTPUT_DIR/ingestion" "$OUTPUT_DIR/webhooks"
generate_client \
  "sdk/go/config/ingestion.yaml" \
  "contracts/openapi/ingestion.v1.yaml" \
  "$OUTPUT_DIR/ingestion/client.gen.go"
generate_client \
  "sdk/go/config/webhooks.yaml" \
  "contracts/openapi/webhooks.v1.yaml" \
  "$OUTPUT_DIR/webhooks/client.gen.go"
