from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError


ROOT = Path(__file__).resolve().parents[1]


class ComposeResetLoader(yaml.SafeLoader):
    pass


def _reset_compose_value(loader: ComposeResetLoader, node: yaml.Node) -> None:
    loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else loader.construct_sequence(node)
    return None


ComposeResetLoader.add_constructor("!reset", _reset_compose_value)


class OCIDistributionContractTests(unittest.TestCase):

    def test_workflow_worker_image_is_pinned_non_root_and_installs_only_local_stt(self) -> None:
        content = (ROOT / "Dockerfile.workflow-worker").read_text(encoding="utf-8")
        self.assertIn(
            "python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64",
            content,
        )
        self.assertIn("USER 10001:10001", content)
        self.assertIn("libgomp1", content)
        self.assertIn("-r requirements-postgres.txt -r requirements-stt.txt", content)
        self.assertIn("scripts/run_workflow_worker.py", content)
        self.assertIn("scripts/prepare_local_stt_model.py", content)
        self.assertNotIn("requirements-s3.txt", content)
        self.assertNotRegex(content, r"(?m)^COPY\s+.*(?:models|\.env|\.voxpipe)")

    def test_all_dockerfiles_pin_multiarch_base_image_digests(self) -> None:
        for name in ("Dockerfile.api", "Dockerfile.worker", "Dockerfile.retrieval", "Dockerfile.postgres"):
            with self.subTest(dockerfile=name):
                content = (ROOT / name).read_text(encoding="utf-8")
                base_refs = re.findall(r"(?m)^FROM(?:\s+--platform=\S+)?\s+(\S+)", content)
                self.assertTrue(base_refs)
                self.assertTrue(all(ref == "scratch" or re.search(r"@sha256:[0-9a-f]{64}$", ref) for ref in base_refs))
                if "scratch" in base_refs:
                    self.assertEqual(name, "Dockerfile.postgres")
                if name != "Dockerfile.postgres":
                    self.assertIn("USER 10001:10001", content)

    def test_runtime_images_enforce_fixed_debian_security_package_floors(self) -> None:
        api = (ROOT / "Dockerfile.api").read_text(encoding="utf-8")
        worker = (ROOT / "Dockerfile.worker").read_text(encoding="utf-8")
        postgres = (ROOT / "Dockerfile.postgres").read_text(encoding="utf-8")
        workflow_worker = (ROOT / "Dockerfile.workflow-worker").read_text(encoding="utf-8")

        self.assertIn("snapshot.debian.org/archive/debian-security/20261217T000000Z", api)
        self.assertIn("snapshot.debian.org/archive/debian-security/20261217T000000Z", worker)
        self.assertIn("snapshot.debian.org/archive/debian-security/20261217T000000Z", workflow_worker)
        inventory_script = (
            ROOT / "scripts/verify_debian_runtime_reproducibility.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("API/worker Debian main snapshot: 20261203T000000Z", inventory_script)
        self.assertIn("API/worker Debian security snapshot: 20261217T000000Z", inventory_script)
        self.assertEqual(
            postgres.count("snapshot.debian.org/archive/debian-security/20261217T000000Z"),
            4,
        )
        bookworm_util_packages = (
            "for package in libblkid1 libmount1 libsmartcols1 "
            "libuuid1 mount util-linux util-linux-extra"
        )
        for content in (api, worker):
            self.assertIn("for package in libc-bin libc6", content)
            self.assertIn("1:2.38.1-5+deb12u4", content)
            self.assertIn(bookworm_util_packages, content)
        self.assertIn("ge '2.36-9+deb12u15'", api)
        for content in (api, worker, workflow_worker):
            self.assertIn("1:4.13.1+dfsg1-0+deb12u1", content)
        self.assertIn("ge '2.38.1-5+deb12u4'", api)
        self.assertIn("ge '1.14.10-1~deb12u2'", worker)
        self.assertIn("ge '4.5.0-6+deb12u5'", worker)
        self.assertIn("for package in libc-bin libc-l10n libc6 locales", postgres)
        self.assertIn("ge '2.41-12+deb13u6'", postgres)
        self.assertIn("1:4.17.5-0+deb13u1", postgres)

    def test_fast_debian_runtime_contract_covers_all_images_and_shadow_floors(self) -> None:
        content = (ROOT / "scripts" / "validate_debian_runtime_contracts.py").read_text(encoding="utf-8")
        for dockerfile in ("Dockerfile.api", "Dockerfile.worker", "Dockerfile.workflow-worker", "Dockerfile.postgres"):
            self.assertIn(dockerfile, content)
        self.assertIn("1:4.13.1+dfsg1-0+deb12u1", content)
        self.assertIn("1:4.17.5-0+deb13u1", content)
        self.assertIn("20261217T000000Z", content)

    def test_api_builder_serializes_compilation_and_limits_gc_to_build_stage(self) -> None:
        content = (ROOT / "Dockerfile.api").read_text(encoding="utf-8")
        build_stage, runtime_stage = content.split("FROM debian:", 1)
        self.assertIn(
            'RUN GOGC=off GOMAXPROCS=1 CGO_ENABLED=0 go build -p 1 -trimpath',
            build_stage,
        )
        self.assertNotIn("GOGC=", runtime_stage)
        self.assertNotIn("GOMAXPROCS=", runtime_stage)

    def test_postgres_gosu_compatibility_uses_setpriv_without_go_build(self) -> None:
        content = (ROOT / "Dockerfile.postgres").read_text(encoding="utf-8")
        self.assertIn("AS ca-certificates", content)
        self.assertIn("AS postgres-base", content)
        self.assertIn("RUN set -eux; test -f /usr/local/bin/gosu; rm -f /usr/local/bin/gosu /usr/bin/gosu", content)
        self.assertIn("FROM scratch AS runtime", content)
        self.assertIn("COPY --from=postgres-base / /", content)
        self.assertIn('ENTRYPOINT ["docker-entrypoint.sh"]', content)
        self.assertIn('CMD ["postgres"]', content)
        self.assertIn("ENV LANG=en_US.utf8", content)
        self.assertIn("ENV PG_MAJOR=16", content)
        self.assertIn("ENV PG_VERSION=16.16-1.pgdg13+1", content)
        self.assertIn("ENV PGDATA=/var/lib/postgresql/data", content)
        self.assertIn('VOLUME ["/var/lib/postgresql/data"]', content)
        self.assertIn("EXPOSE 5432", content)
        self.assertIn("STOPSIGNAL SIGINT", content)
        self.assertIn("COPY --from=ca-certificates /etc/ssl/certs/ca-certificates.crt", content)
        self.assertNotIn("gosu-build", content)
        self.assertNotIn("go build", content)
        self.assertNotIn("COPY --from=gosu-build", content)
        self.assertIn("util-linux;", content)
        self.assertIn("gosu-compatible setpriv shim 1.0", content)
        self.assertIn('exec setpriv --reuid="$user" --regid="$group" --init-groups -- "$@"', content)
        self.assertIn('exec setpriv --reuid="$user" --regid="$group" --clear-groups -- "$@"', content)
        self.assertIn("command -v setpriv;", content)
        self.assertIn("gosu --version | grep -F 'setpriv';", content)
        self.assertIn("gosu nobody true;", content)
        self.assertIn("gosu nobody:65534 true;", content)
        self.assertIn("gosu 65534:65534 sh -c 'test \"$(id -G)\" = \"65534\"';", content)

    def test_postgres_pgbackrest_builder_serializes_native_compilation(self) -> None:
        content = (ROOT / "Dockerfile.postgres").read_text(encoding="utf-8")
        pgbackrest_stage = content.split("AS pgbackrest-build", 1)[1].split(
            "FROM pgvector/", 1
        )[0]
        self.assertIn("ninja -C /build/pgbackrest -j 1;", pgbackrest_stage)
        self.assertNotIn("ninja -C /build/pgbackrest;", pgbackrest_stage)
        self.assertIn(
            'test "$(git -C /src rev-parse HEAD)" = "$PG_BACKREST_COMMIT"',
            pgbackrest_stage,
        )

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

    def test_publisher_smokes_the_digest_based_compose_overlay_before_promotion(self) -> None:
        workflow = yaml.safe_load(
            (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        )
        steps = workflow["jobs"]["publish"]["steps"]
        smoke = next(
            step for step in steps
            if step.get("name") == "Smoke-test digest-based Compose deployment before version-tag promotion"
        )
        self.assertIn("steps.candidate-digests.outputs.api_digest", smoke["env"]["VOXPIPE_API_IMAGE"])
        self.assertIn("steps.candidate-digests.outputs.worker_digest", smoke["env"]["VOXPIPE_WORKER_IMAGE"])
        self.assertIn("steps.candidate-digests.outputs.postgres_digest", smoke["env"]["VOXPIPE_POSTGRES_IMAGE"])
        self.assertIn("compose.yaml -f compose.images.yaml", smoke["run"])
        self.assertIn("config --format json", smoke["run"])
        self.assertIn("up -d --wait --wait-timeout 180", smoke["run"])
        self.assertIn("/health/ready", smoke["run"])
        self.assertIn("down --volumes --remove-orphans", smoke["run"])
        self.assertLess(steps.index(smoke), next(
            index for index, step in enumerate(steps)
            if step.get("name") == "Promote scanned candidate indexes to immutable version and commit tags"
        ))

    def test_published_compose_overlay_removes_application_builds(self) -> None:
        base = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
        overlay = yaml.load((ROOT / "compose.images.yaml").read_text(encoding="utf-8"), Loader=ComposeResetLoader)
        for service, variable in (
            ("bootstrap", "VOXPIPE_WORKER_IMAGE"),
            ("api", "VOXPIPE_API_IMAGE"),
            ("worker", "VOXPIPE_WORKER_IMAGE"),
            ("postgres", "VOXPIPE_POSTGRES_IMAGE"),
        ):
            with self.subTest(service=service):
                self.assertIsNotNone(base["services"][service]["build"])
                self.assertIsNone(overlay["services"][service]["build"])
                self.assertIn("build: !reset null", (ROOT / "compose.images.yaml").read_text(encoding="utf-8"))
                self.assertIn(variable, overlay["services"][service]["image"])
                self.assertIn("@sha256", overlay["services"][service]["image"])
                self.assertEqual(overlay["services"][service]["pull_policy"], "always")
        self.assertIn("@sha256:", overlay["services"]["postgres"]["image"])
        self.assertIsNotNone(base["services"]["postgres"]["build"])
        self.assertIn("@sha256:", base["services"]["storage-init"]["image"])
        retrieval = overlay["services"]["retrieval"]
        self.assertEqual(retrieval["profiles"], ["retrieval-local-build"])
        self.assertIn("build", base["services"]["retrieval"])


    def test_local_speech_workflow_is_opt_in_and_uses_verified_model_volume(self) -> None:
        compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
        services = compose["services"]
        model_init = services["workflow-model-init"]
        worker = services["workflow-worker"]
        self.assertEqual(model_init["profiles"], ["speech"])
        self.assertEqual(worker["profiles"], ["speech"])
        self.assertEqual(model_init["entrypoint"], ["python", "scripts/prepare_local_stt_model.py"])
        self.assertIn("models_data:/models", model_init["volumes"])
        self.assertIn("objects_data:/var/lib/voxpipe/objects:ro", worker["volumes"])
        self.assertIn("models_data:/models:ro", worker["volumes"])
        self.assertEqual(worker["environment"]["VOXPIPE_STT_MODEL_NAME"], "/models/faster-whisper-tiny")
        self.assertEqual(worker["environment"]["VOXPIPE_STT_DEVICE"], "cpu")
        self.assertEqual(worker["environment"]["VOXPIPE_STT_COMPUTE_TYPE"], "int8")
        self.assertEqual(
            worker["depends_on"]["workflow-model-init"]["condition"],
            "service_completed_successfully",
        )
        self.assertEqual(services["workflow-model-init"]["networks"], ["model-download"])
        self.assertEqual(worker["networks"], ["workflow-private"])
        self.assertEqual(compose["networks"]["model-download"]["driver"], "bridge")
        self.assertTrue(compose["networks"]["workflow-private"]["internal"])
        self.assertEqual(services["postgres"]["networks"], ["default", "workflow-private"])

    def test_oci_publish_workflow_is_gated_by_successful_release_candidate(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        self.assertIn('workflows: ["Release candidate artifacts"]', workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn("github.event.workflow_run.event == 'push'", workflow)
        self.assertIn(r"^v[0-9]+\.[0-9]+\.[0-9]+$", workflow)
        self.assertIn("git merge-base --is-ancestor", workflow)
        self.assertIn("ref: main", workflow)
        self.assertLess(workflow.index("git merge-base --is-ancestor"), workflow.index("git checkout --detach"))
        self.assertIn("OCI_TAG_RULESET_CONFIRMED", workflow)
        self.assertIn("Create the Protected semantic version tags ruleset", workflow)
        self.assertIn("Refusing to move immutable image tag", workflow)
        self.assertIn("promote_tag", workflow)
        self.assertIn("gh release upload", workflow)
        self.assertIn("--clobber", workflow)
        self.assertIn("--verify-tag", workflow)
        self.assertNotIn(":latest", workflow)

    def test_oci_scan_and_attestation_precede_version_promotion(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        first_build = workflow.index("docker/build-push-action@")
        first_scan = workflow.index("trivy image --platform")
        first_attest = workflow.index("actions/attest-build-provenance@")
        promotion = workflow.index("docker buildx imagetools create --tag")
        release = workflow.index("gh release create")
        self.assertLess(first_build, first_scan)
        self.assertLess(first_scan, first_attest)
        self.assertLess(first_attest, promotion)
        self.assertLess(promotion, release)
        self.assertEqual(workflow.count("trivy image --platform"), 8)
        self.assertIn("aquasecurity/setup-trivy@", workflow)
        self.assertEqual(workflow.count("--platform linux/amd64"), 4)
        self.assertEqual(workflow.count("--platform linux/arm64"), 4)
        self.assertEqual(workflow.count("docker/build-push-action@"), 3)
        self.assertEqual(workflow.count("actions/attest-build-provenance@"), 3)

    def test_oci_publisher_manual_retry_is_bound_to_exact_successful_candidate(self) -> None:
        workflow_text = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        workflow = yaml.safe_load(workflow_text)
        triggers = workflow.get("on", workflow.get(True, {}))
        self.assertIn("workflow_dispatch", triggers)
        inputs = triggers["workflow_dispatch"]["inputs"]
        self.assertEqual(
            set(inputs),
            {"release_tag", "source_sha", "release_candidate_run_id", "oci_candidate_run_id", "gateway_request_id"},
        )
        self.assertTrue(all(value["required"] for value in inputs.values()))
        self.assertIn("github.ref == 'refs/heads/main'", workflow_text)
        self.assertIn("run-name: Publish OCI images ${{ inputs.gateway_request_id }} ${{ github.event.workflow_run.id }}", workflow_text)
        self.assertIn('gh api "repos/$GITHUB_REPOSITORY/actions/runs/$RELEASE_CANDIDATE_RUN_ID"', workflow_text)
        self.assertIn('.event == "push"', workflow_text)
        self.assertIn('.conclusion == "success"', workflow_text)
        self.assertIn(".head_branch == $tag", workflow_text)
        self.assertIn(".head_sha == $sha", workflow_text)
        self.assertIn('.path == ".github/workflows/release-candidate.yml"', workflow_text)

    def test_oci_manual_retry_reuses_original_attested_digests_without_rebuilding(self) -> None:
        workflow_text = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        workflow = yaml.safe_load(workflow_text)
        steps = workflow["jobs"]["publish"]["steps"]
        step_by_name = {step["name"]: step for step in steps}
        for name in (
            "Build and push API candidate index (not yet a release tag)",
            "Build and push worker candidate index (S3-capable, not yet a release tag)",
            "Build and push patched PostgreSQL/pgvector candidate index",
            "Attest API image provenance in GHCR",
            "Attest worker image provenance in GHCR",
            "Attest PostgreSQL image provenance in GHCR",
        ):
            self.assertEqual(step_by_name[name]["if"], "${{ !inputs.oci_candidate_run_id }}")
        self.assertIn('gh run view "$REUSE_OCI_CANDIDATE_RUN_ID" --repo "$GITHUB_REPOSITORY" --log', workflow_text)
        self.assertIn('.event == "workflow_run"', workflow_text)
        self.assertIn('.head_sha == $sha', workflow_text)
        self.assertIn('.path == ".github/workflows/publish-oci.yml"', workflow_text)
        self.assertIn("RELEASE_TAG: $RELEASE_TAG", workflow_text)
        self.assertIn('gh api "repos/$GITHUB_REPOSITORY/actions/runs/$RELEASE_CANDIDATE_RUN_ID"', workflow_text)
        self.assertIn("api-attest.attest", workflow_text)
        self.assertIn("worker-attest.attest", workflow_text)
        self.assertIn("postgres-attest.attest", workflow_text)
        self.assertIn('--source-digest "$SOURCE_SHA"', workflow_text)
        self.assertIn('--signer-workflow "$signer_workflow"', workflow_text)
        step_names = [step["name"] for step in steps]
        self.assertLess(
            step_names.index("Verify GHCR provenance attestations before promotion"),
            step_names.index("Promote scanned candidate indexes to immutable version and commit tags"),
        )
        self.assertIn("steps.candidate-digests.outputs.api_digest", workflow_text)
        self.assertIn("steps.candidate-digests.outputs.api_attestation_url", workflow_text)

    def test_oci_digest_readback_is_safe_and_bounded(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        self.assertIn('output="$(docker buildx imagetools inspect "$ref" 2>&1)"', workflow)
        self.assertIn("manifest unknown|404|not found", workflow)
        self.assertIn(
            "awk '/^Digest:/ && !digest {digest=$2} END {if (digest != \"\") print digest}'",
            workflow,
        )
        self.assertIn("for attempt in 1 2 3 4 5 6; do", workflow)
        self.assertIn("sleep 2", workflow)
        self.assertIn('actual="$(image_digest_retry "$ref")"', workflow)
        self.assertNotIn("awk '/^Digest:/ {print $2; exit}'", workflow)
        self.assertIn("printf '%s\\n' \"$digest\"", workflow)
        self.assertNotIn("printf '%s\\\\n' \"$digest\"", workflow)

    def test_all_external_actions_are_full_commit_pinned(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        refs = re.findall(r"(?m)^\s+uses:\s+([^\s]+)", workflow)
        self.assertGreaterEqual(len(refs), 8)
        for ref in refs:
            with self.subTest(action=ref):
                self.assertRegex(ref, r"^[^@]+@[0-9a-f]{40}$")

    def test_oci_release_manifest_schema_is_valid_and_retrieval_is_explicitly_unpublished(self) -> None:
        schema = json.loads(
            (ROOT / "schemas" / "oci-release-manifest.schema.json").read_text(encoding="utf-8")
        )
        Draft202012Validator.check_schema(schema)
        manifest = {
            "schema": "voxpipe-oci-release-v1",
            "release": {
                "version": "v1.2.3",
                "commit": "a" * 40,
                "release_candidate_run_id": "123456",
                "release_candidate_run_url": "https://github.com/mojtaba-arvin/voxpipe/actions/runs/123456",
            },
            "platforms": ["linux/amd64", "linux/arm64"],
            "images": {
                "api": {
                    "name": "ghcr.io/mojtaba-arvin/voxpipe-api",
                    "version_tag": "ghcr.io/mojtaba-arvin/voxpipe-api:v1.2.3",
                    "commit_tag": "ghcr.io/mojtaba-arvin/voxpipe-api:sha-" + "a" * 40,
                    "digest": "sha256:" + "b" * 64,
                    "sbom": "voxpipe-api.sbom.cdx.json",
                    "provenance_attestation": "https://github.com/mojtaba-arvin/voxpipe/attestations/1",
                },
                "worker": {
                    "name": "ghcr.io/mojtaba-arvin/voxpipe-worker",
                    "version_tag": "ghcr.io/mojtaba-arvin/voxpipe-worker:v1.2.3",
                    "commit_tag": "ghcr.io/mojtaba-arvin/voxpipe-worker:sha-" + "a" * 40,
                    "digest": "sha256:" + "c" * 64,
                    "sbom": "voxpipe-worker.sbom.cdx.json",
                    "provenance_attestation": "https://github.com/mojtaba-arvin/voxpipe/attestations/2",
                },
                "postgres": {
                    "name": "ghcr.io/mojtaba-arvin/voxpipe-postgres",
                    "version_tag": "ghcr.io/mojtaba-arvin/voxpipe-postgres:v1.2.3",
                    "commit_tag": "ghcr.io/mojtaba-arvin/voxpipe-postgres:sha-" + "a" * 40,
                    "digest": "sha256:" + "d" * 64,
                    "sbom": "voxpipe-postgres.sbom.cdx.json",
                    "provenance_attestation": "https://github.com/mojtaba-arvin/voxpipe/attestations/3",
                },
            },
            "retrieval": {
                "published": False,
                "reason": "Not yet multi-architecture accepted.",
            },
            "security": {
                "trivy_fixable_high_critical_scan": "passed",
                "buildkit_sbom_attestation": True,
                "buildkit_provenance": True,
                "github_provenance_attestation": True,
                "non_root_uid_gid": "10001:10001",
            },
            "base_images": {
                "api_builder": "golang:1.27.5-bookworm@sha256:d4287285014a0f2664e06158c254c19ac707abbdc2120e66cf6a5b6b6d29ed8f",
                "api_runtime": "debian:bookworm-slim@sha256:88200866dfff7ea7f5cbcb6ec7c8a701889efe6fe859fe64d6990e4b07ea4171",
                "worker_runtime": "python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64",
                "postgres_ca_certificates": "golang:1.27.5-bookworm@sha256:d4287285014a0f2664e06158c254c19ac707abbdc2120e66cf6a5b6b6d29ed8f",
                "postgres_runtime": "pgvector/pgvector:0.8.7-pg16-trixie@sha256:c28c0b700f3f1b5eec14082b31ad6e7c8a566d14386323609c615315e7c0ffc8",
            },
            "compose_infrastructure": {
                "postgres": "ghcr.io/mojtaba-arvin/voxpipe-postgres@sha256:" + "e" * 64,
                "storage_init": "busybox:1.37@sha256:bdf57e528e45e4433820e045b29b4597825a1c9e38353532d90a01445013f82e",
            },
        }
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(manifest)
        manifest["retrieval"]["published"] = True
        with self.assertRaises(ValidationError):
            Draft202012Validator(schema).validate(manifest)

    def test_worker_s3_support_is_built_without_baking_credentials(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "publish-oci.yml").read_text(encoding="utf-8")
        worker_section = workflow.split("Build and push worker candidate index", 1)[1].split(
            "Scan API candidate", 1
        )[0]
        self.assertIn("VOXPIPE_INSTALL_S3=1", worker_section)
        self.assertNotIn("VOXPIPE_S3_SECRET_ACCESS_KEY:", worker_section)
        self.assertIn("retrieval: {published: false", workflow)


    def test_worker_storage_policy_can_hard_delete_versioned_objects(self) -> None:
        policy = json.loads(
            (ROOT / "deploy" / "s3" / "policies" / "worker-storage.json").read_text(encoding="utf-8")
        )
        statements = policy["Statement"]
        bucket_actions = {
            action
            for statement in statements
            if statement.get("Resource") == ["arn:aws:s3:::voxpipe-staging-e2e"]
            for action in statement["Action"]
        }
        object_actions = {
            action
            for statement in statements
            if any(resource.endswith("/staging/v1/*") or resource.endswith("/tenant/*")
                   for resource in statement.get("Resource", []))
            for action in statement["Action"]
        }
        self.assertIn("s3:ListBucketVersions", bucket_actions)
        self.assertIn("s3:DeleteObjectVersion", object_actions)
        bucket_statements = [
            statement for statement in statements
            if "s3:ListBucketVersions" in statement.get("Action", [])
        ]
        self.assertEqual(len(bucket_statements), 1)
        self.assertEqual(
            bucket_statements[0].get("Condition"),
            {"StringLike": {"s3:prefix": ["staging/v1/*", "tenant/*"]}},
        )
        self.assertNotIn("s3:DeleteBucket", bucket_actions | object_actions)


if __name__ == "__main__":
    unittest.main()
