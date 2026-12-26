"""Black-box tests for the repository work-ledger validator."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = SOURCE_ROOT / "scripts" / "validate_repo.py"


def valid_ledger() -> dict:
    return {
        "schema_version": 1,
        "project": "voxpipe",
        "updated_at": "2026-11-19",
        "items": [
            {
                "id": "VP-TEST-1",
                "title": "A valid task",
                "phase": 0,
                "priority": 1,
                "status": "ready",
                "depends_on": [],
                "acceptance_criteria": ["The validator accepts this task."],
                "evidence": [],
                "blocked_reason": None,
            }
        ],
    }



def valid_gateway_config() -> dict:
    return {
        "schema_version": 1,
        "gateway_repository": "mojtaba-arvin/github-agent-gateway",
        "gateway_ref": "3a4c433942f0f35d253efb3114a7ec351d3f075b",
        "gateway_repository_id": 1485549376,
        "gateway_app_id": 6081322,
        "gateway_visibility": "public",
        "gateway_skill_version": "0.2.0",
    }


def valid_gateway_lock() -> dict:
    return {
        "schema_version": 1,
        "document_type": "gateway_agent_skill_lock",
        "skill": "github-agent-gateway",
        "source": {
            "repository_config": ".github/agent-gateway.json",
            "repository_field": "gateway_repository",
            "ref_field": "gateway_ref",
            "ref": "3a4c433942f0f35d253efb3114a7ec351d3f075b",
            "path": "skills/github-agent-gateway/SKILL.md",
            "version_file": "VERSION",
        },
        "version": "0.2.0",
    }


def valid_gateway_capabilities() -> str:
    return """### GH-005 owner-standing authorization and evidence

This exact target is covered by `owner-standing-branch-policy:v1`. Do not create or close a user-authored `gateway-authorization:v1` Issue and do not send `confirm_no_linked_issue_work`. The Apply executor derives linked-work safety from its complete live PR/Issue/workflow preflight and complete open-PR/Issue/workflow inventories.

### Verified target qualification

target repository ID `1463542177`, App ID `6081322`, installation ID `189590100`, Gateway commit `3a4c433942f0f35d253efb3114a7ec351d3f075b`, Skill version `0.2.0`. Qualification attestation SHA-256 is `1124867f3064f75e7d0c21f945eaa32fc9814b834626a3ecc4e07ed68b3fb1bd`. The exact verified permission map is `actions:write`, `administration:read`, `contents:write`, `issues:read`, `metadata:read`, and `pull_requests:read`;
"""


class ValidateRepoTests(unittest.TestCase):
    def run_validator(
        self, ledger: dict | str, *, skill_content: str | None = None, agent_content: str | None = None,
        gateway_config: dict | None = None, gateway_lock: dict | None = None, gateway_capabilities: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "planning").mkdir()
            (root / "scripts").mkdir()
            for relative in (
                "AGENTS.md",
                "README.md",
                "docs/ROADMAP.md",
                "docs/architecture/overview.md",
                "docs/operations/agent-execution-protocol.md",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("test fixture\n", encoding="utf-8")
            shutil.copy2(VALIDATOR, root / "scripts" / "validate_repo.py")
            content = ledger if isinstance(ledger, str) else json.dumps(ledger)
            skills = root / ".agents" / "skills" / "fixture-skill"
            skills.mkdir(parents=True)
            (skills / "SKILL.md").write_text(
                skill_content
                or "---\nname: fixture-skill\ndescription: Use this skill for fixture validation and test coverage.\n---\n\nInstructions.\n",
                encoding="utf-8",
            )
            agents = root / ".codex" / "agents"
            agents.mkdir(parents=True)
            (agents / "reviewer.toml").write_text(
                agent_content
                or 'sandbox_mode = "read-only"\ndeveloper_instructions = "Do not edit files."\n',
                encoding="utf-8",
            )
            (root / ".codex" / "config.toml").write_text(
                '[agents]\nenabled = true\nmax_concurrent_threads_per_session = 2\n\n'
                '[agents.reviewer]\ndescription = "Read-only fixture reviewer role."\n'
                'config_file = "./agents/reviewer.toml"\n',
                encoding="utf-8",
            )
            (root / "planning" / "WORK_ITEMS.json").write_text(content, encoding="utf-8")
            github = root / ".github"
            github.mkdir()
            (github / "agent-gateway.json").write_text(
                json.dumps(gateway_config or valid_gateway_config()), encoding="utf-8"
            )
            (github / "agent-gateway-skill.json").write_text(
                json.dumps(gateway_lock or valid_gateway_lock()), encoding="utf-8"
            )
            (github / "agent-capabilities.md").write_text(
                gateway_capabilities or valid_gateway_capabilities(), encoding="utf-8"
            )
            return subprocess.run(
                [sys.executable, str(root / "scripts" / "validate_repo.py")],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_accepts_aligned_gateway_pin_qualification_and_owner_policy(self) -> None:
        result = self.run_validator(valid_ledger())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("owner-standing capability catalog are aligned", result.stdout)

    def test_rejects_gateway_lock_ref_drift(self) -> None:
        lock = valid_gateway_lock()
        lock["source"]["ref"] = "f" * 40
        result = self.run_validator(valid_ledger(), gateway_lock=lock)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source.ref must match", result.stderr)

    def test_rejects_gateway_version_drift(self) -> None:
        lock = valid_gateway_lock()
        lock["version"] = "0.3.0"
        result = self.run_validator(valid_ledger(), gateway_lock=lock)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lock version must match", result.stderr)

    def test_rejects_stale_gateway_permission_map(self) -> None:
        capabilities = valid_gateway_capabilities().replace("`actions:write`", "`actions:read`")
        result = self.run_validator(valid_ledger(), gateway_capabilities=capabilities)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gateway permission map does not match", result.stderr)

    def test_rejects_extra_gateway_permission(self) -> None:
        capabilities = valid_gateway_capabilities().replace(
            "`pull_requests:read`;", "`pull_requests:read`, `deployments:read`;"
        )
        result = self.run_validator(valid_ledger(), gateway_capabilities=capabilities)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gateway permission map does not match", result.stderr)

    def test_rejects_stale_gateway_owner_policy(self) -> None:
        capabilities = valid_gateway_capabilities().replace("owner-standing-branch-policy:v1", "legacy-batch-policy")
        result = self.run_validator(valid_ledger(), gateway_capabilities=capabilities)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gateway capability catalog is stale or incomplete", result.stderr)

    def test_m2_m9_implementation_children_do_not_depend_on_aggregate_parents(self) -> None:
        ledger_path = SOURCE_ROOT / "planning" / "WORK_ITEMS.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        items = {item["id"]: item for item in ledger["items"]}

        aggregate_children = {
            "VP-0089": ("VP-0110", "VP-0111"),
            "VP-0090": ("VP-0097", "VP-0100"),
            "VP-0091": ("VP-0098", "VP-0099"),
            "VP-0092": ("VP-0101", "VP-0102", "VP-0103"),
            "VP-0093": ("VP-0104",),
            "VP-0094": ("VP-0105", "VP-0106"),
            "VP-0095": ("VP-0107", "VP-0108"),
            "VP-0096": ("VP-0109",),
        }
        for parent_id, child_ids in aggregate_children.items():
            self.assertIn(parent_id, items)
            for child_id in child_ids:
                self.assertIn(child_id, items)
                self.assertNotIn(parent_id, items[child_id]["depends_on"])

        expected_dependencies = {
            "VP-0097": ["VP-0088", "VP-0021", "VP-0024"],
            "VP-0100": ["VP-0097", "VP-0089"],
            "VP-0098": ["VP-0097"],
            "VP-0099": ["VP-0098"],
            "VP-0101": ["VP-0087", "VP-0089"],
            "VP-0102": ["VP-0087", "VP-0089"],
            "VP-0103": ["VP-0101", "VP-0102"],
            "VP-0104": ["VP-0088", "VP-0089", "VP-0092"],
            "VP-0105": ["VP-0088", "VP-0034"],
            "VP-0106": ["VP-0105", "VP-0034"],
            "VP-0107": ["VP-0088", "VP-0034"],
            "VP-0108": ["VP-0107", "VP-0034"],
            "VP-0109": ["VP-0092", "VP-0094", "VP-0095"],
            "VP-0110": ["VP-0088", "VP-0087"],
            "VP-0111": ["VP-0088", "VP-0110"],
        }
        for item_id, dependencies in expected_dependencies.items():
            self.assertCountEqual(items[item_id]["depends_on"], dependencies)

    def test_accepts_valid_ledger(self) -> None:
        result = self.run_validator(valid_ledger())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("validation passed", result.stdout)

    def test_rejects_custom_agent_with_write_access(self) -> None:
        result = self.run_validator(
            valid_ledger(),
            agent_content='sandbox_mode = "workspace-write"\ndeveloper_instructions = "Do not edit files."\n',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must use read-only sandbox mode", result.stderr)

    def test_rejects_skill_without_discovery_description(self) -> None:
        result = self.run_validator(
            valid_ledger(),
            skill_content="---\nname: fixture-skill\n---\n\nInstructions.\n",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires name and description", result.stderr)

    def test_rejects_invalid_json(self) -> None:
        result = self.run_validator("{not-json")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot read work ledger", result.stderr)

    def test_rejects_unknown_dependency(self) -> None:
        ledger = valid_ledger()
        ledger["items"][0]["depends_on"] = ["VP-MISSING"]
        result = self.run_validator(ledger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown dependency", result.stderr)

    def test_rejects_dependency_cycle(self) -> None:
        ledger = valid_ledger()
        ledger["items"].append(
            {
                **ledger["items"][0],
                "id": "VP-TEST-2",
                "status": "planned",
                "depends_on": ["VP-TEST-1"],
            }
        )
        ledger["items"][0]["depends_on"] = ["VP-TEST-2"]
        result = self.run_validator(ledger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dependency cycle", result.stderr)

    def test_done_task_requires_evidence(self) -> None:
        ledger = valid_ledger()
        ledger["items"][0]["status"] = "done"
        result = self.run_validator(ledger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must include evidence", result.stderr)

    def test_blocked_task_requires_reason(self) -> None:
        ledger = valid_ledger()
        ledger["items"][0]["status"] = "blocked"
        result = self.run_validator(ledger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must explain the blocker", result.stderr)

    def test_active_task_requires_completed_dependencies(self) -> None:
        ledger = valid_ledger()
        ledger["items"].append(
            {
                **ledger["items"][0],
                "id": "VP-TEST-2",
                "status": "planned",
                "depends_on": [],
            }
        )
        ledger["items"][0]["depends_on"] = ["VP-TEST-2"]
        result = self.run_validator(ledger)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incomplete dependencies", result.stderr)


if __name__ == "__main__":
    unittest.main()
