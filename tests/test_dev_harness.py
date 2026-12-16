"""End-to-end tests for the reusable dev-harness package."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "dev_harness.py"
SPEC = importlib.util.spec_from_file_location("dev_harness", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
dev_harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dev_harness)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class DevHarnessPackageTests(unittest.TestCase):
    def test_fresh_clone_routes_checks_by_changed_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "new"
            root.mkdir()
            _git(root, "init")
            _git(root, "config", "user.email", "test@example.com")
            _git(root, "config", "user.name", "Test")
            for name in ("ui", "api"):
                folder = root / "apps" / name
                folder.mkdir(parents=True)
                (folder / "package.json").write_text(json.dumps({"scripts": {"test": "exit 0"}}))
            dev_harness.init_project(target=root)
            policy = root / "dev-harness.json"
            cfg = json.loads(policy.read_text())
            self.assertEqual([r["cwd"] for r in cfg["check_rules"]], ["apps/api", "apps/ui"])
            for rule in cfg["check_rules"]:
                rule["commands"] = ["test -f marker"]
            policy.write_text(json.dumps(cfg))
            _git(root, "add", ".")
            _git(root, "commit", "-m", "initialize project")
            clone = Path(tmp) / "clone"
            _git(root, "clone", "--quiet", str(root), str(clone))
            _git(clone, "config", "user.email", "test@example.com")
            _git(clone, "config", "user.name", "Test")
            spec = dev_harness.create_spec(repo_root=clone, pr_id="P", title="change",
                                           level="B", allowed_files=["apps/", "notes"])
            def gate(*options):
                proc = subprocess.run(["python3", "-B", "tools/dev_harness.py", "gate", "--spec",
                                       spec["spec_path"], "--json", *options], cwd=clone,
                                      capture_output=True, text=True)
                result = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 0 if result["ok"] else 1)
                return result

            (clone / "notes").touch()
            _git(clone, "add", "notes")
            _git(clone, "commit", "-m", "notes")
            self.assertEqual(gate()["defects"][0]["code"], "NO_MATCHING_CHECKS")
            (clone / "apps/ui/marker").touch()
            _git(clone, "add", "apps/ui")
            _git(clone, "commit", "-m", "ui")
            self.assertEqual(gate()["status"], "CHECKS_PENDING")
            passed = gate("--run-checks")
            self.assertTrue(passed["ok"])
            self.assertEqual([c["cwd"] for c in passed["checks"]], ["apps/ui"])
            (clone / "apps/api/change").touch()
            _git(clone, "add", "apps/api")
            _git(clone, "commit", "-m", "api")
            failed = gate("--run-checks")
            self.assertEqual(failed["status"], "REJECTED")
            self.assertEqual([c["status"] for c in failed["checks"]], ["failed", "pending"])

    def test_empty_project_and_legacy_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev_harness.init_project(target=root)
            self.assertEqual(dev_harness._load_project_config(root)["check_rules"], [])
            (root / "dev-harness.json").unlink()
            legacy = root / ".harness/config.json"
            legacy.parent.mkdir(exist_ok=True)
            legacy.write_text(json.dumps({"required_commands": ["make verify"]}))
            dev_harness.init_project(target=root)
            self.assertEqual(dev_harness._load_project_config(root)["required_commands"], ["make verify"])

    def test_unknown_dependency_and_waiting_for_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "roadmap.json"
            upstream = {"pr_id": "A", "status": "PLANNED"}
            downstream = {"pr_id": "B", "status": "READY", "depends_on": ["A", "typo"]}
            path.write_text(json.dumps({"prs": [upstream, downstream]}))
            before = path.read_bytes()
            result = dev_harness.sync_roadmap(path)
            self.assertFalse(result["ok"])
            self.assertEqual(result["missing_dependencies"], [{"pr_id": "B", "upstream": "typo"}])
            self.assertEqual(before, path.read_bytes())
            downstream["depends_on"] = ["A"]
            path.write_text(json.dumps({"prs": [upstream, downstream]}))
            result = dev_harness.sync_roadmap(path)
            self.assertTrue(result["ok"])
            self.assertEqual(result["waiting_for_sha"], [{"pr_id": "B", "upstream": "A"}])
            self.assertEqual(result["invalidated_prs"], [])

    def test_end_to_end_init_spec_gate_sync_record_and_retro(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "sample-app"
            repo.mkdir()
            (repo / "pyproject.toml").write_text('[project]\nname = "sample"\ndependencies = ["pytest"]\n', encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.name", "Test")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "add", "pyproject.toml", "src/app.py")
            _git(repo, "commit", "-m", "initial")

            init_res = dev_harness.init_project(target=repo, name="sample-app")
            self.assertTrue(init_res["ok"])
            self.assertTrue((repo / "tools" / "dev_harness.py").is_file())
            self.assertTrue((repo / "dev-harness.json").is_file())
            self.assertTrue((repo / "AGENTS.md").is_file())
            self.assertTrue((repo / "docs" / "orchestrator-workflow.md").is_file())

            cfg = json.loads((repo / "dev-harness.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["required_commands"], ["python3 -m pytest -q"])
            self.assertIn(".harness/", (repo / ".gitignore").read_text(encoding="utf-8"))

            _git(repo, "add", "AGENTS.md", "docs/orchestrator-workflow.md", "tools/dev_harness.py", ".gitignore", "dev-harness.json")
            _git(repo, "commit", "-m", "chore: vendor dev-harness")
            base_sha = _git(repo, "rev-parse", "HEAD")

            spec_res = dev_harness.create_spec(
                repo_root=repo,
                pr_id="PR-01",
                title="Update add",
                level="C",
                allowed_files=["src/app.py"],
                blueprint_id="bp-sample",
            )
            spec_path = Path(spec_res["spec_path"])
            self.assertEqual(spec_res["spec"]["base_sha"], base_sha)

            (repo / "src" / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
            _git(repo, "add", "src/app.py")
            _git(repo, "commit", "-m", "feat: coerce ints")
            head_sha = _git(repo, "rev-parse", "HEAD")

            v1 = repo / ".harness" / "reviews" / "verdict_r1.json"
            v1.parent.mkdir(parents=True, exist_ok=True)
            v1.write_text(
                json.dumps(
                    {
                        "pr_id": "PR-01",
                        "round": 1,
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "verdict": "CHANGES_REQUESTED",
                        "scope_check": {"allowed_files_only": True, "redline_triggered": False},
                        "findings": [
                            {"id": "R1-P1-01", "severity": "P1", "category": "IMPLEMENTATION", "location": "src/app.py:2"}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res_r1 = dev_harness.evaluate_gate(spec_path=spec_path, verdict_path=v1, repo_root=repo)
            self.assertFalse(res_r1["ok"])
            self.assertEqual(res_r1["status"], "REJECTED")

            v2 = repo / ".harness" / "reviews" / "verdict_r2.json"
            v2.write_text(
                json.dumps(
                    {
                        "pr_id": "PR-01",
                        "round": 2,
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "verdict": "CHANGES_REQUESTED",
                        "scope_check": {"allowed_files_only": True, "redline_triggered": False},
                        "findings": [
                            {"id": "R1-P1-01", "severity": "P1", "category": "IMPLEMENTATION", "location": "src/app.py:2"}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res_stall = dev_harness.evaluate_gate(spec_path=spec_path, verdict_path=v2, repo_root=repo)
            self.assertFalse(res_stall["ok"])
            self.assertEqual(res_stall["status"], "STALLED")
            self.assertEqual(res_stall["route_to"], "ARCHITECT")

            v2_pass = repo / ".harness" / "reviews" / "verdict_r2_pass.json"
            v2_pass.write_text(
                json.dumps(
                    {
                        "pr_id": "PR-01",
                        "round": 2,
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "verdict": "PASS_SCOPED",
                        "scope_check": {"allowed_files_only": True, "redline_triggered": False},
                        "findings": [],
                    }
                ),
                encoding="utf-8",
            )
            config_path = repo / "dev-harness.json"
            for command, run_checks, expected in [
                ("exit 1", False, "CHECKS_PENDING"),
                ("exit 1", True, "REJECTED"),
                ("exit 0", True, "ACCEPTED"),
            ]:
                cfg["required_commands"] = [command]
                config_path.write_text(json.dumps(cfg))
                _git(repo, "add", "dev-harness.json")
                _git(repo, "commit", "--allow-empty", "-m", "configure checks")
                payload = json.loads(v2_pass.read_text())
                payload["head_sha"] = _git(repo, "rev-parse", "HEAD")
                v2_pass.write_text(json.dumps(payload))
                policy_spec = json.loads(spec_path.read_text())
                policy_spec.update(allowed_files=["src/app.py", "dev-harness.json"], owner_redline_approved=True)
                spec_path.write_text(json.dumps(policy_spec))
                res_pass = dev_harness.evaluate_gate(
                    spec_path=spec_path, verdict_path=v2_pass, repo_root=repo, run_checks=run_checks
                )
                self.assertEqual(res_pass["status"], expected)
                self.assertEqual(res_pass["ok"], expected == "ACCEPTED")
            self.assertTrue(res_pass["ok"])
            self.assertEqual(res_pass["status"], "ACCEPTED")

            spec = json.loads(spec_path.read_text())
            for level in ("A", "B"):
                spec["review_level"] = level
                preflight_spec = spec_path.with_name(f"preflight-{level}.json")
                preflight_spec.write_text(json.dumps(spec))
                pending = dev_harness.evaluate_gate(spec_path=preflight_spec, repo_root=repo)
                self.assertFalse(pending["ok"])
                self.assertEqual(pending["status"], "CHECKS_PENDING")

            dev_harness.record_run(spec_path=spec_path, outcome="STALLED", verdict_path=v1, repo_root=repo, tokens=900, duration_sec=20.0)
            dev_harness.record_run(spec_path=spec_path, outcome="MERGED", verdict_path=v2_pass, verdict_history=[str(v1)], repo_root=repo, tokens=1100, duration_sec=25.0)

            retro = dev_harness.retrospect_ledger(ledger_path=repo / ".harness" / "ledger" / "runs.jsonl", min_repeat=2)
            self.assertEqual(retro["total_runs"], 2)
            self.assertEqual(retro["accepted_runs"], 1)
            self.assertEqual(retro["proposals"][0]["ratchet_tier"], "TIER_1_CODE_GATE")

            # Verify existing AGENTS.md is never overwritten on init without --force
            agents_text = (repo / "AGENTS.md").read_text(encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Custom Existing Rules\n", encoding="utf-8")
            init_again = dev_harness.init_project(target=repo, force=False)
            self.assertIn("docs/AGENTS.harness-template.md", init_again["created"])
            self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "# Custom Existing Rules\n")
            self.assertTrue(len(agents_text.splitlines()) <= 300)


if __name__ == "__main__":
    unittest.main()
