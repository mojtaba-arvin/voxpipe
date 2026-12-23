from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _policy(name: str) -> dict:
    return json.loads((ROOT / "deploy" / "s3" / "policies" / name).read_text(encoding="utf-8"))


class S3RuntimePolicyTests(unittest.TestCase):
    def test_api_staging_identity_can_hard_delete_only_staging_versions(self) -> None:
        policy = _policy("api-staging.json")
        list_versions = next(
            statement for statement in policy["Statement"]
            if "s3:ListBucketVersions" in statement["Action"]
        )
        delete_versions = next(
            statement for statement in policy["Statement"]
            if "s3:DeleteObjectVersion" in statement["Action"]
        )
        self.assertEqual(list_versions["Resource"], ["arn:aws:s3:::voxpipe-staging-e2e"])
        self.assertEqual(list_versions["Condition"]["StringLike"]["s3:prefix"], ["staging/v1/*"])
        self.assertEqual(delete_versions["Resource"], ["arn:aws:s3:::voxpipe-staging-e2e/staging/v1/*"])
        self.assertNotIn("tenant/*", json.dumps(policy))
        actions = {
            action for statement in policy["Statement"] for action in statement["Action"]
        }
        self.assertIn("s3:DeleteObject", actions)

    def test_api_audio_read_identity_is_get_only_on_durable_tenant_prefix(self) -> None:
        policy = _policy("api-audio-readonly.json")
        self.assertEqual(len(policy["Statement"]), 1)
        statement = policy["Statement"][0]
        self.assertEqual(statement["Action"], ["s3:GetObject"])
        self.assertEqual(statement["Resource"], ["arn:aws:s3:::voxpipe-staging-e2e/tenant/*"])
        self.assertEqual(statement["Effect"], "Allow")

    def test_worker_version_permissions_are_limited_to_staging_and_tenant_prefixes(self) -> None:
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
        self.assertEqual(set(prefixes), {"staging/v1/*", "tenant/*"})
        resources = delete_versions["Resource"]
        self.assertEqual(len(resources), 2)
        self.assertTrue(
            all(
                resource.endswith("/staging/v1/*") or resource.endswith("/tenant/*")
                for resource in resources
            )
        )
        self.assertTrue(all("voxpipe-staging-e2e" in resource for resource in resources))


if __name__ == "__main__":
    unittest.main()
