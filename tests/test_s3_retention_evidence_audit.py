from __future__ import annotations

import json
from datetime import datetime, timezone

import unittest

from scripts.audit_s3_retention_evidence import (
    build_report,
    collect_bucket_evidence,
    parse_bucket_map,
)


class FakeS3:
    def get_bucket_versioning(self, **kwargs):
        return {"Status": "Enabled", "MFADelete": "Disabled"}

    def get_bucket_lifecycle_configuration(self, **kwargs):
        return {
            "Rules": [
                {
                    "ID": "staging-expiry",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "staging/v1/"},
                    "Expiration": {"Days": 90},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 90},
                },
                {
                    "ID": "tenant-retention",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "tenant/"},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
                },
            ]
        }

    def get_bucket_encryption(self, **kwargs):
        return {
            "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "secret-kms-key-arn"}}]
            }
        }

    def get_object_lock_configuration(self, **kwargs):
        return {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled", "Rule": {"DefaultRetention": {"Mode": "GOVERNANCE", "Days": 30}}}}

    def get_bucket_replication(self, **kwargs):
        return {"ReplicationConfiguration": {"Rules": [{"Status": "Enabled", "Destination": {"Bucket": "secret-replica"}}]}}

    def get_public_access_block(self, **kwargs):
        return {"PublicAccessBlockConfiguration": {
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        }}

    def get_bucket_policy(self, **kwargs):
        return {"Policy": '{"Statement":[{"Effect":"Deny","Principal":"*"}]}'}

    def list_object_versions(self, **kwargs):
        return {
            "IsTruncated": False,
            "Versions": [{"Key": "tenant/private-audio.wav", "VersionId": "secret-version", "IsLatest": True,
                          "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc)}],
            "DeleteMarkers": [{"Key": "tenant/private-audio.wav", "VersionId": "secret-marker",
                               "LastModified": datetime(2026, 2, 1, tzinfo=timezone.utc)}],
        }


class S3RetentionEvidenceAuditTests(unittest.TestCase):
    def test_report_is_redacted_and_never_claims_expiry_or_provider_erasure(self):
        client = FakeS3()
        report = build_report(client, [("active", "private-active-bucket"), ("backup", "private-backup-bucket")])
        serialized = json.dumps(report)
        assert "private-active-bucket" not in serialized
        assert "private-backup-bucket" not in serialized
        assert "private-audio.wav" not in serialized
        assert "secret-version" not in serialized
        assert "secret-marker" not in serialized
        assert "secret-kms-key-arn" not in serialized
        assert "secret-replica" not in serialized
        self.assertEqual(report["summary"]["backup_bucket_configured"] is True
        assert report["summary"]["version_inventory_complete"] is True
        assert report["summary"]["all_buckets_versioned"] is True
        assert report["summary"]["backup_expiry_disposition"] == "unknown"
        assert report["summary"]["provider_erasure_disposition"] == "not_assessed"
        assert report["summary"]["production_erasure_claim_permitted"] is False
        assert report["summary"]["operator_attestation_required"] is True
        assert report["buckets"][0]["version_inventory"]["versions"] == 1
        assert report["buckets"][0]["version_inventory"]["delete_markers"] == 1
        assert report["buckets"][0]["lifecycle"]["rules"][0]["scope"] == "staging"
        assert report["buckets"][0]["lifecycle"]["rules"][1]["scope"] == "tenant"
        assert report["buckets"][0]["object_lock"]["default_mode"] == "GOVERNANCE"
        assert report["buckets"][0]["public_access_block"]["all_blocked"] is True


def test_version_inventory_fails_closed_at_page_cap(self):
        class TruncatedS3(FakeS3):
        def list_object_versions(self, **kwargs):
            return {"IsTruncated": True, "NextKeyMarker": "secret-next-key", "NextVersionIdMarker": "secret-next-version",
                    "Versions": [], "DeleteMarkers": []}

        report = collect_bucket_evidence(TruncatedS3(), "active", "private-bucket", max_pages=1)
        assert report["version_inventory"]["state"] == "incomplete_page_cap"
        assert "secret-next-key" not in json.dumps(report)


def test_version_inventory_permission_failure_is_unknown(self):
        class DeniedS3(FakeS3):
        def list_object_versions(self, **kwargs):
            raise RuntimeError("sensitive provider error text")

        report = collect_bucket_evidence(DeniedS3(), "active", "private-bucket")
        assert report["version_inventory"]["state"] == "unknown"
        assert "sensitive provider error text" not in json.dumps(report)


def test_bucket_map_requires_active_and_known_unique_labels(self):
        assert parse_bucket_map("active:media;backup:offsite") == [("active", "media"), ("backup", "offsite")]
        with pytest.raises(ValueError):
        parse_bucket_map("backup:offsite")
        with pytest.raises(ValueError):
        parse_bucket_map("active:media;active:other")
        with pytest.raises(ValueError):
        parse_bucket_map("active:media;unknown:bucket")
