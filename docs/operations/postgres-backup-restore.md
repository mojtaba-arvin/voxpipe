# PostgreSQL backup/restore

## CI logical backup rehearsal

The repository validation workflow runs two independent rehearsals. `scripts/verify_postgres_backup_restore.py` exercises a disposable PostgreSQL 16 logical backup after applying all migrations. The script:

1. Inserts a reference-only workflow run/step and a provider circuit-breaker row into the disposable source database.
2. Creates a custom-format `pg_dump` backup using `--no-owner --no-acl`.
3. Restores into a fresh disposable database with `pg_restore --exit-on-error`.
4. Reapplies the explicit application-role grants and verifies the workflow journal, breaker state and forced-RLS metadata.
5. Connects as the NOBYPASSRLS `voxpipe_app` role and verifies that the restored workflow row is visible only with its tenant context.

The script refuses to run unless the source database is exactly `voxpipe_test`; the restore target is the hard-coded disposable `voxpipe_restore` database and is removed after the check. It executes the matching PostgreSQL 16 `pg_dump` and `pg_restore` binaries inside the service container, avoiding a client/server major-version mismatch. The only password supplied to Docker is the disposable CI service password defined in the workflow, never a production credential.

The required `postgres-pgbackrest-pitr` job also builds the pinned PostgreSQL image and runs `scripts/verify_pgbackrest_pitr.py` against an isolated Compose project. It verifies an encrypted full backup, WAL archive, point-in-time restore into a separate volume, and the absence of a write committed after the restore target. It records full-backup duration, WAL archive wait and restore-to-ready duration.

The same job also repeats the PITR drill against a run-scoped, disposable PGSTY Silo bucket. CI creates the bucket, enables versioning, and uses synthetic credentials plus a freshly generated repository cipher passphrase. The pgBackRest backup and restore containers connect through a CI-only host-gateway overlay; the restore targets a separate volume and verifies the pre-target sentinel while excluding the post-target write. The bucket and Silo container are disposable and removed with the job. This validates the S3-compatible pgBackRest code path and versioned-bucket interoperability, not provider Object Lock, replication, independent production key escrow, elapsed lifecycle expiry, or a customer-controlled deployment.

## Off-host GitHub Actions recovery rehearsal

The `.github/workflows/offhost-postgres-recovery.yml` workflow adds a cross-runner recovery test. One GitHub-hosted runner creates a PostgreSQL SQL dump containing only a fixed synthetic sentinel, uploads it to GitHub Actions artifact storage with a seven-day retention setting, and a separate job on a fresh hosted runner downloads it, verifies SHA-256, restores it into a new PostgreSQL service, and checks the sentinel. The workflow records the run ID, source commit, backup runner and restore result in the run summary.

This demonstrates backup transfer and restore across independent ephemeral runners using GitHub-hosted artifact storage. It is not a production backup repository, does not prove S3 replication/Object Lock/key escrow, and does not establish a production RPO/RTO. The seven-day artifact expiry is configured metadata; actual deletion by GitHub's retention service must be observed after the expiry window before claiming expiry proof. Only synthetic data is uploaded. A weekly scheduled audit now checks matured scheduled-run artifacts through the GitHub Actions artifact API after an eight-day observation threshold; it fails if a matured artifact is still listed as unexpired. Until a scheduled run crosses that threshold, the audit explicitly reports expiry evidence as pending. This is GitHub-hosted artifact retention evidence, not proof of an S3 provider's lifecycle execution.

## Deployable pgBackRest profile

The PostgreSQL image now includes pgBackRest 2.59.3, built from the pinned upstream commit `46cdca625a73403cad4774d97354a1fac1e91e51`. The profile enables WAL archiving, encrypted repositories, full/differential/incremental backup commands, and isolated point-in-time restore into a separate volume.

### Local repository

Set a strong random passphrase in the environment (do not commit it or put it in a Compose file):

```sh
export VOXPIPE_BACKUP_CIPHER_PASS="$(openssl rand -base64 48)"
docker compose -f compose.yaml -f compose.backup.yaml --profile backup run --rm backup
```

The local repository is stored in the dedicated `pgbackrest_repo` volume. The current policy retains two full backups and the WAL required to recover those backups. The primary PostgreSQL service uses `archive_mode=on`, `archive_timeout=60s` and `pgbackrest archive-push`.

### Persistent scheduler (no host packages)

Start the scheduler profile after configuring the encrypted repository and bringing up the primary PostgreSQL service:

```sh
export VOXPIPE_BACKUP_CIPHER_PASS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
docker compose -f compose.yaml -f compose.backup.yaml --profile backup-scheduler up -d backup-scheduler
docker compose -f compose.yaml -f compose.backup.yaml ps backup-scheduler
docker compose -f compose.yaml -f compose.backup.yaml logs --tail=100 backup-scheduler
```

The scheduler runs inside the pinned PostgreSQL/pgBackRest image; it does not install cron or any package on the host. Defaults are a full backup every 7 days, differential every 24 hours, and incremental every hour. Override them with `VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS`, `VOXPIPE_BACKUP_DIFF_INTERVAL_SECONDS`, and `VOXPIPE_BACKUP_INCR_INTERVAL_SECONDS`; the poll interval defaults to 60 seconds. A full backup takes precedence when due, followed by differential and incremental.

Successful backup timestamps are stored in the dedicated `pgbackrest_state` volume, so container restarts do not reset the schedule. The one-shot `backup` profile writes the same state. PostgreSQL archive-push, manual backup, scheduled backup and restore containers share the configured pgBackRest lock path/volume, allowing pgBackRest's native locks to serialize operations on the same stanza.

This profile now includes the repository-verifiable backup-health slice of #361. Repeated RPO/RTO drills against representative data volumes remain separate acceptance work; the small CI fixture and local health monitor do not establish production RPO/RTO.

### Backup health and missed-WAL alerts

The scheduler container has a Docker healthcheck that runs `pgbackrest_backup_health.sh` every 60 seconds. It emits one JSON health record and exits nonzero for critical conditions; Docker marks the scheduler unhealthy after three consecutive failures. Inspect the health state and captured output with:

```sh
docker compose -f compose.yaml -f compose.backup.yaml ps backup-scheduler
docker inspect --format '{{json .State.Health}}' "$(docker compose -f compose.yaml -f compose.backup.yaml ps -q backup-scheduler)"
```

The check reports the latest successful full-backup age, PostgreSQL WAL archive freshness/failure counters, the latest archived WAL, and repository capacity where the repository is a local POSIX filesystem. It reads pgBackRest's machine-readable `info --output=json` output and PostgreSQL's `pg_stat_archiver` / `pg_stat_wal` views. WAL age becomes critical when new WAL bytes have been generated since the previous health sample but the latest archive remains stale; this avoids treating a quiet database with no new WAL as a stalled archiver. A failed archive newer than the last successful archive is always critical.

Default thresholds are deliberately configurable:
- Full-backup age: scheduled full interval plus a 24-hour grace period (8 days with the default weekly schedule). Override with `VOXPIPE_BACKUP_FULL_MAX_AGE_SECONDS` or change the grace via `VOXPIPE_BACKUP_FULL_GRACE_SECONDS`.
- WAL archive age: 180 seconds (three times the default 60-second `archive_timeout`); override with `VOXPIPE_BACKUP_WAL_MAX_AGE_SECONDS`.
- POSIX repository free space: warning at 20% and critical at 10%; override with `VOXPIPE_BACKUP_REPO_WARN_FREE_PERCENT` and `VOXPIPE_BACKUP_REPO_CRITICAL_FREE_PERCENT`.

The health image includes `jq`; no host package installation is required. The S3 overlay also configures the scheduler's dedicated backup-bucket credentials. Generic `df` capacity is not meaningful for an S3 bucket, so the monitor reports S3 capacity as `not_reported_for_s3` and emits a warning rather than inventing a free-space value. Provider-side bucket capacity, replication, Object Lock, key recovery and expiry remain external acceptance in #362/#339.

The health monitor is an operational alert, not a backup restore proof. It does not claim representative-volume RPO/RTO; retain those as unknown until repeated drills use representative data and the intended off-host repository.

### Off-host S3-compatible repository

Use a dedicated backup bucket, not the active VoxPipe media bucket. Configure bucket versioning, Object Lock/immutability, lifecycle and provider-side encryption separately; never apply media-object expiry rules to the backup bucket.

```sh
export VOXPIPE_BACKUP_CIPHER_PASS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export VOXPIPE_BACKUP_S3_BUCKET="voxpipe-backups"
export VOXPIPE_BACKUP_S3_ENDPOINT="s3.example.net"
export VOXPIPE_BACKUP_S3_PORT="443"
export VOXPIPE_BACKUP_S3_REGION="eu-central-1"
export VOXPIPE_BACKUP_S3_ACCESS_KEY_ID="..."
export VOXPIPE_BACKUP_S3_SECRET_ACCESS_KEY="..."
docker compose -f compose.yaml -f compose.backup.yaml -f compose.backup.s3.yaml --profile backup run --rm backup
```

The endpoint is a hostname without an `https://` prefix; set its port separately with `VOXPIPE_BACKUP_S3_PORT` (443 by default). Path-style addressing is the default for S3-compatible services. Set `VOXPIPE_BACKUP_S3_VERIFY_TLS=n` only for an explicitly trusted local test endpoint.

For published-image mode, also include `compose.images.yaml` and `compose.backup.images.yaml`; set `VOXPIPE_POSTGRES_IMAGE` to the PostgreSQL image's GHCR digest from the release manifest.

### Point-in-time restore drill

Choose a UTC timestamp that is after the backup and before the unwanted change. Restore always targets a separate `postgres_restore_data` volume; it never overwrites the active database volume.

```sh
export VOXPIPE_RESTORE_TARGET_TIME="2026-12-04T18:30:00+00:00"
docker compose -f compose.yaml -f compose.backup.yaml --profile restore run --rm restore
docker compose -f compose.yaml -f compose.backup.yaml --profile restore-start up -d --wait postgres-restore
docker compose -f compose.yaml -f compose.backup.yaml --profile restore-start exec postgres-restore pg_isready -U postgres -d voxpipe_dev
```

For an S3 repository, include `compose.backup.s3.yaml` in both restore commands. For published images, include the two image overlays as well. Validate application rows, migration state, tenant isolation and object-store references before treating a restore as accepted. Remove the isolated restore stack and volume only after collecting drill evidence.

## Production acceptance and limits

- The 60-second `archive_timeout` is a WAL switch trigger, not a measured RPO. Actual RPO also includes WAL archive upload and provider latency.
- RTO is not yet claimed: it must be measured against representative production data and the actual off-host repository.
- CI now proves both logical dump/restore and local encrypted pgBackRest PITR. The CI timings are a small disposable fixture, not a production-sized RPO/RTO guarantee. Off-host S3 PITR, bucket immutability and key recovery are tracked in #362; repository-verifiable backup-health reporting is implemented under #361; representative-volume RPO/RTO SLO measurement remains open in #361.
- The cipher passphrase is a critical recovery secret. Store it outside the backup bucket and database host, test retrieval during restore drills, and never log it.
- A local POSIX repository on the same host is not disaster recovery. Production deployments must configure the dedicated off-host S3-compatible repository and verify immutability and retention independently.
