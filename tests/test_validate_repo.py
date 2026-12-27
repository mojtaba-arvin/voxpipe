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
        "gateway_ref": "1adf15e1a814099b07c9430b4a83ce0162de8e26",
        "gateway_repository_id": 1485549376,
        "gateway_app_id": 6081322,
        "gateway_visibility": "public",
        "gateway_skill_version": "0.4.0",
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
            "ref": "1adf15e1a814099b07c9430b4a83ce0162de8e26",
            "path": "skills/github-agent-gateway/SKILL.md",
            "version_file": "VERSION",
        },
        "version": "0.4.0",
    }


def valid_gateway_capabilities() -> str:
    return """# Gateway capabilities
## GH-005
The registered operation is `rest.refs.delete`.
## GH-022
The registered operation is `gateway.instance.qualify`.
"""


def valid_gateway_status() -> str:
    return """# Gateway capability status

- Gateway commit: `1adf15e1a814099b07c9430b4a83ce0162de8e26`
- Skill version: `0.4.0`
- Target repository ID: `1463542177`
- App ID: `6081322`
- Installation ID: `189590100`
- GH-022 result: `GATEWAY_INSTANCE_QUALIFIED`
- Qualification attestation SHA-256 is `f8dd401b07073dcb2852f84a014ecc9d161596dcf06b6421e30a0e2c927b5bc2`
- Request ID `voxpipe-gh022-gh005-20261227-1307`
- Workflow run `52112768355`
- The exact verified permission map is `actions:read`, `administration:read`, `contents:write`, `issues:read`, `metadata:read`, and `pull_requests:read`.
- GH-005 state: `QUALIFIED_PENDING_OPERATIONAL_VERIFICATION`
"""



class ValidateRepoTests(unittest.TestCase):
    def run_validator(
        self, ledger: dict | str, *, skill_content: str | None = None, agent_content: str | None = None,
        gateway_config: dict | None = None, gateway_lock: dict | None = None, gateway_capabilities: str | None = None,
        gateway_status: str | None = None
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
            effective_gateway_config = gateway_config or valid_gateway_config()
            effective_gateway_lock = gateway_lock or valid_gateway_lock()
            effective_gateway_capabilities = gateway_capabilities or valid_gateway_capabilities()
            (github / "agent-gateway.json").write_text(
                json.dumps(effective_gateway_config), encoding="utf-8"
            )
            (github / "agent-gateway-skill.json").write_text(
                json.dumps(effective_gateway_lock), encoding="utf-8"
            )
            (github / "agent-capabilities.md").write_text(
                effective_gateway_capabilities, encoding="utf-8"
            )
            (github / "agent-capability-status.md").write_text(
                gateway_status or valid_gateway_status(), encoding="utf-8"
            )
            manifest_gateway = {
                "commit": effective_gateway_config["gateway_ref"],
                "skill_version": effective_gateway_config["gateway_skill_version"],
                "child_bundle": {
                    "source_commit": effective_gateway_config["gateway_ref"],
                    "skill_version": effective_gateway_config["gateway_skill_version"],
                },
            }
            (root / "bootstrap-manifest.json").write_text(
                json.dumps({"gateway": manifest_gateway}), encoding="utf-8"
            )
            return subprocess.run(
                [sys.executable, str(root / "scripts" / "validate_repo.py")],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_accepts_aligned_gateway_pin_qualification_and_capability_status(self) -> None:
        result = self.run_validator(valid_ledger())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GH-022 qualification and capability status are aligned", result.stdout)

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
        status = valid_gateway_status().replace("`actions:read`", "`actions:write`")
        result = self.run_validator(valid_ledger(), gateway_status=status)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gateway permission map does not match", result.stderr)

    def test_rejects_extra_gateway_permission(self) -> None:
        status = valid_gateway_status().replace(
            "`pull_requests:read`.", "`pull_requests:read`, `deployments:read`."
        )
        result = self.run_validator(valid_ledger(), gateway_status=status)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Gateway permission map does not match", result.stderr)

    def test_rejects_unqualified_gateway_branch_status(self) -> None:
        status = valid_gateway_status().replace(
            "QUALIFIED_PENDING_OPERATIONAL_VERIFICATION", "AVAILABLE_UNVERIFIED"
        )
        result = self.run_validator(valid_ledger(), gateway_status=status)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must distinguish qualified-pending", result.stderr)

    def test_rejects_missing_registered_gateway_capability(self) -> None:
        capabilities = valid_gateway_capabilities().replace("rest.refs.delete", "rest.refs.list")
        result = self.run_validator(valid_ledger(), gateway_capabilities=capabilities)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing the registered GH-005", result.stderr)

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
