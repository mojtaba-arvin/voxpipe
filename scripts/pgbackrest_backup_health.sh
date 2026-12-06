#!/bin/sh
set -eu

stanza="${PGBACKREST_STANZA:-voxpipe}"
state_dir="${VOXPIPE_BACKUP_STATE_DIR:-/var/lib/pgbackrest-state}"
repo_type="${VOXPIPE_BACKUP_REPO_TYPE:-posix}"
full_interval="${VOXPIPE_BACKUP_FULL_INTERVAL_SECONDS:-604800}"
full_grace="${VOXPIPE_BACKUP_FULL_GRACE_SECONDS:-86400}"
full_max_age="${VOXPIPE_BACKUP_FULL_MAX_AGE_SECONDS:-$((full_interval + full_grace))}"
wal_max_age="${VOXPIPE_BACKUP_WAL_MAX_AGE_SECONDS:-180}"
repo_warn_percent="${VOXPIPE_BACKUP_REPO_WARN_FREE_PERCENT:-20}"
repo_critical_percent="${VOXPIPE_BACKUP_REPO_CRITICAL_FREE_PERCENT:-10}"

is_uint() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) return 0 ;;
  esac
}

for setting in "$full_interval" "$full_max_age" "$wal_max_age" "$repo_warn_percent" "$repo_critical_percent"; do
  if ! is_uint "$setting"; then
    echo "backup health configuration contains a non-integer threshold" >&2
    exit 2
  fi
done
if ! is_uint "$full_grace" || [ "$full_interval" -le 0 ] || [ "$full_max_age" -le 0 ] ||
   [ "$wal_max_age" -le 0 ] || [ "$repo_warn_percent" -lt 1 ] ||
   [ "$repo_warn_percent" -gt 100 ] || [ "$repo_critical_percent" -lt 1 ] ||
   [ "$repo_critical_percent" -gt "$repo_warn_percent" ]; then
  echo "backup health thresholds are invalid" >&2
  exit 2
fi

now="$(date +%s)"
status="healthy"
issues=""
warnings=""

add_issue() {
  if [ -n "$issues" ]; then issues="$issues
$1"; else issues="$1"; fi
  status="unhealthy"
}

add_warning() {
  if [ -n "$warnings" ]; then warnings="$warnings
$1"; else warnings="$1"; fi
  if [ "$status" = "healthy" ]; then status="warning"; fi
}

read_state() {
  file="$state_dir/health_$1"
  if [ -f "$file" ]; then cat "$file"; fi
}

write_state() {
  name="$1"
  value="$2"
  mkdir -p "$state_dir"
  temporary="$(mktemp "$state_dir/.health-${name}.XXXXXX")"
  printf '%s\n' "$value" > "$temporary"
  mv "$temporary" "$state_dir/health_$name"
}

info_json=""
if ! info_json="$(pgbackrest --stanza="$stanza" --output=json info 2>/dev/null)"; then
  add_issue "pgbackrest_info_unavailable"
fi

full_backup_epoch=""
archive_max=""
if [ -n "$info_json" ]; then
  if ! full_backup_epoch="$(printf '%s' "$info_json" | jq -er --arg stanza "$stanza" '
    [.[] | select(.name == $stanza) | .backup[]? |
      select((.label // "") | endswith("F")) | .timestamp.stop] | max
  ' 2>/dev/null)"; then
    full_backup_epoch=""
    add_issue "no_successful_full_backup"
  fi
  archive_max="$(printf '%s' "$info_json" | jq -r --arg stanza "$stanza" '
    [.[] | select(.name == $stanza) | .archive[-1].max // empty] | last // empty
  ' 2>/dev/null || true)"
  if [ -z "$archive_max" ]; then
    add_issue "no_archived_wal_in_pgbackrest_repository"
  fi
fi

full_backup_age=-1
if [ -n "$full_backup_epoch" ] && is_uint "$full_backup_epoch"; then
  full_backup_age=$((now - full_backup_epoch))
  if [ "$full_backup_age" -lt 0 ]; then
    add_issue "full_backup_timestamp_in_future"
  elif [ "$full_backup_age" -gt "$full_max_age" ]; then
    add_issue "full_backup_stale"
  fi
fi

query="SELECT
  COALESCE(EXTRACT(EPOCH FROM a.last_archived_time)::bigint, 0),
  a.archived_count,
  a.failed_count,
  COALESCE(EXTRACT(EPOCH FROM a.last_failed_time)::bigint, 0),
  COALESCE(a.last_archived_wal, ''),
  COALESCE(a.last_failed_wal, ''),
  COALESCE(EXTRACT(EPOCH FROM a.stats_reset)::bigint, 0),
  w.wal_bytes::bigint,
  COALESCE(EXTRACT(EPOCH FROM w.stats_reset)::bigint, 0)
FROM pg_stat_archiver AS a CROSS JOIN pg_stat_wal AS w;"
archiver_data=""
if ! archiver_data="$(psql -XAt -F '|' -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-voxpipe_dev}" -c "$query" 2>/dev/null)"; then
  add_issue "postgres_archiver_stats_unavailable"
fi

last_archived_epoch=0
archived_count=0
failed_count=0
last_failed_epoch=0
last_archived_wal=""
last_failed_wal=""
archiver_stats_reset=0
wal_bytes=0
wal_stats_reset=0
if [ -n "$archiver_data" ]; then
  IFS='|' read -r last_archived_epoch archived_count failed_count last_failed_epoch \
    last_archived_wal last_failed_wal archiver_stats_reset wal_bytes wal_stats_reset <<EOF
$archiver_data
EOF
  for value in "$last_archived_epoch" "$archived_count" "$failed_count" "$last_failed_epoch" \
    "$archiver_stats_reset" "$wal_bytes" "$wal_stats_reset"; do
    if ! is_uint "$value"; then
      add_issue "postgres_archiver_stats_invalid"
      break
    fi
  done
fi

wal_activity="false"
previous_wal_bytes="$(read_state last_wal_bytes || true)"
previous_wal_stats_reset="$(read_state last_wal_stats_reset || true)"
if [ -n "$previous_wal_bytes" ] && [ -n "$previous_wal_stats_reset" ] &&
   [ "$previous_wal_stats_reset" = "$wal_stats_reset" ] &&
   is_uint "$previous_wal_bytes" && [ "$wal_bytes" -gt "$previous_wal_bytes" ]; then
  wal_activity="true"
fi

wal_archive_age=-1
if [ "$last_archived_epoch" -gt 0 ]; then
  wal_archive_age=$((now - last_archived_epoch))
  if [ "$wal_archive_age" -lt 0 ]; then
    add_issue "last_archived_wal_timestamp_in_future"
  fi
fi
if [ "$failed_count" -gt 0 ] && [ "$last_failed_epoch" -ge "$last_archived_epoch" ]; then
  add_issue "wal_archive_failure_after_last_success"
fi
if [ "$wal_activity" = "true" ]; then
  if [ "$last_archived_epoch" -eq 0 ]; then
    add_issue "wal_generated_before_first_successful_archive"
  elif [ "$wal_archive_age" -gt "$wal_max_age" ]; then
    add_issue "wal_archive_stalled"
  fi
fi

if [ -n "$archiver_data" ]; then
  write_state last_wal_bytes "$wal_bytes"
  write_state last_wal_stats_reset "$wal_stats_reset"
fi

repo_capacity_status="not_checked"
repo_free_percent_json="null"
repo_free_bytes_json="null"
case "$repo_type" in
  posix)
    df_values="$(df -Pk /var/lib/pgbackrest 2>/dev/null | awk 'END { print $2, $4 }' || true)"
    set -- $df_values
    if [ "$#" -ne 2 ] || ! is_uint "$1" || ! is_uint "$2" || [ "$1" -le 0 ]; then
      repo_capacity_status="unavailable"
      add_issue "repository_capacity_unavailable"
    else
      total_kb="$1"
      free_kb="$2"
      repo_free_percent=$((free_kb * 100 / total_kb))
      repo_free_bytes=$((free_kb * 1024))
      repo_free_percent_json="$repo_free_percent"
      repo_free_bytes_json="$repo_free_bytes"
      if [ "$repo_free_percent" -le "$repo_critical_percent" ]; then
        repo_capacity_status="critical"
        add_issue "repository_free_space_critical"
      elif [ "$repo_free_percent" -le "$repo_warn_percent" ]; then
        repo_capacity_status="warning"
        add_warning "repository_free_space_low"
      else
        repo_capacity_status="ok"
      fi
    fi
    ;;
  s3)
    repo_capacity_status="not_reported_for_s3"
    add_warning "repository_capacity_requires_provider_metrics"
    ;;
  *)
    repo_capacity_status="unsupported"
    add_issue "unsupported_repository_type"
    ;;
esac

issues_json="$(printf '%s\n' "$issues" | jq -Rsc 'split("\n") | map(select(length > 0))')"
warnings_json="$(printf '%s\n' "$warnings" | jq -Rsc 'split("\n") | map(select(length > 0))')"
jq -cn \
  --arg status "$status" \
  --arg stanza "$stanza" \
  --arg repo_type "$repo_type" \
  --arg repo_capacity_status "$repo_capacity_status" \
  --arg last_archived_wal "$last_archived_wal" \
  --arg last_failed_wal "$last_failed_wal" \
  --arg pgbackrest_archive_max "$archive_max" \
  --argjson checked_at_epoch "$now" \
  --argjson full_backup_age_seconds "$full_backup_age" \
  --argjson full_backup_max_age_seconds "$full_max_age" \
  --argjson wal_archive_age_seconds "$wal_archive_age" \
  --argjson wal_archive_max_age_seconds "$wal_max_age" \
  --argjson wal_archive_failed_count "$failed_count" \
  --argjson wal_archive_archived_count "$archived_count" \
  --argjson wal_activity_since_previous_check "$wal_activity" \
  --argjson repo_free_percent "$repo_free_percent_json" \
  --argjson repo_free_bytes "$repo_free_bytes_json" \
  --argjson issues "$issues_json" \
  --argjson warnings "$warnings_json" '
  {
    status: $status,
    stanza: $stanza,
    checked_at_epoch: $checked_at_epoch,
    full_backup: {
      age_seconds: (if $full_backup_age_seconds < 0 then null else $full_backup_age_seconds end),
      max_age_seconds: $full_backup_max_age_seconds
    },
    wal_archive: {
      age_seconds: (if $wal_archive_age_seconds < 0 then null else $wal_archive_age_seconds end),
      max_age_seconds: $wal_archive_max_age_seconds,
      archived_count: $wal_archive_archived_count,
      failed_count: $wal_archive_failed_count,
      activity_since_previous_check: $wal_activity_since_previous_check,
      last_archived_wal: $last_archived_wal,
      last_failed_wal: $last_failed_wal,
      pgbackrest_archive_max: $pgbackrest_archive_max
    },
    repository_capacity: {
      type: $repo_type,
      status: $repo_capacity_status,
      free_percent: $repo_free_percent,
      free_bytes: $repo_free_bytes
    },
    issues: $issues,
    warnings: $warnings
  }'
if [ "$status" = "unhealthy" ]; then exit 1; fi
