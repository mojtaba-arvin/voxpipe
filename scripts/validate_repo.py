#!/usr/bin/env python3
"""Validate VoxPipe's machine-readable engineering work ledger."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "planning" / "WORK_ITEMS.json"
SKILLS_ROOT = ROOT / ".agents" / "skills"
AGENTS_ROOT = ROOT / ".codex" / "agents"
CODEX_CONFIG = ROOT / ".codex" / "config.toml"
GATEWAY_CONFIG = ROOT / ".github" / "agent-gateway.json"
GATEWAY_SKILL_LOCK = ROOT / ".github" / "agent-gateway-skill.json"
GATEWAY_CAPABILITIES = ROOT / ".github" / "agent-capabilities.md"
GATEWAY_CAPABILITY_STATUS = ROOT / ".github" / "agent-capability-status.md"
BOOTSTRAP_MANIFEST = ROOT / "bootstrap-manifest.json"
GATEWAY_TARGET_ID = 1463542177
GATEWAY_REPOSITORY_ID = 1485549376
GATEWAY_APP_ID = 6081322
GATEWAY_INSTALLATION_ID = 189590100
GATEWAY_ATTESTATION_SHA256 = "f8dd401b07073dcb2852f84a014ecc9d161596dcf06b6421e30a0e2c927b5bc2"
GATEWAY_PERMISSIONS = {
    "actions": "read",
    "administration": "read",
    "contents": "write",
    "issues": "read",
    "metadata": "read",
    "pull_requests": "read",
}
VALID_STATES = {
    "planned",
    "ready",
    "in_progress",
    "blocked",
    "review",
    "done",
    "cancelled",
}
REQUIRED_FILES = [
    "AGENTS.md",
    "README.md",
    "docs/ROADMAP.md",
    "docs/architecture/overview.md",
    "docs/operations/agent-execution-protocol.md",
    "planning/WORK_ITEMS.json",
    ".codex/config.toml",
    ".github/agent-capabilities.md",
    ".github/agent-gateway.json",
    ".github/agent-gateway-skill.json",
    ".github/agent-capability-status.md",
    "bootstrap-manifest.json",
]


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)



def validate_agent_assets() -> int:
    skill_files = sorted(SKILLS_ROOT.glob("*/SKILL.md"))
    if not skill_files:
        fail("at least one repository skill is required under .agents/skills")

    skill_names: set[str] = set()
    for skill_file in skill_files:
        try:
            content = skill_file.read_text(encoding="utf-8")
        except OSError as exc:
            fail(f"cannot read skill {skill_file.relative_to(ROOT)}: {exc}")
        lines = content.splitlines()
        if not lines or lines[0].strip() != "---":
            fail(f"{skill_file.relative_to(ROOT)}: missing YAML frontmatter")
        try:
            closing = lines.index("---", 1)
        except ValueError:
            fail(f"{skill_file.relative_to(ROOT)}: unterminated YAML frontmatter")
        frontmatter = "\n".join(lines[1:closing])
        name_match = re.search(r"(?m)^name:\s*([a-z0-9-]+)\s*$", frontmatter)
        description_match = re.search(r"(?m)^description:\s*(.+)$", frontmatter)
        if not name_match or not description_match:
            fail(f"{skill_file.relative_to(ROOT)}: frontmatter requires name and description")
        name = name_match.group(1)
        if name != skill_file.parent.name:
            fail(f"{skill_file.relative_to(ROOT)}: skill name must match its directory")
        if name in skill_names:
            fail(f"duplicate repository skill name: {name}")
        skill_names.add(name)
        if len(description_match.group(1).strip()) < 24:
            fail(f"{skill_file.relative_to(ROOT)}: description must explain when the skill triggers")

    try:
        config = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        fail(f"invalid Codex project config: {exc}")
    agents_config = config.get("agents", {})
    concurrency = agents_config.get("max_concurrent_threads_per_session")
    if not isinstance(concurrency, int) or not 1 <= concurrency <= 8:
        fail("Codex agent concurrency must be an integer between 1 and 8")
    if agents_config.get("enabled") is False:
        fail("Codex multi-agent tools must remain enabled for project specialist roles")

    agent_files = sorted(AGENTS_ROOT.glob("*.toml"))
    if not agent_files:
        fail("at least one project-scoped agent is required under .codex/agents")
    agent_names: set[str] = set()
    for agent_file in agent_files:
        role_name = agent_file.stem.replace("-", "_")
        role = agents_config.get(role_name)
        if not isinstance(role, dict):
            fail(f"{agent_file.relative_to(ROOT)}: missing [agents.{role_name}] role declaration")
        if not isinstance(role.get("description"), str) or len(role["description"].strip()) < 24:
            fail(f"[agents.{role_name}] requires a trigger-specific description")
        config_file = role.get("config_file")
        if not isinstance(config_file, str) or not config_file.strip():
            fail(f"[agents.{role_name}] requires config_file")
        resolved_config = (CODEX_CONFIG.parent / config_file).resolve()
        if resolved_config != agent_file.resolve():
            fail(f"[agents.{role_name}] config_file must point to {agent_file.relative_to(CODEX_CONFIG.parent)}")
        try:
            agent = tomllib.loads(agent_file.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            fail(f"invalid custom agent {agent_file.relative_to(ROOT)}: {exc}")
        instructions = agent.get("developer_instructions")
        if not isinstance(instructions, str) or not instructions.strip():
            fail(f"{agent_file.relative_to(ROOT)}: missing non-empty developer_instructions")
        if agent.get("sandbox_mode") != "read-only":
            fail(f"{agent_file.relative_to(ROOT)}: specialist reviewers must use read-only sandbox mode")
        if role_name in agent_names:
            fail(f"duplicate custom agent name: {role_name}")
        agent_names.add(role_name)

    declared_roles = {
        name for name, value in agents_config.items()
        if isinstance(value, dict) and "config_file" in value
    }
    if declared_roles != agent_names:
        fail("Codex role declarations and .codex/agents files must match exactly")

    return len(skill_files) + len(agent_files)




def validate_gateway_capability_catalog() -> None:
    try:
        gateway_config = json.loads(GATEWAY_CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read Gateway repository config: {exc}")
    try:
        skill_lock = json.loads(GATEWAY_SKILL_LOCK.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read Gateway Skill lock: {exc}")
    try:
        capability_text = GATEWAY_CAPABILITIES.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"cannot read Gateway capability catalog: {exc}")
    try:
        capability_status = GATEWAY_CAPABILITY_STATUS.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"cannot read Gateway capability status: {exc}")
    try:
        manifest = json.loads(BOOTSTRAP_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read Bootstrap manifest for Gateway pin verification: {exc}")

    gateway_ref = gateway_config.get("gateway_ref")
    gateway_version = gateway_config.get("gateway_skill_version")
    if gateway_config.get("schema_version") != 1:
        fail("Gateway repository config has an unsupported schema_version")
    if gateway_config.get("gateway_repository") != "mojtaba-arvin/github-agent-gateway":
        fail("Gateway repository config must identify the qualified public Gateway")
    if gateway_config.get("gateway_repository_id") != GATEWAY_REPOSITORY_ID:
        fail("Gateway repository ID does not match the qualified Gateway")
    if gateway_config.get("gateway_app_id") != GATEWAY_APP_ID:
        fail("Gateway App ID does not match the terminal GH-022 qualification")
    if gateway_config.get("gateway_visibility") != "public":
        fail("Gateway visibility does not match the qualified public Gateway")
    if not isinstance(gateway_ref, str) or not re.fullmatch(r"[0-9a-f]{40}", gateway_ref):
        fail("Gateway ref must be a full lowercase immutable commit SHA")
    if not isinstance(gateway_version, str) or not gateway_version:
        fail("Gateway Skill version must be a non-empty string")

    source = skill_lock.get("source")
    if skill_lock.get("schema_version") != 1 or skill_lock.get("document_type") != "gateway_agent_skill_lock":
        fail("Gateway Skill lock has an unsupported schema or document type")
    if skill_lock.get("skill") != "github-agent-gateway" or not isinstance(source, dict):
        fail("Gateway Skill lock must identify the github-agent-gateway Skill")
    expected_source = {
        "repository_config": ".github/agent-gateway.json",
        "repository_field": "gateway_repository",
        "ref_field": "gateway_ref",
        "path": "skills/github-agent-gateway/SKILL.md",
        "version_file": "VERSION",
    }
    for key, expected in expected_source.items():
        if source.get(key) != expected:
            fail(f"Gateway Skill lock source.{key} must be {expected!r}")
    if source.get("ref") != gateway_ref:
        fail("Gateway Skill lock source.ref must match .github/agent-gateway.json gateway_ref")
    if skill_lock.get("version") != gateway_version:
        fail("Gateway Skill lock version must match .github/agent-gateway.json gateway_skill_version")

    manifest_gateway = manifest.get("gateway")
    if not isinstance(manifest_gateway, dict):
        fail("Bootstrap manifest is missing its Gateway pin")
    child_bundle = manifest_gateway.get("child_bundle")
    if (
        manifest_gateway.get("commit") != gateway_ref
        or manifest_gateway.get("skill_version") != gateway_version
        or not isinstance(child_bundle, dict)
        or child_bundle.get("source_commit") != gateway_ref
        or child_bundle.get("skill_version") != gateway_version
    ):
        fail("Bootstrap manifest Gateway pin and child bundle must match the installed Gateway ref/version")

    if "GH-005" not in capability_text or "rest.refs.delete" not in capability_text:
        fail("Gateway capability catalog is missing the registered GH-005 branch deletion contract")
    if "GH-022" not in capability_text or "gateway.instance.qualify" not in capability_text:
        fail("Gateway capability catalog is missing the GH-022 instance qualification contract")

    required_fragments = [
        f"Gateway commit: `{gateway_ref}`",
        f"Skill version: `{gateway_version}`",
        f"Target repository ID: `{GATEWAY_TARGET_ID}`",
        f"App ID: `{GATEWAY_APP_ID}`",
        f"Installation ID: `{GATEWAY_INSTALLATION_ID}`",
        "GATEWAY_INSTANCE_QUALIFIED",
        f"Qualification attestation SHA-256 is `{GATEWAY_ATTESTATION_SHA256}`",
        "Request ID `voxpipe-gh022-gh005-20261227-1307`",
        "Workflow run `52112768355`",
    ]
    permission_match = re.search(r"The exact verified permission map is (.*?)(?:;|[.])", capability_status)
    if not permission_match:
        fail("Gateway capability status is missing the exact verified permission map")
    actual_permissions = set(re.findall(r"`([a-z_]+:(?:read|write))`", permission_match.group(1)))
    expected_permissions = {f"{name}:{level}" for name, level in GATEWAY_PERMISSIONS.items()}
    if actual_permissions != expected_permissions:
        fail(
            "Gateway permission map does not match terminal GH-022 qualification: "
            f"expected {sorted(expected_permissions)}, got {sorted(actual_permissions)}"
        )
    missing = [fragment for fragment in required_fragments if fragment not in capability_status]
    if missing:
        fail(f"Gateway capability status is stale or incomplete: missing {missing}")
    if not any(
        f"GH-005 state: `{state}`" in capability_status
        for state in ("QUALIFIED_PENDING_OPERATIONAL_VERIFICATION", "AVAILABLE_VERIFIED")
    ):
        fail("Gateway capability status must distinguish qualified-pending from operationally verified GH-005")
    stale_fragments = [
        "571369752fd1888d6520bd6b332e90ee930b6a1c",
        "0.1.0-rc.8",
        "### GH-005 batch authorization and evidence",
        "For a multi-ref cleanup batch, first create one `gateway-authorization:v1` Issue",
    ]
    stale = [fragment for fragment in stale_fragments if fragment in capability_text]
    if stale:
        fail(f"Gateway capability catalog contains stale routing instructions: {stale}")


def main() -> None:
    for relative in REQUIRED_FILES:
        if not (ROOT / relative).is_file():
            fail(f"required file is missing: {relative}")

    agent_assets = validate_agent_assets()
    validate_gateway_capability_catalog()

    try:
        data = json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read work ledger: {exc}")

    if data.get("schema_version") != 1:
        fail("unsupported or missing schema_version")
    if data.get("project") != "voxpipe":
        fail("ledger project must be 'voxpipe'")

    items = data.get("items")
    if not isinstance(items, list) or not items:
        fail("items must be a non-empty array")

    by_id: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            fail("every work item must be an object")
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            fail("every work item needs a non-empty id")
        if item_id in by_id:
            fail(f"duplicate work item id: {item_id}")
        by_id[item_id] = item

        if item.get("status") not in VALID_STATES:
            fail(f"{item_id}: invalid status {item.get('status')!r}")
        if not isinstance(item.get("acceptance_criteria"), list) or not item["acceptance_criteria"]:
            fail(f"{item_id}: acceptance_criteria must be a non-empty array")
        if not isinstance(item.get("depends_on", []), list):
            fail(f"{item_id}: depends_on must be an array")
        if item.get("status") == "blocked" and not item.get("blocked_reason"):
            fail(f"{item_id}: blocked items must explain the blocker")
        if item.get("status") == "done" and not item.get("evidence"):
            fail(f"{item_id}: done items must include evidence")

    for item_id, item in by_id.items():
        for dependency in item.get("depends_on", []):
            if dependency not in by_id:
                fail(f"{item_id}: unknown dependency {dependency}")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(item_id: str) -> None:
        if item_id in visiting:
            fail(f"dependency cycle detected at {item_id}")
        if item_id in visited:
            return
        visiting.add(item_id)
        for dependency in by_id[item_id].get("depends_on", []):
            visit(dependency)
        visiting.remove(item_id)
        visited.add(item_id)

    for item_id in by_id:
        visit(item_id)

    for item_id, item in by_id.items():
        if item.get("status") in {"ready", "in_progress", "review", "done"}:
            incomplete = [
                dep for dep in item.get("depends_on", [])
                if by_id[dep].get("status") != "done"
            ]
            if incomplete:
                fail(f"{item_id}: status {item['status']} has incomplete dependencies: {incomplete}")

    print(f"VoxPipe repository validation passed: {len(by_id)} work items and {agent_assets} agent assets; Gateway pin, GH-022 qualification and capability status are aligned; no missing dependencies or cycles.")


if __name__ == "__main__":
    main()
