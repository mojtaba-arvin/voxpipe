from __future__ import annotations

import unittest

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


class LifecyclePolicyTests(unittest.TestCase):
    def test_valid_versioned_bucket_policy_passes(self) -> None:
        _validate()

    def test_active_and_recovery_buckets_must_be_versioned(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "active VoxPipe bucket versioning"):
            _validate(active={})
        with self.assertRaisesRegex(RuntimeError, "recovery bucket versioning"):
            _validate(recovery={})

    def test_staging_current_versions_must_cover_recovery_window(self) -> None:
        rules = _rules()
        rules[0]["Expiration"]["Days"] = 30
        with self.assertRaisesRegex(RuntimeError, "at least 39 days"):
            _validate(rules=rules, staging_days=30)

    def test_staging_noncurrent_versions_must_cover_recovery_window(self) -> None:
        rules = _rules()
        rules[1]["NoncurrentVersionExpiration"]["NoncurrentDays"] = 30
        with self.assertRaisesRegex(RuntimeError, "at least 39 days"):
            _validate(rules=rules, staging_noncurrent_days=30)

    def test_tenant_current_objects_must_not_expire_by_lifecycle(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-tenant-current-expiration",
                "Status": "Enabled",
                "Filter": {"Prefix": "tenant/"},
                "Expiration": {"Days": 30},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "must not expire"):
            _validate(rules=rules)

    def test_unscoped_expiration_rule_is_rejected(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-bucket-wide-expiration",
                "Status": "Enabled",
                "Filter": {"Prefix": ""},
                "Expiration": {"Days": 30},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "unscoped lifecycle rules"):
            _validate(rules=rules)

    def test_conflicting_short_staging_rule_is_rejected(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-short-staging-expiration",
                "Status": "Enabled",
                "Filter": {"Prefix": "staging/v1/"},
                "Expiration": {"Days": 7},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "conflicts with the configured policy"):
            _validate(rules=rules)

    def test_conflicting_tenant_noncurrent_rule_is_rejected(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-short-tenant-noncurrent",
                "Status": "Enabled",
                "Filter": {"Prefix": "tenant/"},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "tenant noncurrent-version expiry conflicts"):
            _validate(rules=rules)

    def test_unscoped_noncurrent_rule_is_rejected(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-unscoped-noncurrent",
                "Status": "Enabled",
                "Filter": {"Prefix": ""},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "unscoped lifecycle rules"):
            _validate(rules=rules)

    def test_missing_delete_marker_cleanup_is_rejected(self) -> None:
        rules = _rules()
        rules[4]["Expiration"] = {}
        with self.assertRaisesRegex(RuntimeError, "tenant expired delete-marker cleanup"):
            _validate(rules=rules)

    def test_tenant_date_expiration_is_rejected(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-tenant-date-expiration",
                "Status": "Enabled",
                "Filter": {"Prefix": "tenant/"},
                "Expiration": {"Date": "2030-01-01T00:00:00Z"},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "must not expire current durable tenant objects"):
            _validate(rules=rules)

    def test_noncurrent_rule_requires_explicit_day_count(self) -> None:
        rules = _rules()
        rules.append(
            {
                "ID": "unsafe-tenant-noncurrent-without-days",
                "Status": "Enabled",
                "Filter": {"Prefix": "tenant/"},
                "NoncurrentVersionExpiration": {"NewerNoncurrentVersions": 1},
            }
        )
        with self.assertRaisesRegex(RuntimeError, "explicit day count"):
            _validate(rules=rules)

    def test_tenant_noncurrent_retention_must_match_operator_policy(self) -> None:
        rules = _rules()
        rules[3]["NoncurrentVersionExpiration"]["NoncurrentDays"] = 60
        with self.assertRaisesRegex(RuntimeError, "tenant noncurrent-version expiry"):
            _validate(rules=rules)


if __name__ == "__main__":
    unittest.main()
