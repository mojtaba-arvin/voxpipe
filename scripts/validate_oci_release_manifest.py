from __future__ import annotations

import argparse
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA = ROOT / "schemas" / "oci-release-manifest.schema.json"


def validate_manifest(manifest_path: Path, schema_path: Path = DEFAULT_SCHEMA) -> dict:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(manifest)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    args = parser.parse_args()
    manifest = validate_manifest(args.manifest, args.schema)
    print(f"Validated OCI release manifest for {manifest['release']['version']} at {manifest['release']['commit']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
