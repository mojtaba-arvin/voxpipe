from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SpeechRuntimeDependencyWorkflowTests(unittest.TestCase):
    def test_alignment_runtime_runs_for_dependency_pull_requests(self):
        workflow = (ROOT / ".github/workflows/alignment-runtime.yml").read_text(encoding="utf-8")
        self.assertIn("  pull_request:", workflow)
        self.assertIn('"requirements-eval-align.txt"', workflow)
        self.assertIn("from packaging.requirements import Requirement", workflow)
        self.assertIn('requirement_path = Path("requirements-eval-align.txt")', workflow)
        self.assertNotIn('assert transformers.__version__ == "5.20.1"', workflow)
        self.assertNotIn('assert huggingface_hub.__version__ == "1.31.0"', workflow)

    def test_qwen_and_lid_dependency_checks_are_pr_scoped_and_secret_free(self):
        workflow = (
            ROOT / ".github/workflows/speech-runtime-dependency-check.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("  pull_request:", workflow)
        self.assertIn('"requirements-eval-asr.txt"', workflow)
        self.assertIn('"requirements-eval-lid.txt"', workflow)
        self.assertIn("AutoModelForMultimodalLM", workflow)
        self.assertIn("EncoderClassifier", workflow)
        self.assertIn("torch==2.15.0+cpu", workflow)
        self.assertNotIn("MDC_API_KEY", workflow)
        self.assertNotIn("secrets: inherit", workflow)
        self.assertNotIn("workflow_dispatch", workflow)
        self.assertNotIn("download and validate the complete publisher archive", workflow)


if __name__ == "__main__":
    unittest.main()
