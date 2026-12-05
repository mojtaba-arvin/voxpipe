#!/bin/sh
set -eu

state_dir="${VOXPIPE_BACKUP_STATE_DIR:-/var/lib/pgbackrest-state}"
full_interval="${VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS:-604800}"
diff_interval="${VOXPIPE_BACKUP_DIFF_INTERVAL_SECONDS:-86400}"
incr_interval="${VOXPIPE_BACKUP_INCR_INTERVAL_SECONDS:-3600}"
poll_interval="${VOXPIPE_BACKUP_SCHEDULER_POLL_SECONDS:-60}"
once="${VOXPIPE_BACKUP_SCHEDULER_ONCE:-false}"

validate_positive_integer() {
  name="$1"
  value="$2"
  case "$value" in
    ''|*[!0-9]*)
      echo "$name must be a positive integer" >&2
      exit 2
      ;;
  esac
  if [ "$value" -le 0 ]; then
    echo "$name must be a positive integer" >&2
    exit 2
  fi
}

validate_positive_integer VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS "$full_interval"
validate_positive_integer VOXPIPE_BACKUP_DIFF_INTERVAL_SECONDS "$diff_interval"
validate_positive_integer VOXPIPE_BACKUP_INCR_INTERVAL_SECONDS "$incr_interval"
validate_positive_integer VOXPIPE_BACKUP_SCHEDULER_POLL_SECONDS "$poll_interval"

case "$once" in
  true|false) ;;
  *)
    echo "VOXPIPE_BACKUP_SCHEDULER_ONCE must be true or false" >&2
    exit 2
    ;;
esac

read_epoch() {
  file="$state_dir/$1"
  if [ ! -f "$file" ]; then
    printf '0'
    return
  fi
  value="$(cat "$file")"
  case "$value" in
    ''|*[!0-9]*) printf '0' ;;
    *) printf '%s' "$value" ;;
  esac
}

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
mkdir -p "$state_dir"

while :; do
  now="$(date +%s)"
  last_full="$(read_epoch last_full_epoch)"
  last_diff="$(read_epoch last_diff_epoch)"
  last_incr="$(read_epoch last_incr_epoch)"
  backup_type=""

  if [ "$last_full" -eq 0 ] || [ "$((now - last_full))" -ge "$full_interval" ]; then
    backup_type="full"
  elif [ "$last_diff" -eq 0 ] || [ "$((now - last_diff))" -ge "$diff_interval" ]; then
    backup_type="diff"
  elif [ "$last_incr" -eq 0 ] || [ "$((now - last_incr))" -ge "$incr_interval" ]; then
    backup_type="incr"
  fi

  if [ -n "$backup_type" ]; then
    echo "pgBackRest scheduler: starting $backup_type backup"
    if VOXPIPE_BACKUP_TYPE="$backup_type" VOXPIPE_BACKUP_STATE_DIR="$state_dir" sh "$script_dir/pgbackrest_backup.sh"; then
      echo "pgBackRest scheduler: $backup_type backup completed"
    else
      status=$?
      echo "pgBackRest scheduler: $backup_type backup failed with exit $status; successful-backup state was not advanced" >&2
      if [ "$once" = "true" ]; then
        exit "$status"
      fi
    fi
  else
    echo "pgBackRest scheduler: no backup due"
  fi

  if [ "$once" = "true" ]; then
    exit 0
  fi
  sleep "$poll_interval"
done
