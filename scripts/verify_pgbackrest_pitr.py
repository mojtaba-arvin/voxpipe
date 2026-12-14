from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import time
import uuid
from datetime import datetime


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = f"voxpipe-pgbackrest-pitr-{uuid.uuid4().hex[:10]}"


def compose(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = PROJECT
    env["POSTGRES_PASSWORD"] = env.get("POSTGRES_PASSWORD") or secrets.token_urlsafe(32)
    env["VOXPIPE_BACKUP_CIPHER_PASS"] = env.get("VOXPIPE_BACKUP_CIPHER_PASS") or secrets.token_urlsafe(48)
    env.setdefault("APP_DB_PASSWORD", secrets.token_urlsafe(32))
    env.setdefault("API_TOKEN_HASHES", "sha256:" + hashlib.sha256(secrets.token_bytes(32)).hexdigest())
    env.setdefault("TENANT_ID", str(uuid.uuid4()))
    env.setdefault("VOXPIPE_RESTORE_TARGET_TIME", "2000-01-01T00:00:00+00:00")
    compose_files = [
        "-f", "compose.yaml",
        "-f", "compose.backup.yaml",
    ]
    if env.get("VOXPIPE_BACKUP_S3_E2E") == "1":
        compose_files.extend([
            "-f", "compose.backup.s3.yaml",
            "-f", "compose.backup.s3-ci.yaml",
        ])
    command = [
        "docker", "compose", "-p", PROJECT,
        *compose_files,
        *args,
    ]
    return subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        text=True,
        check=check,
        capture_output=capture,
    )


def psql(service: str, sql: str) -> str:
    result = compose(
        "exec", "-T", service,
        "psql", "-X", "-A", "-t",
        "-U", "postgres", "-d", "voxpipe_dev", "-c", sql,
        capture=True,
    )
    return result.stdout.strip()


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace(" ", "T", 1))


def main() -> None:
    os.environ.setdefault("POSTGRES_PASSWORD", secrets.token_urlsafe(32))
    os.environ.setdefault("VOXPIPE_BACKUP_CIPHER_PASS", secrets.token_urlsafe(48))
    os.environ.setdefault("APP_DB_PASSWORD", secrets.token_urlsafe(32))
    os.environ.setdefault("API_TOKEN_HASHES", "sha256:" + hashlib.sha256(secrets.token_bytes(32)).hexdigest())
    os.environ.setdefault("TENANT_ID", str(uuid.uuid4()))
    os.environ.setdefault("VOXPIPE_RESTORE_TARGET_TIME", "2000-01-01T00:00:00+00:00")
    metrics: dict[str, object] = {}
    try:
        compose("build", "postgres", "backup", "restore", "postgres-restore")
        compose("up", "-d", "--wait", "--wait-timeout", "180", "postgres")
        psql(
            "postgres",
            "CREATE TABLE pitr_probe (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, value text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp());"
            "INSERT INTO pitr_probe(value) VALUES ('before');",
        )

        backup_started = time.monotonic()
        compose("run", "--rm", "backup")
        metrics["full_backup_seconds"] = round(time.monotonic() - backup_started, 3)

        # Keep the PITR target safely after pgBackRest's completed backup stop
        # timestamp; otherwise a near-boundary clock/metadata race can make
        # the just-created backup ineligible for the selected restore target.
        metrics["pitr_target_settle_seconds"] = 2.0
        time.sleep(2.0)
        target_time = psql(
            "postgres",
            "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') || '+00:00';",
        )
        time.sleep(1.1)
        insert_result = psql(
            "postgres",
            "INSERT INTO pitr_probe(value) VALUES ('after'); "
            "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.USOF');",
        )
        insert_time = insert_result.splitlines()[-1]
        archive_started = time.monotonic()
        psql("postgres", "SELECT pg_switch_wal();")
        deadline = time.monotonic() + 90
        archived_time = ""
        while time.monotonic() < deadline:
            archived_time = psql(
                "postgres",
                "SELECT COALESCE(to_char(last_archived_time, 'YYYY-MM-DD HH24:MI:SS.USOF'), '') FROM pg_stat_archiver;",
            )
            if archived_time and parse_timestamp(archived_time) >= parse_timestamp(insert_time):
                break
            time.sleep(1)
        if not archived_time or parse_timestamp(archived_time) < parse_timestamp(insert_time):
            raise RuntimeError("WAL segment containing the post-target write was not archived within 90 seconds")
        metrics["wal_archive_wait_seconds"] = round(time.monotonic() - archive_started, 3)

        restore_started = time.monotonic()
        restore_env = os.environ.copy()
        restore_env["COMPOSE_PROJECT_NAME"] = PROJECT
        restore_env["POSTGRES_PASSWORD"] = os.environ.get("POSTGRES_PASSWORD") or secrets.token_urlsafe(32)
        restore_env["VOXPIPE_BACKUP_CIPHER_PASS"] = os.environ.get("VOXPIPE_BACKUP_CIPHER_PASS") or secrets.token_urlsafe(48)
        restore_env["VOXPIPE_RESTORE_TARGET_TIME"] = target_time
        restore_compose_files = [
            "-f", "compose.yaml", "-f", "compose.backup.yaml",
        ]
        if restore_env.get("VOXPIPE_BACKUP_S3_E2E") == "1":
            restore_compose_files.extend([
                "-f", "compose.backup.s3.yaml",
                "-f", "compose.backup.s3-ci.yaml",
            ])
        restore_command = [
            "docker", "compose", "-p", PROJECT,
            *restore_compose_files,
            "run", "--rm", "restore",
        ]
        subprocess.run(restore_command, cwd=ROOT, env=restore_env, text=True, check=True)
        compose("--profile", "restore-start", "up", "-d", "--wait", "--wait-timeout", "180", "postgres-restore")
        recovery_deadline = time.monotonic() + 120
        while time.monotonic() < recovery_deadline:
            recovery_state = compose(
                "--profile", "restore-start",
                "exec", "-T", "postgres-restore",
                "psql", "-X", "-A", "-t", "-U", "postgres", "-d", "voxpipe_dev",
                "-c", "SELECT pg_is_in_recovery();",
                capture=True,
            ).stdout.strip()
            if recovery_state == "f":
                break
            time.sleep(1)
        else:
            raise RuntimeError("restored PostgreSQL did not finish point-in-time recovery")
        restored_values = compose(
            "--profile", "restore-start",
            "exec", "-T", "postgres-restore",
            "psql", "-X", "-A", "-t", "-U", "postgres", "-d", "voxpipe_dev",
            "-c", "SELECT string_agg(value, ',' ORDER BY id) FROM pitr_probe;",
            capture=True,
        ).stdout.strip()
        metrics["restore_to_ready_seconds"] = round(time.monotonic() - restore_started, 3)
        metrics["restore_target_time"] = target_time
        metrics["restored_values"] = restored_values
        if restored_values != "before":
            raise AssertionError(f"PITR expected only the pre-target row, got {restored_values!r}")
        print(json.dumps({"result": "passed", **metrics}, sort_keys=True))
    except Exception:
        compose("logs", "--no-color", "--tail=120", check=False)
        raise
    finally:
        compose("down", "--volumes", "--remove-orphans", check=False)


if __name__ == "__main__":
    main()
