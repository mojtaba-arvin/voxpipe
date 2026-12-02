from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


class OCIDistributionContractTests(unittest.TestCase):
    def test_all_dockerfiles_pin_multiarch_base_image_digests(self) -> None:
        for name in ("Dockerfile.api", "Dockerfile.worker", "Dockerfile.retrieval"):
            with self.subTest(dockerfile=name):
                content = (ROOT / name).read_text(encoding="utf-8")
                base_refs = re.findall(r"(?m)^FROM\s+(\S+)", content)
                self.assertTrue(base_refs)
                self.assertTrue(all(re.search(r"@sha256:[0-9a-f]{64}$", ref) for ref in base_refs))
                self.assertIn("USER 10001:10001", content)

    def test_api_healthcheck_is_preserved_and_no_model_weights_are_copied(self) -> None:
        api = (ROOT / "Dockerfile.api").read_text(encoding="utf-8")
        self.assertIn("HEALTHCHECK", api)
        self.assertIn("/usr/local/bin/voxpipe-api", api)
        self.assertIn("healthcheck", api)
        for name in ("Dockerfile.api", "Dockerfile.worker", "Dockerfile.retrieval"):
            content = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotRegex(content, r"(?m)^COPY\s+.*(?:models|\.env|\.voxpipe)")
            self.assertNotIn("ARG API_TOKEN", content)

    def test_dockerignore_excludes_secrets_and_local_customer_data(self) -> None:
        ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for pattern in (".env", ".env.*", ".voxpipe", "models", "data", "datasets",
                        "eval/artifacts", "*.wav", "*.mp3", "*.flac", "*.jsonl"):
            self.assertIn(pattern, ignored)

    def test_published_compose_overlay_removes_application_builds(self) -> None:
        base = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
        overlay = yaml.safe_load((ROOT / "compose.images.yaml").read_text(encoding="utf-8"))
        for service, variable in (
            ("bootstrap", "VOXPIPE_WORKER_IMAGE"),
            ("api", "VOXPIPE_API_IMAGE"),
            ("worker", "VOXPIPE_WORKER_IMAGE"),
        ):
            with self.subTest(service=service):
                self.assertIsNotNone(base["services"][service]["build"])
                self.assertIsNone(overlay["services"][service]["build"])
                self.assertIn(variable, overlay["services"][service]["image"])
                self.assertIn("@sha256", overlay["services"][service]["image"])
                self.assertEqual(overlay["services"][service]["pull_policy"], "always")
        retrieval = overlay["services"]["retrieval"]
        self.assertEqual(retrieval["profiles"], ["retrieval-local-build"])
        self.assertIn("build", base["services"]["retrieval"])

    def test_oci_publish_workflow_is_gated_by_successful_release_candidate(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        self.assertIn('workflows: ["Release candidate artifacts"]', workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn("github.event.workflow_run.event == 'push'", workflow)
        self.assertIn(r"^v[0-9]+\.[0-9]+\.[0-9]+$", workflow)
        self.assertIn("git merge-base --is-ancestor", workflow)
        self.assertIn("Refusing to overwrite immutable image tag", workflow)
        self.assertNotIn(":latest", workflow)

    def test_oci_scan_and_attestation_precede_version_promotion(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        first_build = workflow.index("docker/build-push-action@")
        first_scan = workflow.index("aquasecurity/trivy-action@")
        first_attest = workflow.index("actions/attest-build-provenance@")
        promotion = workflow.index("docker buildx imagetools create --tag")
        release = workflow.index("gh release create")
        self.assertLess(first_build, first_scan)
        self.assertLess(first_scan, first_attest)
        self.assertLess(first_attest, promotion)
        self.assertLess(promotion, release)
        self.assertEqual(workflow.count("trivy-flags: --platform"), 4)
        self.assertEqual(workflow.count("docker/build-push-action@"), 2)
        self.assertEqual(workflow.count("actions/attest-build-provenance@"), 2)

    def test_all_external_actions_are_full_commit_pinned(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        refs = re.findall(r"(?m)^\s+uses:\s+([^\s]+)", workflow)
        self.assertGreaterEqual(len(refs), 8)
        for ref in refs:
            with self.subTest(action=ref):
                self.assertRegex(ref, r"^[^@]+@[0-9a-f]{40}$")

    def test_worker_s3_support_is_built_without_baking_credentials(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        worker_section = workflow.split("Build and push worker candidate index", 1)[1].split(
            "Scan API candidate", 1
        )[0]
        self.assertIn("VOXPIPE_INSTALL_S3=1", worker_section)
        self.assertNotIn("VOXPIPE_S3_SECRET_ACCESS_KEY:", worker_section)
        self.assertIn("retrieval: {published: false", workflow)


if __name__ == "__main__":
    unittest.main()
