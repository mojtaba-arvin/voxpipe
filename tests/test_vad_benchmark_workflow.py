import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class VADBenchmarkWorkflowTests(unittest.TestCase):
    def test_fleurs_vad_benchmark_pins_torchscript_compatible_cpu_runtime(self):
        workflow = (ROOT / ".github" / "workflows" / "fleurs-vad-benchmark.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("torch==2.15.0+cpu torchaudio==2.11.1+cpu", workflow)
        self.assertIn("Verify TorchScript VAD compatibility", workflow)
        self.assertIn("  pull_request:", workflow)
        self.assertIn('callable(getattr(torch.jit, "load", None))', workflow)
        self.assertIn("torch.jit.load is available", workflow)


if __name__ == "__main__":
    unittest.main()
