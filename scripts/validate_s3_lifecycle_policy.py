#!/usr/bin/env python3
"""Fail closed unless active-bucket versioning and lifecycle retention are explicit."""

from __future__ import annotations

import math
import os


def minimum_staging_retention_days(
    session_ttl_seconds: int,
    max_attempts: int,
    lease_seconds: int,
    max_backoff_seconds: float,
    recovery_window_seconds: int,
    safety_margin_days: int = 7,
) -> int:
    if min(session_ttl_seconds, max_attempts, lease_seconds, recovery_window_seconds, safety_margin_days) < 0:
        raise ValueError("retention inputs cannot be negative")
    if max_attempts < 1 or lease_seconds < 1 or max_backoff_seconds < 0:
        raise ValueError("retry and lease inputs are invalid")
    retry_window = max_attempts * (lease_seconds + max_backoff_seconds)
    total = session_ttl_seconds + retry_window + recovery_window_seconds + safety_margin_days * 86400
    return math.ceil(total / 86400)


def _rule_by_id(rules: list[dict], rule_id: str, prefix: str) -> dict:
    matches = [rule for rule in rules if rule.get("ID") == rule_id]
    if len(matches) != 1:
        raise RuntimeError(f"exactly one lifecycle rule {rule_id} is required")
    rule = matches[0]
    if rule.get("Status") != "Enabled" or rule.get("Filter", {}).get("Prefix") != prefix:
        raise RuntimeError(f"lifecycle rule {rule_id} must be enabled for prefix {prefix}")
    return rule


def validate_lifecycle_configuration(
    active_versioning: dict,
    recovery_versioning: dict,
    rules: list[dict],
    *,
    minimum_days: int,
    staging_days: int,
    staging_noncurrent_days: int,
    tenant_noncurrent_days: int,
) -> None:
    if active_versioning.get("Status") != "Enabled":
        raise RuntimeError("active VoxPipe bucket versioning must be enabled")
    if recovery_versioning.get("Status") != "Enabled":
        raise RuntimeError("dedicated recovery bucket versioning must be enabled")
    if min(staging_days, staging_noncurrent_days, tenant_noncurrent_days) < 1:
        raise RuntimeError("lifecycle retention windows must be positive")
    if staging_days < minimum_days or staging_noncurrent_days < minimum_days:
        raise RuntimeError(
            f"staging current/noncurrent retention must be at least {minimum_days} days"
        )

    staging_current = _rule_by_id(rules, "voxpipe-staging-current-expiration", "staging/v1/")
    staging_noncurrent = _rule_by_id(rules, "voxpipe-staging-noncurrent-expiration", "staging/v1/")
    staging_markers = _rule_by_id(rules, "voxpipe-staging-delete-marker-cleanup", "staging/v1/")
    tenant_noncurrent = _rule_by_id(rules, "voxpipe-tenant-noncurrent-expiration", "tenant/")
    tenant_markers = _rule_by_id(rules, "voxpipe-tenant-delete-marker-cleanup", "tenant/")

    actual_staging_days = staging_current.get("Expiration", {}).get("Days")
    if not isinstance(actual_staging_days, int) or actual_staging_days < minimum_days:
        raise RuntimeError(f"staging current-version expiry must be at least {minimum_days} days")
    if actual_staging_days != staging_days:
        raise RuntimeError("staging current-version expiry does not match the configured policy")
    actual_staging_noncurrent_days = staging_noncurrent.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays")
    if not isinstance(actual_staging_noncurrent_days, int) or actual_staging_noncurrent_days < minimum_days:
        raise RuntimeError(f"staging noncurrent-version expiry must be at least {minimum_days} days")
    if actual_staging_noncurrent_days != staging_noncurrent_days:
        raise RuntimeError("staging noncurrent-version expiry does not match the configured policy")
    if staging_markers.get("Expiration", {}).get("ExpiredObjectDeleteMarker") is not True:
        raise RuntimeError("staging expired delete-marker cleanup is required")
    if tenant_noncurrent.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays") != tenant_noncurrent_days:
        raise RuntimeError("tenant noncurrent-version expiry does not match the configured policy")
    if tenant_markers.get("Expiration", {}).get("ExpiredObjectDeleteMarker") is not True:
        raise RuntimeError("tenant expired delete-marker cleanup is required")

    for rule in rules:
        prefix = rule.get("Filter", {}).get("Prefix", "")
        expiration = rule.get("Expiration", {})
        expiration_days = expiration.get("Days")
        expiration_date = expiration.get("Date")
        noncurrent = rule.get("NoncurrentVersionExpiration", {})
        noncurrent_days = noncurrent.get("NoncurrentDays")
        if prefix == "" and (expiration or noncurrent):
            raise RuntimeError("unscoped lifecycle rules are not allowed")
        if prefix.startswith("tenant/") and (expiration_days is not None or expiration_date is not None):
            raise RuntimeError("lifecycle policy must not expire current durable tenant objects")
        if prefix.startswith("tenant/") and noncurrent and noncurrent_days is None:
            raise RuntimeError("tenant noncurrent-version expiry must use an explicit day count")
        if prefix.startswith("tenant/") and noncurrent_days is not None and noncurrent_days != tenant_noncurrent_days:
            raise RuntimeError("tenant noncurrent-version expiry conflicts with the configured policy")
        if prefix.startswith("staging/v1/") and expiration_date is not None:
            raise RuntimeError("staging current-version expiry must use the configured day count")
        if prefix.startswith("staging/v1/") and expiration_days is not None and expiration_days != staging_days:
            raise RuntimeError("staging current-version expiry conflicts with the configured policy")
        if prefix.startswith("staging/v1/") and noncurrent and noncurrent_days is None:
            raise RuntimeError("staging noncurrent-version expiry must use an explicit day count")
        if prefix.startswith("staging/v1/") and noncurrent_days is not None and noncurrent_days != staging_noncurrent_days:
            raise RuntimeError("staging noncurrent-version expiry conflicts with the configured policy")


def main() -> int:
    import boto3
    from botocore.config import Config

    env = os.environ
    client = boto3.client(
        "s3",
        endpoint_url=env["VOXPIPE_S3_ENDPOINT_URL"],
        region_name=env["VOXPIPE_S3_REGION"],
        aws_access_key_id=env["SILO_ROOT_ACCESS_KEY_ID"],
        aws_secret_access_key=env["SILO_ROOT_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": env.get("VOXPIPE_S3_ADDRESSING_STYLE", "path")}),
    )
    bucket = env["VOXPIPE_S3_BUCKET"]
    recovery_bucket = env["VOXPIPE_S3_RECOVERY_BUCKET"]
    minimum_days = minimum_staging_retention_days(
        session_ttl_seconds=int(env.get("VOXPIPE_SESSION_TTL_SECONDS", "86400")),
        max_attempts=int(env.get("VOXPIPE_JOB_MAX_ATTEMPTS", "5")),
        lease_seconds=int(env.get("VOXPIPE_JOB_LEASE_SECONDS", "90")),
        max_backoff_seconds=float(env.get("VOXPIPE_WORKER_MAX_BACKOFF_SECONDS", "30")),
        recovery_window_seconds=int(env.get("VOXPIPE_S3_STAGING_RECOVERY_WINDOW_SECONDS", "2592000")),
        safety_margin_days=int(env.get("VOXPIPE_S3_STAGING_SAFETY_MARGIN_DAYS", "7")),
    )
    staging_days = int(env["VOXPIPE_S3_STAGING_LIFECYCLE_DAYS"])
    staging_noncurrent_days = int(env["VOXPIPE_S3_STAGING_NONCURRENT_RETENTION_DAYS"])
    tenant_noncurrent_days = int(env["VOXPIPE_S3_TENANT_NONCURRENT_RETENTION_DAYS"])
    lifecycle = client.get_bucket_lifecycle_configuration(Bucket=bucket)
    validate_lifecycle_configuration(
        client.get_bucket_versioning(Bucket=bucket),
        client.get_bucket_versioning(Bucket=recovery_bucket),
        lifecycle.get("Rules", []),
        minimum_days=minimum_days,
        staging_days=staging_days,
        staging_noncurrent_days=staging_noncurrent_days,
        tenant_noncurrent_days=tenant_noncurrent_days,
    )
    print(
        f"S3 active bucket versioning verified; staging current/noncurrent expiry "
        f"{staging_days}/{staging_noncurrent_days} days (minimum {minimum_days}); "
        f"tenant noncurrent retention {tenant_noncurrent_days} days; recovery bucket versioned."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
