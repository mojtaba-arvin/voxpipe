from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PgBackRestContractTests(unittest.TestCase):
    def test_postgres_image_contains_pinned_pgbackrest_build(self):
        dockerfile = (ROOT / "Dockerfile.postgres").read_text(encoding="utf-8")
        self.assertIn("AS pgbackrest-build", dockerfile)
        self.assertIn("PG_BACKREST_COMMIT=46cdca625a73403cad4774d97354a1fac1e91e51", dockerfile)
        self.assertIn("release/2.59.3", dockerfile)
        self.assertIn("libpq-dev=18.7-1.pgdg13+2", dockerfile)
        self.assertIn("COPY --from=pgbackrest-build /usr/bin/pgbackrest", dockerfile)
        self.assertIn("pgbackrest version | grep -F '2.59.3'", dockerfile)

    def test_repository_is_encrypted_and_retention_is_bounded(self):
        config = (ROOT / "deploy/backup/pgbackrest.conf").read_text(encoding="utf-8")
        self.assertIn("repo1-type=posix", config)
        self.assertIn("repo1-cipher-type=aes-256-cbc", config)
        self.assertIn("repo1-retention-full=2", config)
        self.assertIn("repo1-retention-archive=2", config)
        self.assertNotIn("archive-async", config)

    def test_backup_profile_archives_wal_and_uses_separate_restore_volume(self):
        compose = (ROOT / "compose.backup.yaml").read_text(encoding="utf-8")
        self.assertIn("archive_mode=on", compose)
        self.assertIn("archive_command=pgbackrest --stanza=voxpipe archive-push %p", compose)
        self.assertIn("archive_timeout=60s", compose)
        self.assertIn("postgres_restore_data:/var/lib/postgresql/data", compose)
        self.assertIn("postgres_data:/var/lib/postgresql/data:ro", compose)
        self.assertIn("pgbackrest_repo:/var/lib/pgbackrest", compose)

    def test_s3_profile_requires_dedicated_bucket_and_cipher_secret(self):
        compose = (ROOT / "compose.backup.s3.yaml").read_text(encoding="utf-8")
        self.assertIn("VOXPIPE_BACKUP_S3_BUCKET:?set a dedicated backup bucket", compose)
        self.assertIn("VOXPIPE_BACKUP_S3_ACCESS_KEY_ID", compose)
        self.assertIn("VOXPIPE_BACKUP_S3_SECRET_ACCESS_KEY", compose)
        self.assertIn("PGBACKREST_REPO1_CIPHER_PASS", compose)
        self.assertIn("PGBACKREST_REPO1_S3_URI_STYLE", compose)
        self.assertIn("PGBACKREST_REPO1_S3_PORT", compose)

    def test_backup_and_restore_scripts_are_bounded_and_timezone_explicit(self):
        backup = (ROOT / "scripts/pgbackrest_backup.sh").read_text(encoding="utf-8")
        restore = (ROOT / "scripts/pgbackrest_restore.sh").read_text(encoding="utf-8")
        self.assertIn("full|diff|incr", backup)
        self.assertIn("pgbackrest --stanza=\"$stanza\" check", backup)
        self.assertIn("VOXPIPE_RESTORE_TARGET_TIME", restore)
        self.assertIn("--type=time", restore)
        self.assertIn("--target-action=promote", restore)

    def test_backup_initializes_stanza_without_treating_missing_info_as_initialized(self):
        backup = (ROOT / "scripts/pgbackrest_backup.sh").read_text(encoding="utf-8")
        self.assertIn('pgbackrest --stanza="$stanza" stanza-create', backup)
        self.assertNotIn('if ! pgbackrest --stanza="$stanza" info', backup)

    def test_pitr_rehearsal_restores_before_the_post_target_write(self):
        script = (ROOT / "scripts/verify_pgbackrest_pitr.py").read_text(encoding="utf-8")
        self.assertIn("compose.backup.yaml", script)
        self.assertIn("VOXPIPE_RESTORE_TARGET_TIME", script)
        self.assertIn('if restored_values != "before":', script)
        self.assertIn("SELECT pg_is_in_recovery();", script)
        self.assertIn('"restore_to_ready_seconds"', script)


if __name__ == "__main__":
    unittest.main()
