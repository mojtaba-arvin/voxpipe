#!/usr/bin/env python3
"""Collect redacted, read-only S3 retention configuration and version inventory evidence.

This tool never treats a lifecycle rule as proof that historical data expired.
The report deliberately leaves backup expiry and provider erasure unknown until
an operator supplies authoritative provider-side evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any


def _error_code(error: Exception) -> str:
    response = getattr(error, "response", {})
    return str(response.get("Error", {}).get("Code", "unavailable"))


def _call(client: Any, method: str, **kwargs: Any) -> tuple[dict[str, Any] | None, str]:
    try:
        return getattr(client, method)(**kwargs), "available"
    except Exception as error:  # provider SDK exceptions are intentionally redacted
        code = _error_code(error)
        if code in {"NoSuchLifecycleConfiguration", "NoSuchReplicationConfiguration", "NoSuchObjectLockConfiguration", "ObjectLockConfigurationNotFoundError", "NoSuchPublicAccessBlockConfiguration", "NoSuchBucketPolicy"}:
            return {}, "not_configured"
        if code in {"NoSuchBucket", "404", "NotFound"}:
            return None, "not_found"
        return None, "unknown"


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _lifecycle_summary(response: dict[str, Any] | None, status: str) -> dict[str, Any]:
    if status != "available" or response is None:
        return {"state": status, "rules": []}
    rules = []
    for rule in response.get("Rules", []):
        filter_value = rule.get("Filter", {})
        prefix = filter_value.get("Prefix", "")
        if not prefix and isinstance(filter_value.get("And"), dict):
            prefixes = filter_value["And"].get("Prefix", "")
            prefix = prefixes if isinstance(prefixes, str) else ",".join(prefixes) if isinstance(prefixes, list) else ""
        rules.append({
            "scope": "staging" if prefix.startswith("staging/v1/") else
                     "tenant" if prefix.startswith("tenant/") else "other_or_unscoped",
            "status": rule.get("Status", "unknown"),
            "current_expiration_days": rule.get("Expiration", {}).get("Days"),
            "current_expiration_date_configured": bool(rule.get("Expiration", {}).get("Date")),
            "noncurrent_expiration_days": rule.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays"),
            "expired_delete_marker_cleanup": rule.get("Expiration", {}).get("ExpiredObjectDeleteMarker") is True,
        })
    return {"state": "configured" if rules else "empty", "rules": rules}


def _version_inventory(client: Any, bucket: str, max_pages: int) -> dict[str, Any]:
    if max_pages < 1:
        return {"state": "invalid_page_cap", "pages": 0, "versions": 0, "delete_markers": 0, "current_versions": 0, "oldest_observed_version_at": None}
    key_marker = None
    version_marker = None
    versions = 0
    delete_markers = 0
    current_versions = 0
    oldest: datetime | None = None
    pages = 0
    try:
        while True:
            args: dict[str, Any] = {"Bucket": bucket, "MaxKeys": 1000}
            if key_marker:
                args["KeyMarker"] = key_marker
            if version_marker:
                args["VersionIdMarker"] = version_marker
            response = client.list_object_versions(**args)
            pages += 1
            for collection, counter in (("Versions", "version"), ("DeleteMarkers", "marker")):
                for item in response.get(collection, []):
                    if counter == "version":
                        versions += 1
                        if item.get("IsLatest"):
                            current_versions += 1
                    else:
                        delete_markers += 1
                    modified = item.get("LastModified")
                    if isinstance(modified, datetime) and (oldest is None or modified < oldest):
                        oldest = modified
            if not response.get("IsTruncated"):
                return {
                    "state": "complete",
                    "pages": pages,
                    "versions": versions,
                    "delete_markers": delete_markers,
                    "current_versions": current_versions,
                    "oldest_observed_version_at": oldest.astimezone(timezone.utc).isoformat() if oldest else None,
                }
            if pages >= max_pages:
                return {
                    "state": "incomplete_page_cap",
                    "pages": pages,
                    "versions": versions,
                    "delete_markers": delete_markers,
                    "current_versions": current_versions,
                    "oldest_observed_version_at": oldest.astimezone(timezone.utc).isoformat() if oldest else None,
                }
            next_key = response.get("NextKeyMarker")
            next_version = response.get("NextVersionIdMarker")
            if not next_key or (next_key == key_marker and next_version == version_marker):
                return {
                    "state": "incomplete_pagination",
                    "pages": pages,
                    "versions": versions,
                    "delete_markers": delete_markers,
                    "current_versions": current_versions,
                    "oldest_observed_version_at": oldest.astimezone(timezone.utc).isoformat() if oldest else None,
                }
            key_marker, version_marker = next_key, next_version
    except Exception:
        return {
            "state": "unknown",
            "pages": pages,
            "versions": versions,
            "delete_markers": delete_markers,
            "current_versions": current_versions,
            "oldest_observed_version_at": oldest.astimezone(timezone.utc).isoformat() if oldest else None,
        }


def collect_bucket_evidence(client: Any, label: str, bucket: str, *, max_pages: int = 100) -> dict[str, Any]:
    versioning, versioning_state = _call(client, "get_bucket_versioning", Bucket=bucket)
    lifecycle, lifecycle_state = _call(client, "get_bucket_lifecycle_configuration", Bucket=bucket)
    encryption, encryption_state = _call(client, "get_bucket_encryption", Bucket=bucket)
    object_lock, object_lock_state = _call(client, "get_object_lock_configuration", Bucket=bucket)
    replication, replication_state = _call(client, "get_bucket_replication", Bucket=bucket)
    public_access, public_access_state = _call(client, "get_public_access_block", Bucket=bucket)
    policy, policy_state = _call(client, "get_bucket_policy", Bucket=bucket)

    encryption_rules = (encryption or {}).get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
    encryption_algorithms = sorted({
        rule.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm", "unknown")
        for rule in encryption_rules
    })
    kms_ids = sorted({
        _fingerprint(rule.get("ApplyServerSideEncryptionByDefault", {}).get("KMSMasterKeyID", ""))
        for rule in encryption_rules
        if rule.get("ApplyServerSideEncryptionByDefault", {}).get("KMSMasterKeyID")
    })
    lock = (object_lock or {}).get("ObjectLockConfiguration", {})
    lock_default = lock.get("Rule", {}).get("DefaultRetention", {})
    replication_rules = (replication or {}).get("ReplicationConfiguration", {}).get("Rules", [])
    public_block = (public_access or {}).get("PublicAccessBlockConfiguration", {})
    policy_text = (policy or {}).get("Policy", "")

    return {
        "label": label,
        "bucket_fingerprint": _fingerprint(bucket),
        "versioning": {
            "state": versioning_state,
            "status": (versioning or {}).get("Status", "unknown"),
            "mfa_delete": (versioning or {}).get("MFADelete", "unknown"),
        },
        "lifecycle": _lifecycle_summary(lifecycle, lifecycle_state),
        "encryption": {
            "state": encryption_state,
            "algorithms": encryption_algorithms,
            "kms_key_fingerprints": kms_ids,
        },
        "object_lock": {
            "state": object_lock_state,
            "enabled": lock.get("ObjectLockEnabled", "unknown"),
            "default_mode": lock_default.get("Mode", "unknown"),
            "default_days": lock_default.get("Days"),
            "default_years": lock_default.get("Years"),
        },
        "replication": {
            "state": replication_state,
            "rule_count": len(replication_rules),
            "enabled_rule_count": sum(1 for rule in replication_rules if rule.get("Status") == "Enabled"),
        },
        "public_access_block": {
            "state": public_access_state,
            "all_blocked": all(public_block.get(key) is True for key in (
                "BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"
            )) if public_access_state == "available" else None,
        },
        "bucket_policy": {
            "state": policy_state,
            "sha256": hashlib.sha256(policy_text.encode("utf-8")).hexdigest() if policy_text else None,
        },
        "version_inventory": _version_inventory(client, bucket, max_pages),
        # A configuration snapshot and current version listing cannot prove that
        # historical backups have actually expired or that off-host copies are gone.
        "backup_expiry_disposition": "unknown",
        "provider_erasure_disposition": "not_assessed",
    }


def parse_bucket_map(value: str) -> list[tuple[str, str]]:
    buckets: list[tuple[str, str]] = []
    for item in value.split(";"):
        if not item.strip():
            continue
        label, separator, bucket = item.partition(":")
        label_parts = label.split("-")
        base_label = label_parts[0]
        suffix_valid = len(label_parts) == 1 or (
            len(label_parts) == 2 and 1 <= len(label_parts[1]) <= 16
            and label_parts[1].isalnum()
        )
        if not separator or base_label not in {"active", "recovery", "backup", "replica"} or not suffix_valid or not bucket.strip():
            raise ValueError("VOXPIPE_S3_AUDIT_BUCKETS must use active|recovery|backup|replica[-N]:bucket entries")
        if any(existing_label == label for existing_label, _ in buckets):
            raise ValueError(f"duplicate bucket label: {label}")
        buckets.append((label, bucket.strip()))
    if not any(label == "active" for label, _ in buckets):
        raise ValueError("an active:bucket entry is required")
    return buckets


def build_report(client: Any, bucket_map: list[tuple[str, str]], *, max_pages: int = 100) -> dict[str, Any]:
    buckets = [collect_bucket_evidence(client, label, bucket, max_pages=max_pages) for label, bucket in bucket_map]
    has_backup = any(label.split("-", 1)[0] in {"backup", "recovery", "replica"} for label, _ in bucket_map)
    all_inventories_complete = all(item["version_inventory"]["state"] == "complete" for item in buckets)
    all_versioned = all(item["versioning"]["status"] == "Enabled" for item in buckets)
    return {
        "schema_version": "voxpipe.s3-retention-evidence.v1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "scope": "read_only_bucket_configuration_and_version_inventory",
        "buckets": buckets,
        "summary": {
            "backup_bucket_configured": has_backup,
            "version_inventory_complete": all_inventories_complete,
            "all_buckets_versioned": all_versioned,
            "backup_expiry_disposition": "unknown",
            "provider_erasure_disposition": "not_assessed",
            "production_erasure_claim_permitted": False,
            "operator_attestation_required": True,
        },
    }


def main() -> int:
    import boto3
    from botocore.config import Config

    env = os.environ
    bucket_map = parse_bucket_map(env.get("VOXPIPE_S3_AUDIT_BUCKETS", ""))
    endpoint = env.get("VOXPIPE_S3_ENDPOINT_URL") or None
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=env.get("VOXPIPE_S3_REGION", "us-east-1"),
        aws_access_key_id=env.get("VOXPIPE_S3_AUDIT_ACCESS_KEY_ID") or None,
        aws_secret_access_key=env.get("VOXPIPE_S3_AUDIT_SECRET_ACCESS_KEY") or None,
        config=Config(retries={"max_attempts": 3, "mode": "standard"}, s3={"addressing_style": env.get("VOXPIPE_S3_ADDRESSING_STYLE", "path")}),
    )
    print(json.dumps(build_report(client, bucket_map), sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
