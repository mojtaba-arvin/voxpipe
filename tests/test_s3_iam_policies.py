from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _policy(name: str) -> dict:
    return json.loads((ROOT / "deploy" / "s3" / "policies" / name).read_text(encoding="utf-8"))


def test_api_staging_identity_cannot_list_or_delete_historical_versions() -> None:
    policy = _policy("api-staging.json")
    actions = {
        action
        for statement in policy["Statement"]
        for action in statement["Action"]
    }
    assert "s3:ListBucketVersions" not in actions
    assert "s3:DeleteObjectVersion" not in actions
    assert "s3:DeleteObject" in actions


def test_worker_version_permissions_are_limited_to_staging_and_tenant_prefixes() -> None:
    policy = _policy("worker-storage.json")
    list_versions = next(
        statement
        for statement in policy["Statement"]
        if "s3:ListBucketVersions" in statement["Action"]
    )
    delete_versions = next(
        statement
        for statement in policy["Statement"]
        if "s3:DeleteObjectVersion" in statement["Action"]
    )
    prefixes = list_versions["Condition"]["StringLike"]["s3:prefix"]
    assert set(prefixes) == {"staging/v1/*", "tenant/*"}
    resources = delete_versions["Resource"]
    assert len(resources) == 2
    assert all(
        resource.endswith("/staging/v1/*") or resource.endswith("/tenant/*")
        for resource in resources
    )
    assert all("voxpipe-staging-e2e" in resource for resource in resources)
