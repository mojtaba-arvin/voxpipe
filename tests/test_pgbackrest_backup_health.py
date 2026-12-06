from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pgbackrest_backup_health.sh"


class PgBackRestBackupHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.state = self.root / "state"
        self.bin.mkdir()
        self.state.mkdir()
        self.info_path = self.root / "pgbackrest-info.json"
        self.pgbackrest_log = self.root / "pgbackrest.log"

        pgbackrest = self.bin / "pgbackrest"
        pgbackrest.write_text(
            "#!/bin/sh\n"
            'if [ "${TEST_PGBACKREST_FAIL:-0}" = "1" ]; then exit 1; fi\n'
            'printf "%s\\n" "$*" >> "$TEST_PGBACKREST_LOG"\n'
            'cat "$TEST_PGBACKREST_INFO"\n',
            encoding="utf-8",
        )
        pgbackrest.chmod(0o755)

        psql = self.bin / "psql"
        psql.write_text(
            "#!/bin/sh\n"
            'if [ "${TEST_PSQL_FAIL:-0}" = "1" ]; then exit 1; fi\n'
            'printf "%s\\n" "$TEST_ARCHIVER_ROW"\n',
            encoding="utf-8",
        )
        psql.chmod(0o755)

        df = self.bin / "df"
        df.write_text(
            "#!/bin/sh\n"
            'if [ "${TEST_DF_FAIL:-0}" = "1" ]; then exit 1; fi\n'
            'printf "%s\\n" "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
            'printf "mock 100000 85000 %s 85%% /var/lib/pgbackrest\\n" "$TEST_DF_FREE_KB"\n',
            encoding="utf-8",
        )
        df.chmod(0o755)

        self.now = int(time.time())
        self.stats_reset = self.now - 86400
        self.env = os.environ.copy()
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + self.env.get("PATH", ""),
            "TEST_PGBACKREST_INFO": str(self.info_path),
            "TEST_PGBACKREST_LOG": str(self.pgbackrest_log),
            "TEST_ARCHIVER_ROW": self.archiver_row(),
            "TEST_DF_FREE_KB": "50000",
            "VOXPIPE_BACKUP_STATE_DIR": str(self.state),
            "VOXPIPE_BACKUP_REPO_TYPE": "posix",
            "VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS": "604800",
            "VOXPIPE_BACKUP_FULL_GRACE_SECONDS": "86400",
            "VOXPIPE_BACKUP_WAL_MAX_AGE_SECONDS": "180",
            "VOXPIPE_BACKUP_REPO_WARN_FREE_PERCENT": "20",
            "VOXPIPE_BACKUP_REPO_CRITICAL_FREE_PERCENT": "10",
            "POSTGRES_USER": "postgres",
            "POSTGRES_DB": "voxpipe_dev",
        })
        self.write_info(full_age=60)
        self.write_previous_wal(wal_bytes=1000)

    def archiver_row(
        self,
        last_archived_age=20,
        archived_count=11,
        failed_count=0,
        last_failed_age=0,
        wal_bytes=2000,
        last_archived_wal="000000010000000000000005",
        last_failed_wal="",
    ):
        last_archived = self.now - last_archived_age if last_archived_age else 0
        last_failed = self.now - last_failed_age if last_failed_age else 0
        return "|".join(map(str, (
            last_archived,
            archived_count,
            failed_count,
            last_failed,
            last_archived_wal,
            last_failed_wal,
            self.stats_reset,
            wal_bytes,
            self.stats_reset,
        )))

    def write_info(self, full_age=60, include_full=True):
        backups = []
        if include_full:
            backups.append({
                "label": "20261206-000000F",
                "timestamp": {"start": self.now - full_age - 10, "stop": self.now - full_age},
            })
        backups.append({
            "label": "20261206-000100D",
            "timestamp": {"start": self.now - 30, "stop": self.now - 20},
        })
        self.info_path.write_text(json.dumps([{
            "name": "voxpipe",
            "backup": backups,
            "archive": [{"min": "000000010000000000000001", "max": "000000010000000000000005"}],
        }]), encoding="utf-8")

    def write_previous_wal(self, wal_bytes):
        (self.state / "health_last_wal_bytes").write_text(f"{wal_bytes}\n", encoding="utf-8")
        (self.state / "health_last_wal_stats_reset").write_text(f"{self.stats_reset}\n", encoding="utf-8")

    def run_health(self, **updates):
        env = self.env.copy()
        env.update(updates)
        return subprocess.run(
            ["sh", str(SCRIPT)],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def payload(self, result):
        self.assertTrue(result.stdout.strip(), result.stderr)
        return json.loads(result.stdout)

    def test_healthy_full_backup_wal_and_posix_capacity(self):
        self.assertIsNotNone(shutil.which("jq"), "jq must be available in the test runner")
        result = self.run_health()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.payload(result)
        self.assertEqual(payload["status"], "healthy")
        self.assertLessEqual(payload["full_backup"]["age_seconds"], 60)
        self.assertTrue(payload["wal_archive"]["activity_since_previous_check"])
        self.assertEqual(payload["repository_capacity"]["free_percent"], 50)
        self.assertEqual(payload["repository_capacity"]["status"], "ok")

    def test_stale_full_backup_is_critical(self):
        self.write_info(full_age=691201)
        result = self.run_health()
        self.assertEqual(result.returncode, 1)
        self.assertIn("full_backup_stale", self.payload(result)["issues"])

    def test_new_wal_activity_with_stale_archive_is_critical(self):
        self.env["TEST_ARCHIVER_ROW"] = self.archiver_row(last_archived_age=300, wal_bytes=2000)
        result = self.run_health()
        self.assertEqual(result.returncode, 1)
        self.assertIn("wal_archive_stalled", self.payload(result)["issues"])

    def test_idle_database_does_not_false_alarm_on_old_archive_timestamp(self):
        self.env["TEST_ARCHIVER_ROW"] = self.archiver_row(last_archived_age=3600, wal_bytes=2000)
        result = self.run_health()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.payload(result)
        self.assertEqual(payload["status"], "healthy")
        self.assertFalse(payload["wal_archive"]["activity_since_previous_check"])

    def test_failed_archive_newer_than_last_success_is_critical(self):
        self.env["TEST_ARCHIVER_ROW"] = self.archiver_row(
            last_archived_age=20, failed_count=2, last_failed_age=5, wal_bytes=1000
        )
        result = self.run_health()
        self.assertEqual(result.returncode, 1)
        self.assertIn("wal_archive_failure_after_last_success", self.payload(result)["issues"])

    def test_low_posix_capacity_warns_then_critical_capacity_fails(self):
        warning = self.run_health(TEST_DF_FREE_KB="15000")
        self.assertEqual(warning.returncode, 0, warning.stderr)
        warning_payload = self.payload(warning)
        self.assertEqual(warning_payload["status"], "warning")
        self.assertIn("repository_free_space_low", warning_payload["warnings"])

        critical = self.run_health(TEST_DF_FREE_KB="5000")
        self.assertEqual(critical.returncode, 1)
        self.assertIn("repository_free_space_critical", self.payload(critical)["issues"])

    def test_s3_capacity_is_explicitly_unreported_not_guessed_from_df(self):
        result = self.run_health(VOXPIPE_BACKUP_REPO_TYPE="s3", TEST_DF_FAIL="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.payload(result)
        self.assertEqual(payload["repository_capacity"]["status"], "not_reported_for_s3")
        self.assertIsNone(payload["repository_capacity"]["free_bytes"])
        self.assertIn("repository_capacity_requires_provider_metrics", payload["warnings"])

    def test_missing_full_backup_fails_closed(self):
        self.write_info(include_full=False)
        result = self.run_health()
        self.assertEqual(result.returncode, 1)
        self.assertIn("no_successful_full_backup", self.payload(result)["issues"])

    def test_pgbackrest_or_postgres_unavailable_fails_closed(self):
        result = self.run_health(TEST_PGBACKREST_FAIL="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("pgbackrest_info_unavailable", self.payload(result)["issues"])

        result = self.run_health(TEST_PSQL_FAIL="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("postgres_archiver_stats_unavailable", self.payload(result)["issues"])

    def test_invalid_thresholds_are_rejected(self):
        result = self.run_health(VOXPIPE_BACKUP_WAL_MAX_AGE_SECONDS="0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("thresholds are invalid", result.stderr)

    def test_compose_image_and_runbook_wire_health_reporting(self):
        compose = (ROOT / "compose.backup.yaml").read_text(encoding="utf-8")
        s3_compose = (ROOT / "compose.backup.s3.yaml").read_text(encoding="utf-8")
        dockerfile = (ROOT / "Dockerfile.postgres").read_text(encoding="utf-8")
        runbook = (ROOT / "docs/operations/postgres-backup-restore.md").read_text(encoding="utf-8")
        scheduler = compose.split("  backup-scheduler:", 1)[1].split("  restore:", 1)[0]
        self.assertIn("pgbackrest_backup_health.sh", scheduler)
        self.assertIn("healthcheck:", scheduler)
        self.assertIn("VOXPIPE_BACKUP_REPO_WARN_FREE_PERCENT", scheduler)
        self.assertIn("backup-scheduler:", s3_compose)
        self.assertIn("VOXPIPE_BACKUP_REPO_TYPE: s3", s3_compose)
        self.assertIn("jq", dockerfile)
        self.assertIn("pg_stat_archiver", runbook)
        self.assertIn("not_reported_for_s3", runbook)


if __name__ == "__main__":
    unittest.main()
