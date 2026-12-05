#!/bin/sh
set -eu

stanza="${PGBACKREST_STANZA:-voxpipe}"
target="${VOXPIPE_RESTORE_TARGET_TIME:?set VOXPIPE_RESTORE_TARGET_TIME to an ISO-8601 timestamp}"

case "$target" in
  *T*|*+*|*Z) ;;
  *)
    echo "VOXPIPE_RESTORE_TARGET_TIME must include an explicit timezone" >&2
    exit 2
    ;;
esac

pgbackrest --stanza="$stanza" --type=time --target="$target" --target-action=promote restore
