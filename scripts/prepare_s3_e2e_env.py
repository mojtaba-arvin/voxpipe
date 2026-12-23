#!/usr/bin/env python3
"""Create ephemeral credentials for the disposable S3 deployment E2E."""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
import uuid
from pathlib import Path


def main() -> int:
    token = secrets.token_urlsafe(32)
    tenant = str(uuid.uuid4())
    values = {
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "APP_DB_PASSWORD": secrets.token_urlsafe(40),
        "TENANT_ID": tenant,
        "VOXPIPE_API_TOKEN": token,
        "API_TOKEN_HASHES": hashlib.sha256(token.encode("utf-8")).hexdigest()
        + f":{tenant}:ingestion:read,ingestion:write,transcript:read,evidence:excerpt:read",
        "VOXPIPE_S3_BUCKET": "voxpipe-staging-e2e",
        "VOXPIPE_S3_RECOVERY_BUCKET": "voxpipe-version-recovery-e2e",
        "VOXPIPE_S3_STAGING_LIFECYCLE_DAYS": "90",
        "VOXPIPE_S3_STAGING_NONCURRENT_RETENTION_DAYS": "90",
        "VOXPIPE_S3_TENANT_NONCURRENT_RETENTION_DAYS": "30",
        "VOXPIPE_S3_STAGING_RECOVERY_WINDOW_SECONDS": "2592000",
        "VOXPIPE_S3_STAGING_SAFETY_MARGIN_DAYS": "7",
        "VOXPIPE_SESSION_TTL_SECONDS": "86400",
        "VOXPIPE_JOB_MAX_ATTEMPTS": "5",
        "VOXPIPE_JOB_LEASE_SECONDS": "90",
        "VOXPIPE_WORKER_MAX_BACKOFF_SECONDS": "30",
        "VOXPIPE_S3_REGION": "us-east-1",
        "VOXPIPE_S3_ENDPOINT_URL": "http://127.0.0.1:9000",
        "SILO_ROOT_ACCESS_KEY_ID": "voxpipe-root",
        "SILO_ROOT_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "VOXPIPE_S3_STAGING_ACCESS_KEY_ID": "voxpipe-api-stage",
        "VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "VOXPIPE_S3_ACCESS_KEY_ID": "voxpipe-worker",
        "VOXPIPE_S3_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "VOXPIPE_S3_AUDIO_READ_ACCESS_KEY_ID": "voxpipe-api-audio-read",
        "VOXPIPE_S3_AUDIO_READ_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "VOXPIPE_S3_AUDIT_ACCESS_KEY_ID": "voxpipe-audit",
        "VOXPIPE_S3_AUDIT_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "VOXPIPE_S3_SERVER_SIDE_ENCRYPTION": "AES256",
        "VOXPIPE_S3_ADDRESSING_STYLE": "path",
        "VOXPIPE_S3_MAX_ATTEMPTS": "3",
        "VOXPIPE_S3_CONNECT_TIMEOUT_SECONDS": "5",
        "VOXPIPE_S3_READ_TIMEOUT_SECONDS": "60",
    }
    env_path = Path(".env")
    if env_path.exists():
        raise RuntimeError("refusing to overwrite an existing .env file")
    descriptor = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write("".join(f"{key}={value}\n" for key, value in values.items()))
    github_env = os.environ.get("GITHUB_ENV")
    if github_env:
        secret_keys = (
            "POSTGRES_PASSWORD",
            "APP_DB_PASSWORD",
            "VOXPIPE_API_TOKEN",
            "API_TOKEN_HASHES",
            "SILO_ROOT_SECRET_ACCESS_KEY",
            "VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY",
            "VOXPIPE_S3_SECRET_ACCESS_KEY",
            "VOXPIPE_S3_AUDIO_READ_SECRET_ACCESS_KEY",
            "VOXPIPE_S3_AUDIT_SECRET_ACCESS_KEY",
        )
        for key in secret_keys:
            print(f"::add-mask::{values[key]}")
        with open(github_env, "a", encoding="utf-8") as stream:
            stream.write("".join(f"{key}={value}\n" for key, value in values.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
