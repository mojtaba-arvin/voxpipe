# Gateway capability status

## Qualified instance

- Gateway repository: `mojtaba-arvin/github-agent-gateway`
- Gateway commit: `1adf15e1a814099b07c9430b4a83ce0162de8e26`
- Skill version: `0.4.0`
- Target repository ID: `1463542177` (`mojtaba-arvin/voxpipe`, public)
- App ID: `6081322`
- Installation ID: `189590100`
- GH-022 result: `GATEWAY_INSTANCE_QUALIFIED`
- Qualification attestation SHA-256 is `f8dd401b07073dcb2852f84a014ecc9d161596dcf06b6421e30a0e2c927b5bc2`
- Request ID `voxpipe-gh022-gh005-20261227-1307`
- Workflow run `52112768355` ([execution](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/52112768355), [preview](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/52112684861), [queue](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/52112697212))

The exact verified permission map is `actions:read`, `administration:read`, `contents:write`, `issues:read`, `metadata:read`, and `pull_requests:read`.

## Source integrity

- Gateway Skill SHA-256: `6c6a1b23e98fc22550f40e17f25aebc257f212deeb130f44d4eb0c6a68b41d95`
- Capability catalog SHA-256: `8d867df407a57dc7fe53df8e845f21193f0be5830aebbc9b770649fb5982a051`
- Routing document SHA-256: `5d474e448626cb2482bcc9f2de4a4902eb71a93c20e1afbe3942a91354b13dec`

## Capability state

- GH-022 instance qualification: `AVAILABLE_VERIFIED`
- GH-005 state: `AVAILABLE_VERIFIED`

GH-022 verifies the pinned Gateway source, target identity, App installation, and requested permission subset. GH-005 operational verification is recorded separately below.

## GH-005 operational verification

- Request ID `voxpipe-gh005-delete-issue-668-20261227-1322`
- Gateway request/result: [Issue #17962](https://github.com/mojtaba-arvin/github-agent-gateway/issues/17962)
- Workflow run: [52115050653](https://github.com/mojtaba-arvin/github-agent-gateway/actions/runs/52115050653)
- Deleted ref: `heads/chore/issue-668`
- Expected branch SHA: `09c16a6cdbfae5d71700cd1b4060af9603e310a5`
- Verified default-branch SHA: `464f5332969961802c58527b5a3d8bea4c1d4a55`
- Gateway path proof: `preserved_on_default_branch=true`, `changed_paths_preserved=true`, 30 changed paths checked using `merge_base` comparison, 44 bounded tree lookups, and no unique content discarded.
- Mutation proof: DELETE returned HTTP 204; authoritative read-after-delete returned HTTP 404 (`not_found`).
- Final repository ref inventory: `main` only.

GH-005 is operationally verified for this repository. Future deletions remain subject to the same exact-SHA, linked-work, active-workflow, protected-ref, changed-path preservation and read-after-delete checks.
