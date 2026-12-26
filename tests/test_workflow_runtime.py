"""Worker runtime composition tests; no PostgreSQL or model is started."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from voxpipe.workflows.runtime import build_local_speech_worker


class WorkflowWorkerRuntimeTests(unittest.TestCase):
    def env(self):
        return {
            "VOXPIPE_WORKFLOW_DATABASE_DSN": "postgresql://unit-test",
            "VOXPIPE_WORKFLOW_TENANT_ID": "11111111-1111-4111-8111-111111111111",
            "VOXPIPE_OBJECT_STORE_ROOT": "/tmp/voxpipe-test-objects",
            "VOXPIPE_WORKFLOW_WORKER_ID": "22222222-2222-4222-8222-222222222222",
            "VOXPIPE_WORKFLOW_MAX_ACTIVE_PER_TENANT": "7",
        }

    @patch("voxpipe.workflows.runtime.build_speech_resilience_runtime")
    @patch("voxpipe.workflows.runtime.PostgresWorkflowWorker")
    @patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry")
    @patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler")
    @patch("voxpipe.workflows.runtime.FasterWhisperAdapter")
    @patch("voxpipe.workflows.runtime.build_object_store")
    @patch("voxpipe.workflows.runtime.PostgresIngestionRepository")
    @patch("voxpipe.workflows.runtime.PostgresWorkflowRepository")
    def test_composes_only_local_allowlisted_speech_handler(
        self, workflow_repo, asset_repo, object_store, adapter, handler, registry, worker, resilience_factory,
    ):
        env = self.env()
        env.update({
            "VOXPIPE_CIRCUIT_BREAKER_BACKEND": "postgres",
            "VOXPIPE_DATABASE_DSN": "postgresql://breaker-role@db/voxpipe",
        })
        guarded_port = object()
        resilience_factory.return_value = SimpleNamespace(speech_port=guarded_port, backend="postgres")
        object_store.return_value = (object(), "local")
        runtime = build_local_speech_worker(env)
        object_store.assert_called_once_with(
            env,
            local_root="/tmp/voxpipe-test-objects",
            local_root_env="VOXPIPE_OBJECT_STORE_ROOT",
            max_object_size_bytes=512 * 1024 * 1024,
        )
        workflow_repo.assert_called_once_with(
            "postgresql://unit-test", max_active_workflows_per_tenant=7,
        )
        asset_repo.assert_called_once_with("postgresql://unit-test")
        adapter.assert_called_once()
        self.assertTrue(adapter.call_args.kwargs["local_files_only"])
        self.assertEqual(adapter.call_args.kwargs["max_audio_bytes"], 512 * 1024 * 1024)
        resilience_factory.assert_called_once_with(adapter.return_value, environ=env)
        handler.assert_called_once()
        self.assertIs(handler.call_args.kwargs["adapter"], guarded_port)
        registry.assert_called_once()
        self.assertEqual(set(registry.call_args.args[0]), {"speech.transcribe"})
        worker.assert_called_once()
        self.assertEqual(runtime.tenant_id, "11111111-1111-4111-8111-111111111111")
        self.assertEqual(runtime.poll_interval_seconds, 1.0)
        self.assertEqual(runtime.scheduler_interval_seconds, 2.0)
        self.assertIsNotNone(runtime.scheduler)

    def test_active_workflow_admission_budget_is_validated(self):
        env = self.env()
        env["VOXPIPE_WORKFLOW_MAX_ACTIVE_PER_TENANT"] = "0"
        with self.assertRaisesRegex(ValueError, "must be between 1 and 100000"):
            build_local_speech_worker(env)

    def test_absolute_local_model_path_must_contain_all_pinned_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            model_path = Path(temporary) / "faster-whisper-tiny"
            model_path.mkdir()
            for name in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"):
                (model_path / name).write_bytes(b"fixture")
            env = self.env()
            env["VOXPIPE_STT_MODEL_NAME"] = str(model_path)
            with patch("voxpipe.workflows.runtime.build_object_store", return_value=(object(), "local")), \
                 patch("voxpipe.workflows.runtime.verify_local_model_directory", side_effect=[True, False]), \
                 patch("voxpipe.workflows.runtime.FasterWhisperAdapter"), \
                 patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler"), \
                 patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry"), \
                 patch("voxpipe.workflows.runtime.PostgresWorkflowWorker"):
                runtime = build_local_speech_worker(env)
                self.assertEqual(runtime.scheduler_interval_seconds, 2.0)
                (model_path / "model.bin").unlink()
                with self.assertRaisesRegex(ValueError, "cache is incomplete"):
                    build_local_speech_worker(env)


    def test_registers_structured_handler_only_with_complete_explicit_provider_config(self):
        env = self.env()
        env.update({
            "VOXPIPE_STRUCTURED_LLM_ENDPOINT": "http://host.docker.internal:11434/v1",
            "VOXPIPE_STRUCTURED_LLM_MODEL": "qwen2.5:3b",
            "VOXPIPE_STRUCTURED_LLM_MODEL_VERSION": "sha256:immutable",
            "VOXPIPE_STRUCTURED_LLM_TRUSTED_HTTP_HOSTS": "host.docker.internal",
        })
        with (
            patch("voxpipe.workflows.runtime.build_object_store", return_value=(object(), "local")),
            patch("voxpipe.workflows.runtime.FasterWhisperAdapter"),
            patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler"),
            patch("voxpipe.workflows.runtime.StructuredExtractionWorkflowHandler.from_environment", return_value=object()) as structured,
            patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry") as registry,
            patch("voxpipe.workflows.runtime.PostgresWorkflowWorker"),
        ):
            build_local_speech_worker(env)
        structured.assert_called_once()
        handlers = registry.call_args.args[0]
        self.assertEqual(set(handlers), {"speech.transcribe", "structured.extract"})

    def test_rejects_partial_structured_provider_configuration(self):
        env = self.env()
        env["VOXPIPE_STRUCTURED_LLM_ENDPOINT"] = "http://127.0.0.1:11434/v1"
        with (
            patch("voxpipe.workflows.runtime.build_object_store", return_value=(object(), "local")),
            patch("voxpipe.workflows.runtime.FasterWhisperAdapter"),
            patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler"),
            patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry"),
            patch("voxpipe.workflows.runtime.PostgresWorkflowWorker"),
        ):
            with self.assertRaisesRegex(ValueError, "must be configured together"):
                build_local_speech_worker(env)

    def test_health_heartbeat_is_written_atomically(self):
        with tempfile.TemporaryDirectory() as temporary:
            health_file = Path(temporary) / "worker.health"
            env = self.env()
            env["VOXPIPE_WORKFLOW_HEALTH_FILE"] = str(health_file)
            with patch("voxpipe.workflows.runtime.build_object_store", return_value=(object(), "local")), \
                 patch("voxpipe.workflows.runtime.FasterWhisperAdapter"), \
                 patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler"), \
                 patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry"), \
                 patch("voxpipe.workflows.runtime.PostgresWorkflowWorker"):
                runtime = build_local_speech_worker(env)
                runtime._write_health_heartbeat()
            self.assertTrue(health_file.is_file())
            self.assertGreater(float(health_file.read_text(encoding="utf-8").strip()), 0)
            self.assertFalse((Path(temporary) / "worker.health.tmp").exists())

    def test_requires_database_tenant_and_object_store_configuration(self):
        with self.assertRaisesRegex(ValueError, "VOXPIPE_WORKFLOW_DATABASE_DSN"):
            build_local_speech_worker({})
        env = self.env()
        del env["VOXPIPE_WORKFLOW_TENANT_ID"]
        with self.assertRaisesRegex(ValueError, "VOXPIPE_WORKFLOW_TENANT_ID"):
            build_local_speech_worker(env)
        env = self.env()
        del env["VOXPIPE_OBJECT_STORE_ROOT"]
        with self.assertRaisesRegex(ValueError, "VOXPIPE_OBJECT_STORE_ROOT"):
            build_local_speech_worker(env)

    def test_rejects_invalid_tenant_worker_and_bounds(self):
        env = self.env()
        env["VOXPIPE_WORKFLOW_TENANT_ID"] = "not-a-uuid"
        with self.assertRaisesRegex(ValueError, "must be a UUID"):
            build_local_speech_worker(env)
        env = self.env()
        env["VOXPIPE_WORKFLOW_SCAN_LIMIT"] = "1001"
        with self.assertRaisesRegex(ValueError, "between 1 and 1000"):
            build_local_speech_worker(env)
        env = self.env()
        env["VOXPIPE_WORKFLOW_POLL_INTERVAL_SECONDS"] = "nan"
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            build_local_speech_worker(env)

    def test_defaults_to_cpu_int8_local_model_without_network_downloads(self):
        env = self.env()
        env.pop("VOXPIPE_WORKFLOW_WORKER_ID")
        with patch("voxpipe.workflows.runtime.PostgresWorkflowRepository"), \
             patch("voxpipe.workflows.runtime.PostgresIngestionRepository"), \
             patch("voxpipe.workflows.runtime.build_object_store", return_value=(object(), "local")), \
             patch("voxpipe.workflows.runtime.FasterWhisperAdapter") as adapter, \
             patch("voxpipe.workflows.runtime.SpeechTranscriptionWorkflowHandler"), \
             patch("voxpipe.workflows.runtime.WorkflowHandlerRegistry"), \
             patch("voxpipe.workflows.runtime.PostgresWorkflowWorker"):
            build_local_speech_worker(env)
        self.assertEqual(adapter.call_args.kwargs["device"], "cpu")
        self.assertEqual(adapter.call_args.kwargs["compute_type"], "int8")
        self.assertTrue(adapter.call_args.kwargs["local_files_only"])
        self.assertEqual(len(adapter.call_args.kwargs), 6)


if __name__ == "__main__":
    unittest.main()
