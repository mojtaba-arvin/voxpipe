"""Regression tests for targeted GitHub Actions path routing."""

import unittest

from scripts.classify_ci_paths import (
    classify_runtime_paths,
    classify_validate_paths,
)


class CIPathClassificationTests(unittest.TestCase):
    def test_docs_only_change_skips_all_expensive_validation(self):
        validate = classify_validate_paths(["docs/operations/ci-routing.md"])
        runtime = classify_runtime_paths(["docs/operations/ci-routing.md"])
        self.assertFalse(any(validate.values()))
        self.assertFalse(any(runtime.values()))

    def test_lid_only_change_does_not_run_s3_integration(self):
        validate = classify_validate_paths(["src/voxpipe/speech/language_id.py"])
        runtime = classify_runtime_paths(["src/voxpipe/speech/language_id.py"])
        self.assertTrue(validate["python"])
        self.assertFalse(validate["go"])
        self.assertFalse(validate["postgres"])
        self.assertTrue(runtime["quickstart"])
        self.assertFalse(runtime["s3"])

    def test_retrieval_benchmark_manifest_selects_python_validation(self):
        validate = classify_validate_paths(["benchmarks/retrieval/manifest.json"])
        self.assertTrue(validate["python"])
        self.assertFalse(validate["go"])
        self.assertFalse(validate["postgres"])

    def test_openapi_contract_change_selects_go_integration(self):
        validate = classify_validate_paths(["contracts/openapi/ingestion.v1.yaml"])
        self.assertTrue(validate["python"])
        self.assertTrue(validate["go"])
        self.assertFalse(validate["postgres"])

    def test_optional_retrieval_dependency_change_selects_only_retrieval_runtime(self):
        runtime = classify_runtime_paths(["requirements-embedding.txt"])
        self.assertTrue(runtime["retrieval"])
        self.assertFalse(runtime["quickstart"])
        self.assertFalse(runtime["s3"])

    def test_api_builder_change_runs_quickstart_and_image_reproducibility_without_s3(self):
        runtime = classify_runtime_paths(["Dockerfile.api"])
        self.assertTrue(runtime["quickstart"])
        self.assertFalse(runtime["s3"])
        self.assertTrue(runtime["images"])

    def test_postgres_image_change_selects_quickstart_and_image_reproducibility(self):
        runtime = classify_runtime_paths(["Dockerfile.postgres"])
        self.assertTrue(runtime["quickstart"])
        self.assertFalse(runtime["s3"])
        self.assertTrue(runtime["images"])

    def test_worker_image_change_selects_s3_integration(self):
        runtime = classify_runtime_paths(["Dockerfile.worker"])
        self.assertTrue(runtime["quickstart"])
        self.assertTrue(runtime["s3"])
        self.assertTrue(runtime["images"])

    def test_webhook_worker_image_selects_quickstart_and_image_validation(self):
        runtime = classify_runtime_paths(["Dockerfile.webhook-worker"])
        self.assertTrue(runtime["quickstart"])
        self.assertFalse(runtime["s3"])
        self.assertTrue(runtime["images"])

    def test_s3_storage_change_selects_s3_integration(self):
        runtime = classify_runtime_paths(["src/voxpipe/storage/s3.py"])
        self.assertTrue(runtime["quickstart"])
        self.assertTrue(runtime["s3"])
        self.assertFalse(runtime["images"])

    def test_api_authorization_change_does_not_run_full_s3_deployment_audit(self):
        runtime = classify_runtime_paths(["internal/httpapi/erasure.go"])
        self.assertTrue(runtime["quickstart"])
        self.assertFalse(runtime["s3"])

    def test_s3_staging_handler_change_selects_full_s3_deployment_audit(self):
        runtime = classify_runtime_paths(["internal/httpapi/s3_staging.go"])
        self.assertTrue(runtime["quickstart"])
        self.assertTrue(runtime["s3"])

    def test_workflow_only_change_uses_workflow_lint_not_go_integration(self):
        validate = classify_validate_paths([".github/workflows/validate.yml"])
        self.assertTrue(validate["workflows"])
        self.assertFalse(validate["go"])
        self.assertFalse(validate["python"])

    def test_backup_restore_script_does_not_run_go_integration(self):
        validate = classify_validate_paths(["scripts/verify_postgres_backup_restore.py"])
        self.assertTrue(validate["python"])
        self.assertTrue(validate["postgres"])
        self.assertFalse(validate["go"])

    def test_pgbackrest_profile_selects_postgres_and_python_validation(self):
        validate = classify_validate_paths([
            "Dockerfile.postgres",
            "compose.backup.yaml",
            "deploy/backup/pgbackrest.conf",
            "scripts/verify_pgbackrest_pitr.py",
        ])
        self.assertTrue(validate["python"])
        self.assertTrue(validate["postgres"])
        self.assertFalse(validate["go"])

    def test_telemetry_test_selects_only_python_and_telemetry_areas(self):
        validate = classify_validate_paths(["tests/test_speech_telemetry_runtime.py"])
        self.assertTrue(validate["python"])
        self.assertTrue(validate["observability"])
        self.assertTrue(validate["telemetry"])
        self.assertFalse(validate["postgres"])


if __name__ == "__main__":
    unittest.main()
