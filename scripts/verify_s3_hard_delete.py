#!/usr/bin/env python3
"""Verify exact-key all-version deletion using a least-privilege runtime identity."""

from __future__ import annotations

import os
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from voxpipe.storage.s3 import S3CompatibleObjectStore


def _exact_versions(client, bucket: str, key: str) -> list[dict]:
    response = client.list_object_versions(Bucket=bucket, Prefix=key, MaxKeys=1000)
    return [
        item
        for collection in ("Versions", "DeleteMarkers")
        for item in response.get(collection, [])
        if item.get("Key") == key
    ]


def _assert_missing(client, bucket: str, key: str) -> None:
    try:
        client.head_object(Bucket=bucket, Key=key)
    except ClientError as error:
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = error.response.get("Error", {}).get("Code")
        if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
            return
        raise
    raise RuntimeError("hard-deleted object is still readable")


def main() -> int:
    env = os.environ
    prefix = env["VOXPIPE_S3_HARD_DELETE_PREFIX"]
    if prefix not in {
        "tenant/_system/hard-delete/",
        "staging/v1/_system/hard-delete/",
    }:
        raise ValueError("hard-delete test prefix is outside the approved disposable namespaces")
    client = boto3.client(
        "s3",
        endpoint_url=env["VOXPIPE_S3_ENDPOINT_URL"],
        region_name=env["VOXPIPE_S3_REGION"],
        aws_access_key_id=env["VOXPIPE_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=env["VOXPIPE_S3_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": env.get("VOXPIPE_S3_ADDRESSING_STYLE", "path")}),
    )
    bucket = env["VOXPIPE_S3_BUCKET"]
    key = prefix + uuid.uuid4().hex
    child_key = key + "/child"
    store = S3CompatibleObjectStore(client, bucket=bucket)

    client.put_object(Bucket=bucket, Key=key, Body=b"version-one", ServerSideEncryption="AES256")
    client.put_object(Bucket=bucket, Key=key, Body=b"version-two", ServerSideEncryption="AES256")
    client.delete_object(Bucket=bucket, Key=key)  # create a delete marker
    client.put_object(Bucket=bucket, Key=child_key, Body=b"prefix-collision", ServerSideEncryption="AES256")

    if not store.delete(key):
        raise RuntimeError("versioned hard-delete unexpectedly reported no deletion")
    if _exact_versions(client, bucket, key):
        raise RuntimeError("one or more exact-key versions or delete markers remain")
    _assert_missing(client, bucket, key)
    client.head_object(Bucket=bucket, Key=child_key)  # prefix-neighbor must survive exact-key deletion

    if not store.delete(child_key):
        raise RuntimeError("test child object cleanup failed")
    if _exact_versions(client, bucket, child_key):
        raise RuntimeError("test child object versions remain after cleanup")
    print("Versioned exact-key hard deletion verified for the configured runtime prefix.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
