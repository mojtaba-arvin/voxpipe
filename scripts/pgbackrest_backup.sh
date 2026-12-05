#!/bin/sh
set -eu

stanza="${PGBACKREST_STANZA:-voxpipe}"
backup_type="${VOXPIPE_BACKUP_TYPE:-full}"
state_dir="${VOXPIPE_BACKUP_STATE_DIR:-/var/lib/pgbackrest-state}"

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

# Persist successful schedule state atomically so a container restart does not
# reset the cadence. Manual and scheduled invocations share this same state.
mkdir -p "$state_dir"
now="$(date +%s)"
write_state() {
  name="$1"
  value="$2"
  temporary="$(mktemp "$state_dir/.${name}.XXXXXX")"
  printf '%s\n' "$value" > "$temporary"
  mv "$temporary" "$state_dir/$name"
}
case "$backup_type" in
  full)
    write_state last_full_epoch "$now"
    write_state last_diff_epoch "$now"
    write_state last_incr_epoch "$now"
    ;;
  diff)
    write_state last_diff_epoch "$now"
    write_state last_incr_epoch "$now"
    ;;
  incr)
    write_state last_incr_epoch "$now"
    ;;
esac
write_state last_backup_epoch "$now"
write_state last_backup_type "$backup_type"
pgbackrest --stanza="$stanza" info
