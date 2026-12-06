from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _policy(name: str) -> dict:
    return json.loads((ROOT / "deploy" / "s3" / "policies" / name).read_text(encoding="utf-8"))


class S3RuntimePolicyTests(unittest.TestCase):
    def test_api_staging_identity_cannot_list_or_delete_historical_versions(self) -> None:
        policy = _policy("api-staging.json")
        actions = {
            action
            for statement in policy["Statement"]
            for action in statement["Action"]
        }
        self.assertNotIn("s3:ListBucketVersions", actions)
        self.assertNotIn("s3:DeleteObjectVersion", actions)
        self.assertIn("s3:DeleteObject", actions)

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
