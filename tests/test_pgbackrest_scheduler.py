from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SCHEDULER = SCRIPTS / "pgbackrest_backup_scheduler.sh"
BACKUP = SCRIPTS / "pgbackrest_backup.sh"


class PgBackRestSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.bin = self.root / "bin"
        self.state.mkdir()
        self.bin.mkdir()
        self.log = self.root / "pgbackrest.log"
        stub = self.bin / "pgbackrest"
        stub.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$*" >> "$TEST_PGBACKREST_LOG"\n'
            'case "$*" in *"backup --type="*) '
            'if [ "${TEST_PGBACKREST_FAIL:-0}" = "1" ]; then exit 17; fi ;; esac\n'
            "exit 0\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + self.env.get("PATH", ""),
            "TEST_PGBACKREST_LOG": str(self.log),
            "VOXPIPE_BACKUP_STATE_DIR": str(self.state),
            "VOXPIPE_BACKUP_SCHEDULER_ONCE": "true",
            "VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS": "604800",
            "VOXPIPE_BACKUP_DIFF_INTERVAL_SECONDS": "86400",
            "VOXPIPE_BACKUP_INCR_INTERVAL_SECONDS": "3600",
            "VOXPIPE_BACKUP_SCHEDULER_POLL_SECONDS": "1",
        })

    def run_scheduler(self, **updates):
        env = self.env.copy()
        env.update(updates)
        return subprocess.run(
            ["sh", str(SCHEDULER)],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def run_backup(self, **updates):
        env = self.env.copy()
        env.update(updates)
        env.pop("VOXPIPE_BACKUP_SCHEDULER_ONCE", None)
        return subprocess.run(
            ["sh", str(BACKUP)],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def write_epoch(self, name, value):
        (self.state / name).write_text(f"{value}\n", encoding="utf-8")

    def read_log(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def test_first_run_selects_full_and_persists_all_cadences(self):
        result = self.run_scheduler()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backup --type=full", self.read_log())
        for name in ("last_full_epoch", "last_diff_epoch", "last_incr_epoch", "last_backup_epoch"):
            self.assertTrue((self.state / name).is_file(), name)
        self.assertEqual((self.state / "last_backup_type").read_text(encoding="utf-8").strip(), "full")

    def test_differential_is_selected_when_due_before_incremental(self):
        now = int(time.time())
        self.write_epoch("last_full_epoch", now)
        self.write_epoch("last_diff_epoch", 0)
        self.write_epoch("last_incr_epoch", 0)
        result = self.run_scheduler(
            VOXPIPE_BACKUP_DIFF_INTERVAL_SECONDS="1",
            VOXPIPE_BACKUP_INCR_INTERVAL_SECONDS="1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backup --type=diff", self.read_log())
        self.assertNotIn("backup --type=incr", self.read_log())

    def test_incremental_is_selected_when_full_and_diff_are_current(self):
        now = int(time.time())
        self.write_epoch("last_full_epoch", now)
        self.write_epoch("last_diff_epoch", now)
        self.write_epoch("last_incr_epoch", 0)
        result = self.run_scheduler()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backup --type=incr", self.read_log())

    def test_no_backup_runs_when_all_cadences_are_current(self):
        now = int(time.time())
        for name in ("last_full_epoch", "last_diff_epoch", "last_incr_epoch"):
            self.write_epoch(name, now)
        result = self.run_scheduler()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no backup due", result.stdout)
        self.assertEqual(self.read_log(), "")

    def test_failed_backup_does_not_advance_successful_state(self):
        result = self.run_scheduler(TEST_PGBACKREST_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "last_full_epoch").exists())
        self.assertIn("backup --type=full", self.read_log())

    def test_manual_backup_updates_the_same_persistent_schedule_state(self):
        result = self.run_backup(VOXPIPE_BACKUP_TYPE="full")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.state / "last_full_epoch").is_file())
        self.assertEqual((self.state / "last_backup_type").read_text(encoding="utf-8").strip(), "full")

    def test_invalid_interval_is_rejected_before_backup(self):
        result = self.run_scheduler(VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS="0")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.read_log(), "")

    def test_compose_uses_persistent_state_and_shared_pgbackrest_lock(self):
        compose = (ROOT / "compose.backup.yaml").read_text(encoding="utf-8")
        config = (ROOT / "deploy/backup/pgbackrest.conf").read_text(encoding="utf-8")
        postgres = compose.split("  postgres:", 1)[1].split("  backup:", 1)[0]
        backup = compose.split("  backup:", 1)[1].split("  backup-scheduler:", 1)[0]
        scheduler = compose.split("  backup-scheduler:", 1)[1].split("  restore:", 1)[0]
        restore = compose.split("  restore:", 1)[1].split("  postgres-restore:", 1)[0]
        postgres_restore = compose.split("  postgres-restore:", 1)[1].split(chr(10) + "volumes:", 1)[0]
        self.assertIn('profiles: ["backup-scheduler"]', scheduler)
        self.assertIn("postgres_data:/var/lib/postgresql/data", postgres)
        self.assertIn("postgres_data:/var/lib/postgresql/data:ro", backup)
        self.assertNotIn("pgbackrest_state:/var/lib/pgbackrest-state", postgres)
        self.assertIn("pgbackrest_state:/var/lib/pgbackrest-state", backup)
        self.assertIn("pgbackrest_state:/var/lib/pgbackrest-state", scheduler)
        for service in (postgres, backup, scheduler, restore, postgres_restore):
            self.assertIn("pgbackrest_lock:/var/spool/pgbackrest", service)
        self.assertIn("lock-path=/var/spool/pgbackrest", config)
        self.assertIn("VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS", scheduler)


if __name__ == "__main__":
    unittest.main()
