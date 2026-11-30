# Commit message policy

This document is the canonical commit-subject contract for VoxPipe. It adapts the repository's existing Conventional Commit history and the Issue-title grammar in `AGENTS.md`; it does not retroactively rewrite public history.

## Header

Use:

```text
<type>(<scope>)!: <lowercase action-oriented summary>
<type>!: <lowercase action-oriented summary>
```

The scope is optional. When present, it must be lowercase kebab-case. The type must be one of:

- `feat`, `fix`, `docs`, `refactor`, `test`, `build`, `ci`, `chore`, `perf`, `revert`
- `eval`, `research`, `ops`, `style` (retained because these types already occur in VoxPipe history)

Rules:

- Use lowercase type and scope.
- Separate the header with exactly one space after the colon.
- Keep the subject at or below 100 characters.
- Start the summary with a lowercase ASCII letter or digit; use concise, specific, action-oriented wording.
- Do not end the subject with a period.
- Avoid progress-only subjects such as `updates`, `work`, `misc`, or `WIP`.
- Imperative quality and whether a summary is sufficiently descriptive remain editorial review criteria; the validator does not pretend to infer them.

## Breaking changes

Mark a breaking change with `!` immediately before the colon and include a non-empty `BREAKING CHANGE:` footer after a blank line. Explain the incompatible behavior and migration impact. A `BREAKING CHANGE:` footer without `!` is accepted for compatibility with Conventional Commits; an empty footer is not.

## Bodies and footers

Bodies are optional. Preserve normal explanatory paragraphs and trailers. The deterministic validator checks the header and breaking-change footer structure; it does not prescribe arbitrary body prose.

## Pull requests and merge strategy

VoxPipe's PR workflow validates the PR title and every commit subject. PR titles follow the same header grammar because squash merging can use the title as the final commit subject. A breaking PR title is checked for header syntax; the resulting commit message must still carry the required footer.

Merge commits are an explicit exception when GitHub reports more than one parent. Do not use this exception for ordinary one-parent commits with a nonconforming prefix.

## Local setup

Install the repository hook once per clone:

```bash
git config core.hooksPath .githooks
```

The `commit-msg` hook calls the same validator used by CI. It is local developer feedback and can be bypassed; CI is the PR validation layer. The active `protect main` ruleset requires the exact status context `Python and PostgreSQL integration` with strict checks. The workflow preserves that context as the aggregate job: it depends on commit-message validation, Python runtime tests, Go integration, OpenTelemetry runtime, PostgreSQL backup/restore, and Collector/Prometheus integration. The aggregate evaluates these results through `scripts/check_required_jobs.py`; unit tests prove that commit-message failures, missing dependencies, cancelled jobs, and PR-time skips fail the required context. Thus a failed or skipped commit-message job on a PR fails the existing required context. The commit-message job is intentionally skipped on pushes, and the aggregate permits that skip only outside pull-request events.

Run directly:

```bash
python3 scripts/check_commit_message.py --message-file .git/COMMIT_EDITMSG
python3 -m unittest discover -s tests -p test_commit_message.py -v
python3 -m unittest discover -s tests -p test_required_checks.py -v
```

## Historical audit and migration

The audit inspected the latest 100 commits on `main`, the original 84 commits in PR #248, all 4 commits in PR #249, and both open PR titles. After #249 was squash-merged into #248, the current #248 commit endpoint was re-enumerated: all 85 commits were inspected in one page with no violations. The current #251 branch was also re-enumerated: all 29 commits were inspected in one page with no violations. The PR commit endpoints returned all commits in one page for these PRs. Three one-parent commits in the latest 100 used the legacy `[release-proof]` prefix before an otherwise Conventional Commit header. They are already on public `main` history and are report-only; do not rewrite them:

| Commit | Existing subject | Finding |
| --- | --- | --- |
| `da5939b285dc3ef0a8a86548c2a8b751df808eac` | `[release-proof] fix(release): isolate Python and Go PostgreSQL tests` | Legacy prefix violates the header grammar |
| `a4d4f0d1fd01b67618e76eac44450b67131bcc84` | `[release-proof] fix(release): set source path before database bootstrap` | Legacy prefix violates the header grammar |
| `95ad911c002bd055db79c8ad3e8f088363752ca6` | `[release-proof] ci(release): verify release candidate provenance` | Legacy prefix violates the header grammar |

All three are already merged/public history and must not be rewritten. Multi-parent merge commits are exempt.

This is a bounded snapshot, not a claim that every historical commit reachable from every ref has been audited. Apply this policy prospectively and remediate eligible unmerged commits only when branch ownership and review safety are established.
