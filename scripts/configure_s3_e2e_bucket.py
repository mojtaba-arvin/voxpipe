#!/usr/bin/env python3
"""Apply disposable active-bucket versioning and prefix-scoped lifecycle rules."""

from __future__ import annotations

import os

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def main() -> int:
    env = os.environ
    client = boto3.client(
        "s3",
        endpoint_url=env["VOXPIPE_S3_ENDPOINT_URL"],
        region_name=env["VOXPIPE_S3_REGION"],
        aws_access_key_id=env["SILO_ROOT_ACCESS_KEY_ID"],
        aws_secret_access_key=env["SILO_ROOT_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": env.get("VOXPIPE_S3_ADDRESSING_STYLE", "path")}),
    )
    bucket = env["VOXPIPE_S3_BUCKET"]
    staging_days = int(env["VOXPIPE_S3_STAGING_LIFECYCLE_DAYS"])
    staging_noncurrent_days = int(env["VOXPIPE_S3_STAGING_NONCURRENT_RETENTION_DAYS"])
    tenant_noncurrent_days = int(env["VOXPIPE_S3_TENANT_NONCURRENT_RETENTION_DAYS"])
    if min(staging_days, staging_noncurrent_days, tenant_noncurrent_days) < 1:
        raise ValueError("all lifecycle retention windows must be positive")

    recovery_bucket = env["VOXPIPE_S3_RECOVERY_BUCKET"]
    try:
        client.head_bucket(Bucket=recovery_bucket)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            raise
        client.create_bucket(Bucket=recovery_bucket)

    # PR #360 provides all-version deletion; the disposable active bucket now
    # exercises that path with versioning enabled.
    client.put_bucket_versioning(
        Bucket=bucket,
        VersioningConfiguration={"Status": "Enabled"},
    )
    client.put_bucket_versioning(
        Bucket=recovery_bucket,
        VersioningConfiguration={"Status": "Enabled"},
    )
    client.put_bucket_lifecycle_configuration(
        Bucket=bucket,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": "voxpipe-staging-current-expiration",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "staging/v1/"},
                    "Expiration": {"Days": staging_days},
                },
                {
                    "ID": "voxpipe-staging-noncurrent-expiration",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "staging/v1/"},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": staging_noncurrent_days},
                },
                {
                    "ID": "voxpipe-staging-delete-marker-cleanup",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "staging/v1/"},
                    "Expiration": {"ExpiredObjectDeleteMarker": True},
                },
                {
                    "ID": "voxpipe-tenant-noncurrent-expiration",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "tenant/"},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": tenant_noncurrent_days},
                },
                {
                    "ID": "voxpipe-tenant-delete-marker-cleanup",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "tenant/"},
                    "Expiration": {"ExpiredObjectDeleteMarker": True},
                },
            ]
        },
    )
    print("Active bucket versioning and prefix-scoped staging/tenant retention rules configured.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
