import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class DependencySecurityPolicyTests(unittest.TestCase):
    def test_go_toolchain_and_direct_dependencies_meet_vulnerability_fixes(self):
        go_mod = (ROOT / "go.mod").read_text(encoding="utf-8")
        self.assertIn("toolchain go1.27.5", go_mod)
        self.assertIn("github.com/jackc/pgx/v5 v5.14.0", go_mod)
        self.assertIn("golang.org/x/text v0.41.0", go_mod)
        self.assertNotIn("github.com/jackc/pgx/v5 v5.7.2", go_mod)
        self.assertNotIn("golang.org/x/text v0.21.0", go_mod)
        go_sum = (ROOT / "go.sum").read_text(encoding="utf-8")
        self.assertIn("github.com/stretchr/testify v1.12.1 h1:", go_sum)
        self.assertNotIn("github.com/stretchr/testify v1.8.1 h1:", go_sum)

    def test_python_benchmark_and_optional_speech_sets_exclude_vulnerable_floors(self):
        for path in ("requirements-benchmark.txt", "requirements-vad.txt", "requirements-lid.txt"):
            requirements = (ROOT / path).read_text(encoding="utf-8")
            self.assertRegex(requirements, r"(?m)^datasets>=5\.0\.1,<6$")
            self.assertRegex(requirements, r"(?m)^fsspec>=2026\.9\.0,<2027$")
            if path in ("requirements-benchmark.txt", "requirements-lid.txt"):
                self.assertRegex(requirements, r"(?m)^huggingface_hub>=2\.8\.0,<3$")

    def test_huggingface_hub_280_is_pinned_across_all_six_requirement_sets(self):
        expected = {
            "requirements-benchmark.txt": r"(?m)^huggingface_hub>=2\.8\.0,<3$",
            "requirements-eval-align.txt": r"(?m)^huggingface_hub==2\.8\.0$",
            "requirements-eval-asr-audit.txt": r"(?m)^huggingface_hub==2\.8\.0$",
            "requirements-eval-asr.txt": r"(?m)^huggingface_hub==2\.8\.0$",
            "requirements-lid-benchmark.txt": r"(?m)^huggingface-hub==2\.8\.0$",
            "requirements-lid.txt": r"(?m)^huggingface_hub>=2\.8\.0,<3$",
        }
        for path, pattern in expected.items():
            with self.subTest(path=path):
                requirements = (ROOT / path).read_text(encoding="utf-8")
                self.assertRegex(requirements, pattern)

    def test_evaluation_sets_share_current_jsonschema_and_soundfile_pins(self):
        for path in (
            "requirements-eval-asr.txt",
            "requirements-eval-asr-audit.txt",
            "requirements-eval-tts.txt",
        ):
            with self.subTest(path=path):
                requirements = (ROOT / path).read_text(encoding="utf-8")
                self.assertRegex(requirements, r"(?m)^jsonschema==4\\.26\\.0$")
                self.assertNotRegex(requirements, r"(?m)^jsonschema==4\\.25\\.1$")

        tts_requirements = (ROOT / "requirements-eval-tts.txt").read_text(encoding="utf-8")
        self.assertRegex(tts_requirements, r"(?m)^soundfile==0\\.14\\.0$")
        self.assertNotRegex(tts_requirements, r"(?m)^soundfile==0\\.13\\.1$")

    def test_huggingface_hub_update_preserves_torch_215_runtime_pins(self):
        for path in (
            "requirements-eval-align.txt",
            "requirements-eval-asr-audit.txt",
            "requirements-lid-benchmark.txt",
        ):
            with self.subTest(path=path):
                requirements = (ROOT / path).read_text(encoding="utf-8")
                self.assertRegex(requirements, r"(?m)^torch==2\.15\.0$")
                self.assertNotRegex(requirements, r"(?m)^torch==2\.16\.0$")
        alignment = (ROOT / "requirements-eval-align.txt").read_text(encoding="utf-8")
        self.assertRegex(alignment, r"(?m)^torchaudio==2\.11\.1$")

    def test_dependabot_excludes_torch_from_automatic_version_updates(self):
        dependabot = yaml.safe_load(
            (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        )
        pip_update = next(
            update for update in dependabot["updates"]
            if update["package-ecosystem"] == "pip"
        )
        torch_ignore = next(
            item for item in pip_update["ignore"]
            if item["dependency-name"] == "torch"
        )
        self.assertCountEqual(
            torch_ignore["update-types"],
            [
                "version-update:semver-major",
                "version-update:semver-minor",
                "version-update:semver-patch",
            ],
        )

    def test_asr_evaluation_does_not_pin_unused_pillow(self):
        for path in ("requirements-eval-asr.txt", "requirements-eval-asr-audit.txt"):
            requirements = (ROOT / path).read_text(encoding="utf-8")
            self.assertNotRegex(requirements, r"(?im)^Pillow(?:[<=>!~].*)?$")
        for path in ("eval/issue47/qwen_transcription.py", "eval/issue47/persian_alignment.py"):
            source = (ROOT / path).read_text(encoding="utf-8")
            self.assertNotRegex(source, r"(?m)^\s*(?:from|import)\s+PIL(?:\.|\s|$)")

    def test_speech_runtime_contract_rejects_transitive_pillow_and_runs_on_main(self):
        workflow = (ROOT / ".github/workflows/speech-runtime-dependency-check.yml").read_text(encoding="utf-8")
        self.assertRegex(workflow, r"(?m)^  push:$")
        self.assertIn('"requirements-eval-asr.txt"', workflow)
        self.assertIn('version("Pillow")', workflow)
        self.assertIn('find_spec("PIL")', workflow)
        self.assertIn("pillow_version is None", workflow)
        self.assertIn("github.event_name == 'pull_request'", workflow)

    def test_all_go_ci_jobs_use_the_patched_toolchain(self):
        for path in (
            ".github/workflows/validate.yml",
            ".github/workflows/dependency-audit.yml",
        ):
            workflow = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("go-version: '1.27.5'", workflow)

    def test_govulncheck_is_pinned_to_a_go_1_27_compatible_upstream_revision(self):
        workflow = (ROOT / ".github/workflows/dependency-audit.yml").read_text(encoding="utf-8")
        self.assertIn("govulncheck@039e9e7ff8de846d324f0c5d818718b35cb10194", workflow)
        self.assertNotIn("govulncheck@v1.1.4", workflow)


if __name__ == "__main__":
    unittest.main()
