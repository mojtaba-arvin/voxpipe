#!/bin/sh
set -eu

stanza="${PGBACKREST_STANZA:-voxpipe}"
backup_type="${VOXPIPE_BACKUP_TYPE:-full}"

case "$backup_type" in
  full|diff|incr) ;;
  *)
    echo "VOXPIPE_BACKUP_TYPE must be full, diff or incr" >&2
    exit 2
    ;;
esac

# stanza-create is idempotent for an already valid stanza. Running it
# unconditionally also repairs a clean repository whose info files are absent.
pgbackrest --stanza="$stanza" stanza-create

pgbackrest --stanza="$stanza" check
pgbackrest --stanza="$stanza" backup --type="$backup_type"
pgbackrest --stanza="$stanza" info
