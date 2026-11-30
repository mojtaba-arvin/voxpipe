# Common Voice MDC rate-limit recovery

This runbook applies only to the approved Mozilla Data Collective (MDC) Common Voice Persian 27.0 archive used by evaluation issue #236. Do not switch to a mirror, alternate archive, direct storage URL, or another dataset to work around throttling.

## What the workflow does

The Common Voice archive workflow is serialized across repository refs so two branches do not concurrently consume the publisher's download quota. Publisher rate-limit responses are retried only within a bounded inline budget. Numeric and HTTP-date `Retry-After` values are honored. If the publisher asks for a wait longer than 30 seconds, or the bounded attempts are exhausted, the job exits with the deferred-retry code and writes `common_voice_archive_failure.json`.

The failure artifact contains only normalized failure category, exception type, retry delay when supplied, and bounded attempt count. It must not contain exception messages, response bodies, API keys, signed URLs, archive paths, audio, transcript rows, or per-clip data.

## Operator recovery

1. Open the failed GitHub Actions run and inspect the `persian-read-speech-evaluation` artifact. If the archive step failed, read only `common_voice_archive_failure.json`; do not upload or share raw logs that could contain sensitive request metadata.
2. If `retry_after_seconds` is present, do not dispatch another archive run before that delay has elapsed. Treat it as a minimum wait, not a guarantee that the publisher quota has reset.
3. If the report has no retry delay, stop repeated retries. Check the MDC account's current download quota, organization-level quota, API-key validity, dataset access approval, and terms acceptance through the official MDC account interface.
4. If the publisher's quota remains exhausted, wait for the publisher's quota window to reset or contact MDC support / the account administrator. Do not rotate accounts or credentials to evade quota controls.
5. Confirm the repository Actions secret `MDC_API_KEY` is configured for the authorized repository workflow. Never paste the key into an issue, PR, workflow input, artifact, or log.
6. After the publisher confirms access is available, use the repository's approved manual `workflow_dispatch` path to rerun the full official archive workflow. Do not treat a metadata-only run, synthetic fixture, model-load smoke, or skipped Group C job as real ASR/alignment evidence.

## Acceptance boundary

A successful archive download is only a prerequisite. Issue #236 remains open until the exact frozen 50-clip sample passes the independent Persian LID gate, Qwen returns 50 accepted hypotheses, WhisperX aligns the same 50 manifest entries, and aggregate validation confirms the matching manifest identity and digest. Keep raw audio and all clip-level intermediate data in job-local temporary storage; upload aggregate-only reports.
