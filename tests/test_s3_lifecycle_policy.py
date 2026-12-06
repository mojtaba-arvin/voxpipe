from __future__ import annotations

import pytest

from scripts.validate_s3_lifecycle_policy import validate_lifecycle_configuration


def _rules() -> list[dict]:
    return [
        {
            "ID": "voxpipe-staging-current-expiration",
            "Status": "Enabled",
            "Filter": {"Prefix": "staging/v1/"},
            "Expiration": {"Days": 90},
        },
        {
            "ID": "voxpipe-staging-noncurrent-expiration",
            "Status": "Enabled",
            "Filter": {"Prefix": "staging/v1/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 90},
        },
        {
            "ID": "voxpipe-staging-delete-marker-cleanup",
            "Status": "Enabled",
            "Filter": {"Prefix": "staging/v1/"},
            "Expiration": {"ExpiredObjectDeleteMarker": True},
        },
        {
            "ID": "voxpipe-tenant-noncurrent-expiration",
            "Status": "Enabled",
            "Filter": {"Prefix": "tenant/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
        },
        {
            "ID": "voxpipe-tenant-delete-marker-cleanup",
            "Status": "Enabled",
            "Filter": {"Prefix": "tenant/"},
            "Expiration": {"ExpiredObjectDeleteMarker": True},
        },
    ]


def _validate(
    rules: list[dict] | None = None,
    active: dict | None = None,
    recovery: dict | None = None,
    staging_days: int = 90,
    staging_noncurrent_days: int = 90,
) -> None:
    validate_lifecycle_configuration(
        {"Status": "Enabled"} if active is None else active,
        {"Status": "Enabled"} if recovery is None else recovery,
        _rules() if rules is None else rules,
        minimum_days=39,
        staging_days=staging_days,
        staging_noncurrent_days=staging_noncurrent_days,
        tenant_noncurrent_days=30,
    )


def test_valid_versioned_bucket_policy_passes() -> None:
    _validate()


def test_active_and_recovery_buckets_must_be_versioned() -> None:
    with pytest.raises(RuntimeError, match="active VoxPipe bucket versioning"):
        _validate(active={})
    with pytest.raises(RuntimeError, match="recovery bucket versioning"):
        _validate(recovery={})


def test_staging_current_and_noncurrent_retention_must_cover_recovery_window() -> None:
    rules = _rules()
    rules[0]["Expiration"]["Days"] = 30
    with pytest.raises(RuntimeError, match="at least 39 days"):
        _validate(rules=rules, staging_days=30)


def test_staging_noncurrent_versions_must_cover_recovery_window() -> None:
    rules = _rules()
    rules[1]["NoncurrentVersionExpiration"]["NoncurrentDays"] = 30
    with pytest.raises(RuntimeError, match="at least 39 days"):
        _validate(rules=rules, staging_noncurrent_days=30)


def test_tenant_current_objects_must_not_expire_by_lifecycle() -> None:
    rules = _rules()
    rules.append(
        {
            "ID": "unsafe-tenant-current-expiration",
            "Status": "Enabled",
            "Filter": {"Prefix": "tenant/"},
            "Expiration": {"Days": 30},
        }
    )
    with pytest.raises(RuntimeError, match="must not expire"):
        _validate(rules=rules)


def test_unscoped_expiration_rule_is_rejected() -> None:
    rules = _rules()
    rules.append(
        {
            "ID": "unsafe-bucket-wide-expiration",
            "Status": "Enabled",
            "Filter": {"Prefix": ""},
            "Expiration": {"Days": 30},
        }
    )
    with pytest.raises(RuntimeError, match="must not expire"):
        _validate(rules=rules)


def test_missing_delete_marker_cleanup_is_rejected() -> None:
    rules = _rules()
    rules[4]["Expiration"] = {}
    with pytest.raises(RuntimeError, match="tenant expired delete-marker cleanup"):
        _validate(rules=rules)


def test_tenant_noncurrent_retention_must_match_operator_policy() -> None:
    rules = _rules()
    rules[3]["NoncurrentVersionExpiration"]["NoncurrentDays"] = 60
    with pytest.raises(RuntimeError, match="tenant noncurrent-version expiry"):
        _validate(rules=rules)
