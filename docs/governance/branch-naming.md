# Branch naming contract

VoxPipe uses one naming convention for contributor-created work branches. The executable contract lives in `scripts/validate_branch_name.py`; tests and pull-request CI invoke that same validator rather than maintaining separate regular expressions.

## Required format

```regex
^(main|(feat|fix|test|docs|refactor|perf|ci|build|chore|audit|quality)/issue-[0-9]+-[a-z0-9]+(-[a-z0-9]+)*)$
```

- `main` is the only ordinary branch-name exception.
- Every work branch starts with one of: `feat`, `fix`, `test`, `docs`, `refactor`, `perf`, `ci`, `build`, `chore`, `audit`, or `quality`.
- The branch name includes `issue-` followed by the related GitHub Issue number.
- The final slug uses lowercase ASCII letters and digits, separated by single hyphens.
- Uppercase, underscores, extra path segments, empty slug segments, and untyped names are invalid.

Examples:

| Branch | Result |
| --- | --- |
| `main` | Valid |
| `feat/issue-236-report-contract` | Valid |
| `fix/issue-237-audio-timeout` | Valid |
| `quality/issue-238-persian-evaluator` | Valid |
| `ci/issue-244-branch-name-contract` | Valid |
| `feature/report-contract` | Invalid |
| `feat/audio-ingestion-contract` | Invalid |
| `Feat/issue-236-report` | Invalid |

The examples illustrate syntax. Before creating a work branch, find or create a real, open, relevant GitHub Issue; do not copy an example Issue number unless it is actually the task being implemented.

## Agent and contributor procedure

1. Inspect the work queue and search for an existing Issue that accurately describes the work.
2. If no suitable Issue exists, create one using the repository Issue-title convention.
3. Confirm the Issue is relevant and record its number in the branch name.
4. Select the narrowest accurate type and a concise lowercase kebab-case slug.
5. Validate locally before pushing:

   ```bash
   python scripts/validate_branch_name.py ci/issue-244-branch-name-contract
   ```

6. Open the PR from that branch. CI validates the PR head using the same script.

## Enforcement and limitations

GitHub Actions cannot reject creation of a Git ref before it exists. This repository therefore enforces the convention on pull requests: the branch-name validator runs inside the existing **Python and PostgreSQL integration** job in `.github/workflows/validate.yml`. Keeping the step inside that job preserves its existing check context instead of adding a new required-check name.

The read-only detector accepts a `dependabot/...` ref only when the authenticated GitHub event identifies the actor as GitHub's `dependabot[bot]`: the `sender.login` on a branch-create event or the PR author's `user.login` on a pull-request event. This is a narrow automation exception, not an allowed prefix for human-created branches or other bot-generated names. A human using the `dependabot/...` prefix remains subject to the contributor validator. Do not manually create `dependabot/...` branches.

There is no blanket grandfathering for old contributor branch names. Historical refs may remain untouched, but a new PR from a nonconforming contributor branch must first move to a compliant branch name. Do not mass-rename historical refs as part of enabling this policy. The workflow check is post-creation enforcement; agent instructions are the preventive control.
