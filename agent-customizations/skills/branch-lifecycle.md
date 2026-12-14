# VoxPipe Branch Lifecycle Customization

This file adds VoxPipe-specific operating preferences to the shared branch-lifecycle Skill. It does not weaken the Skill's inventory, review, protection, exact-SHA, or authorization requirements.

## Desired outcomes

- Treat branch count as an outcome, not a goal. Reconcile every non-default branch to a justified terminal disposition; do not leave obsolete or unusable branches around merely because their commit differs from `main`.
- Prefer integrating wanted, unique changes into the default branch through a normal reviewed PR. Merge only when dependencies, required reviews, and all required checks pass on the exact current PR head.
- If a wanted PR is only behind its base, use a supported non-force update/merge path, verify the new head, and rerun required checks. Never rewrite shared history or bypass protection.
- If work is superseded, abandoned, duplicated, invalidated, or not safely repairable, close its PR with a precise reason. Preserve only the necessary decision/provenance in the existing PR, Issue, manifest, or evidence index.
- After a successful merge, prefer repository auto-delete and verify the source ref is absent. A merged PR and a deleted source ref are separate facts.

## Preservation and deletion

- Archiving or provenance tags are **not** the default. Do not archive a branch merely because it contains commits absent from `main`, because it was used for evidence, or to make cleanup look auditable.
- Before deletion, compare unique paths and active dependencies. If useful changes belong in the product, transfer them to a reviewed PR. If a decision or source pin is the only useful information, record it in an existing durable Issue/PR/manifest/evidence index.
- When all useful information is already durable and no active dependency remains, delete the branch rather than retaining it for ceremony. If unique tree paths are intentionally discarded, use the explicit Gateway `DISCARD` disposition; never imply that `DELETE` preserves unique content.
- Use `ARCHIVE_THEN_DELETE` only when a specific required artifact cannot reasonably be integrated into the default branch or an existing durable record, and repository policy permits an annotated archive tag. Preserve the minimum material, verify it, then delete the temporary branch.

## Gateway and safety

- Use the configured central Gateway for privileged ref deletion and other operations the GitHub Connector does not expose. Never substitute raw REST/GraphQL, `gh api`, or a local runner for a registered Gateway capability.
- For GH-005, verify the exact target, branch ref/SHA, default-branch SHA, branch protection/rulesets, open PR references, linked Issue work, and active workflow inventory. Supply the exact lifecycle disposition and evidence; require `confirm_no_linked_issue_work: true`.
- GH-005's SHA comparison is a non-atomic preflight because GitHub's delete-ref endpoint has no conditional compare-and-delete. Before any deletion, obtain explicit user authorization naming the exact repository, ref, expected branch SHA, and acknowledging this race window. A broad request to clean up branches is not a substitute for that acknowledgement.
- For unique paths that are not being integrated or archived, require explicit `confirm_unique_content_discard: true` and name the discarded paths/reason in lifecycle evidence. Stop if the observed branch SHA or default SHA changes.
- Re-enumerate branches and open PRs after cleanup and verify the exact ref is absent. Never claim completion from request admission or dispatch acceptance alone.

## Execution priority

For this repository, finish independent, fully evidenced branches without waiting on unrelated operator evidence. Keep production backup, provider-retention, recovery-key, and RPO/RTO claims separate from disposable CI evidence.
