#!/usr/bin/env python3
"""Zero-dependency CLI for the self-iterating dual-loop AI development harness."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Optional, Sequence

VALID_LEVELS = frozenset({"A", "B", "C"})
VALID_OUTCOMES = frozenset({"ACCEPTED", "MERGED", "BLOCKED", "STALLED", "EXHAUSTED", "REJECTED"})
ACTIVE_REVALIDATION_STATUSES = frozenset(
    {"VERIFIED", "READY_TO_MERGE", "IN_REVIEW", "CHANGES_REQUESTED", "RUNNING"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".dev-harness-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with open(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp_path.replace(path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return data


def _run_cmd(cwd: Path, cmd: Sequence[str]) -> tuple[int, str, str]:
    completed = subprocess.run(list(cmd), cwd=str(cwd), check=False, capture_output=True, text=True)
    return completed.returncode, completed.stdout, completed.stderr


def _run_git(repo_root: Path, *args: str) -> tuple[int, str, str]:
    return _run_cmd(repo_root, ["git", *args])


def _resolve_commit(repo_root: Path, ref: str) -> Optional[str]:
    rc, stdout, _ = _run_git(repo_root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    return stdout.strip() or None if rc == 0 else None


def _normalize_rel_path(raw: str, *, allow_dir_prefix: bool = False) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"Path entry must be string, got {type(raw).__name__}")
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned or cleaned.startswith("/") or ".." in Path(cleaned).parts:
        raise ValueError(f"Invalid relative path: {raw!r}")
    if cleaned.endswith("/") and not allow_dir_prefix:
        raise ValueError(f"Trailing slash not allowed here: {raw!r}")
    return cleaned


def _matches_allowed(rel_path: str, allowed_patterns: Sequence[str]) -> bool:
    for pattern in allowed_patterns:
        if pattern.endswith("/"):
            if rel_path.startswith(pattern):
                return True
        elif rel_path == pattern:
            return True
    return False


def _package_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _detect_stack_commands(target: Path) -> list[str]:
    commands: list[str] = []
    pyproject = target / "pyproject.toml"
    reqs = target / "requirements.txt"
    if pyproject.is_file() or reqs.is_file() or (target / "tests").is_dir():
        text = ""
        if pyproject.is_file():
            text += pyproject.read_text(encoding="utf-8", errors="ignore")
        if reqs.is_file():
            text += reqs.read_text(encoding="utf-8", errors="ignore")
        if "pytest" in text.lower():
            commands.append("python3 -m pytest -q")
        elif any((target / "tests").glob("test*.py")):
            commands.append("python3 -m unittest discover -s tests")

    pkg_json = target / "package.json"
    if pkg_json.is_file():
        try:
            scripts = json.loads(pkg_json.read_text(encoding="utf-8")).get("scripts") or {}
        except json.JSONDecodeError:
            scripts = {}
        for name in ("typecheck", "lint", "test", "build"):
            script_val = str(scripts.get(name) or "")
            if script_val and "no test specified" not in script_val:
                commands.append("npm test" if name == "test" else f"npm run {name}")

    if (target / "Cargo.toml").is_file():
        commands.append("cargo test")
    if (target / "go.mod").is_file():
        commands.append("go test ./...")
    return commands


def _discover_rules(root: Path) -> list[dict[str, Any]]:
    rules = []
    ignored = {"node_modules", "target", "build", "dist", "vendor", "Pods", "venv", "__pycache__"}
    for dirname, dirs, files in os.walk(root):
        directory = Path(dirname)
        relative = directory.relative_to(root)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ignored
                         and not (directory / d).is_symlink()) if len(relative.parts) < 3 else []
        if not relative.parts or not set(files).intersection(
            {"Cargo.toml", "package.json", "pyproject.toml", "requirements.txt", "go.mod"}
        ):
            continue
        commands = _detect_stack_commands(directory)
        if commands:
            cwd = relative.as_posix()
            rules.append({"paths": [cwd + "/"], "cwd": cwd, "commands": commands})
    return rules


def _check_plan(root: Path, cfg: dict[str, Any], changes: list[str]) -> list[dict[str, Any]]:
    rules = cfg.get("check_rules", [])
    if not isinstance(rules, list):
        raise ValueError("check_rules must be a list")
    plan: dict[tuple[str, str], dict[str, Any]] = {}
    for index, rule in enumerate([{"cwd": ".", "commands": cfg.get("required_commands", [])}] + rules):
        if not isinstance(rule, dict):
            raise ValueError("check rule must be an object")
        paths = rule.get("paths")
        if paths is None and index > 0:
            raise ValueError("check rule requires paths")
        if paths is not None:
            if not isinstance(paths, list) or not paths:
                raise ValueError("paths must be a non-empty list")
            paths = [_normalize_rel_path(path, allow_dir_prefix=True) for path in paths]
        commands = rule.get("commands")
        if not isinstance(commands, list) or any(not isinstance(cmd, str) or not cmd.strip() for cmd in commands):
            raise ValueError("commands must be a list of non-empty strings")
        cwd = _normalize_rel_path(rule.get("cwd", "."))
        if paths is not None and not any(_matches_allowed(path, paths) for path in changes):
            continue
        directory = (root / cwd).resolve()
        if not directory.is_relative_to(root) or not directory.is_dir():
            raise ValueError(f"Invalid check directory: {cwd}")
        for cmd in commands:
            check = plan.setdefault((cwd, cmd), {"cwd": cwd, "command": cmd, "status": "pending", "rules": []})
            check["rules"].append("global" if paths is None else paths)
    return list(plan.values())


def _append_gitignore_entries(target: Path, entries: Sequence[str]) -> bool:
    gitignore = target / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
    existing_lines = {line.strip() for line in existing.splitlines() if line.strip()}
    missing = [item for item in entries if item not in existing_lines]
    if not missing:
        return False
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    addition = "# dev-harness local specs, reviews, and run ledger\n" + "\n".join(missing) + "\n"
    _atomic_write_text(gitignore, existing + prefix + addition)
    return True


def init_project(
    *,
    target: Path,
    name: Optional[str] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Initialize self-iterating dev-harness files into a target project."""
    target = target.resolve()
    if not target.is_dir():
        raise ValueError(f"Target directory does not exist: {target}")

    pkg = _package_root()
    project_name = (name or target.name).strip() or "project"
    created: list[str] = []
    skipped: list[str] = []

    vendored_tool = target / "tools" / "dev_harness.py"
    if force or not vendored_tool.exists():
        vendored_tool.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(__file__).resolve(), vendored_tool)
        vendored_tool.chmod(0o755)
        created.append("tools/dev_harness.py")
    else:
        skipped.append("tools/dev_harness.py")

    cfg_path = target / "dev-harness.json"
    legacy = target / ".harness" / "config.json"
    if force or not cfg_path.exists():
        cfg = {
            "project_name": project_name,
            "redline_paths": ["AGENTS.md", ".github/workflows/", "tools/dev_harness.py"],
            "forbidden_prefixes": [".harness/", ".codex/", ".env"],
            "forbidden_suffixes": [".sqlite", ".sqlite3", ".duckdb"],
            "doc_line_caps": {"AGENTS.md": 300},
            "forbidden_diff_regexes": [],
            "required_commands": _detect_stack_commands(target),
            "check_rules": _discover_rules(target),
        }
        if legacy.is_file() and not force:
            cfg = _load_json(legacy)
            cfg.setdefault("allow_no_checks", not cfg.get("required_commands") and not cfg.get("check_rules"))
        _atomic_write_text(cfg_path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        created.append("dev-harness.json")
    else:
        skipped.append("dev-harness.json")

    agents_tmpl = pkg / "templates" / "AGENTS.md.tmpl"
    agents_src = agents_tmpl.read_text(encoding="utf-8") if agents_tmpl.is_file() else "# AGENTS.md\n"
    agents_dest = target / "AGENTS.md"
    if not agents_dest.exists() or force:
        _atomic_write_text(agents_dest, agents_src)
        created.append("AGENTS.md")
    else:
        alt_dest = target / "docs" / "AGENTS.harness-template.md"
        _atomic_write_text(alt_dest, agents_src)
        created.append("docs/AGENTS.harness-template.md")
        skipped.append("AGENTS.md (kept existing)")

    wf_tmpl = pkg / "templates" / "orchestrator-workflow.md"
    wf_dest = target / "docs" / "orchestrator-workflow.md"
    if wf_tmpl.is_file() and (force or not wf_dest.exists()):
        _atomic_write_text(wf_dest, wf_tmpl.read_text(encoding="utf-8"))
        created.append("docs/orchestrator-workflow.md")
    elif wf_dest.exists():
        skipped.append("docs/orchestrator-workflow.md")

    if _append_gitignore_entries(target, (".harness/", ".codex/")):
        created.append(".gitignore (updated)")

    return {
        "ok": True,
        "target": str(target),
        "project_name": project_name,
        "created": created,
        "skipped": skipped,
    }


def create_spec(
    *,
    repo_root: Path,
    pr_id: str,
    title: str,
    level: str,
    allowed_files: Sequence[str],
    blueprint_id: str = "bp-default",
    out_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate a scoped pr_task_spec.json anchored at current HEAD."""
    repo_root = repo_root.resolve()
    norm_level = level.strip().upper()
    if norm_level not in VALID_LEVELS:
        raise ValueError(f"Unsupported review level: {level!r}")
    norm_allowed = [_normalize_rel_path(item, allow_dir_prefix=True) for item in allowed_files]
    base_sha = _resolve_commit(repo_root, "HEAD") or "UNBORN"

    spec = {
        "blueprint_id": blueprint_id,
        "pr_id": pr_id.strip(),
        "title": title.strip(),
        "review_level": norm_level,
        "base_sha": base_sha,
        "allowed_files": norm_allowed,
        "out_of_scope": [],
        "invariants": [],
        "required_negative_tests": [],
        "redline_flags": {
            "touches_auth_or_governance_admission": False,
            "touches_live_runtime_or_deploy": False,
        },
    }
    dest = out_path or (repo_root / ".harness" / "specs" / f"{pr_id.strip()}.json")
    _atomic_write_text(dest, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "spec_path": str(dest), "spec": spec}


def _load_project_config(repo_root: Path) -> dict[str, Any]:
    cfg_path = repo_root / "dev-harness.json"
    if not cfg_path.is_file():
        cfg_path = repo_root / ".harness" / "config.json"
    if cfg_path.is_file():
        return _load_json(cfg_path)
    return {
        "redline_paths": ["AGENTS.md", ".github/workflows/", "tools/dev_harness.py"],
        "forbidden_prefixes": [".harness/", ".codex/"],
        "forbidden_suffixes": [".sqlite", ".sqlite3", ".duckdb"],
        "doc_line_caps": {"AGENTS.md": 300},
        "forbidden_diff_regexes": [],
        "required_commands": [],
    }


def _load_verdict_history(
    verdict_path: Path,
    current_verdict: dict[str, Any],
    explicit_history: Optional[Sequence[str]],
) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    if explicit_history:
        for raw in explicit_history:
            p = Path(raw).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Explicit verdict history file not found: {raw}")
            if p != verdict_path.resolve():
                history.append(_load_json(p))
        history.sort(key=lambda item: int(item.get("round") or 0))
        return history
    current_round = int(current_verdict.get("round") or 1)
    for r in range(1, current_round):
        candidate = verdict_path.parent / f"verdict_r{r}.json"
        if candidate.is_file() and candidate.resolve() != verdict_path.resolve():
            history.append(_load_json(candidate))
    return history


def _blocking_findings(verdict: dict[str, Any]) -> list[dict[str, Any]]:
    if "findings" not in verdict:
        return []
    raw = verdict.get("findings")
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise ValueError("verdict.findings must be a list of objects")
    return [item for item in raw if str(item.get("severity") or "").strip().upper() in {"P0", "P1", "P2"}]


def _finding_sig(finding: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(finding.get("severity") or "").strip().upper(),
        str(finding.get("category") or "").strip().upper(),
        str(finding.get("location") or "").strip(),
    )


def evaluate_gate(
    *,
    spec_path: Path,
    verdict_path: Optional[Path] = None,
    verdict_history: Optional[Sequence[str]] = None,
    repo_root: Optional[Path] = None,
    head_ref: str = "HEAD",
    run_checks: bool = False,
) -> dict[str, Any]:
    """Enforce allowed_files scope, clean worktree, config redlines, doc caps, and C-review SHA/stall rules."""
    resolved_root = (repo_root or Path.cwd()).resolve()
    cfg = _load_project_config(resolved_root)
    spec = _load_json(spec_path)
    defects: list[dict[str, str]] = []

    pr_id = str(spec.get("pr_id") or "").strip()
    blueprint_id = str(spec.get("blueprint_id") or "").strip()
    review_level = str(spec.get("review_level") or "").strip().upper()
    raw_base = str(spec.get("base_sha") or "").strip()
    raw_allowed = spec.get("allowed_files")

    if not pr_id or not blueprint_id or review_level not in VALID_LEVELS or not raw_base:
        return {
            "ok": False,
            "status": "BLOCKED",
            "route_to": "ARCHITECT",
            "defects": [{"code": "INVALID_SPEC", "detail": "Missing required spec fields"}],
        }
    if not isinstance(raw_allowed, list) or not raw_allowed:
        return {
            "ok": False,
            "status": "BLOCKED",
            "route_to": "ARCHITECT",
            "defects": [{"code": "INVALID_SPEC", "detail": "allowed_files must be a non-empty list"}],
        }
    try:
        allowed_patterns = [_normalize_rel_path(item, allow_dir_prefix=True) for item in raw_allowed]
    except ValueError as exc:
        return {
            "ok": False,
            "status": "BLOCKED",
            "route_to": "ARCHITECT",
            "defects": [{"code": "INVALID_SPEC", "detail": str(exc)}],
        }

    base_sha = _resolve_commit(resolved_root, raw_base)
    head_sha = _resolve_commit(resolved_root, head_ref)
    if not base_sha or not head_sha:
        return {
            "ok": False,
            "status": "BLOCKED",
            "route_to": "ARCHITECT",
            "defects": [{"code": "INVALID_GIT_REF", "detail": f"Cannot resolve base={raw_base!r} or head={head_ref!r}"}],
        }

    rc_anc, _, _ = _run_git(resolved_root, "merge-base", "--is-ancestor", base_sha, head_sha)
    if rc_anc != 0:
        return {
            "ok": False, "status": "REJECTED", "route_to": "DEVELOPER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "base_sha": base_sha, "head_sha": head_sha, "changed_files": [],
            "defects": [{"code": "BASE_NOT_ANCESTOR", "detail": f"base_sha {base_sha} is not an ancestor of {head_sha}"}],
        }

    rc_st, st_out, _ = _run_git(resolved_root, "status", "--porcelain", "--untracked-files=no")
    if rc_st != 0 or st_out.strip():
        defects.append({"code": "DIRTY_WORKTREE", "detail": "Tracked working-tree has uncommitted changes"})
    rc_ut, ut_out, _ = _run_git(resolved_root, "ls-files", "--others", "--exclude-standard")
    if rc_ut != 0 or ut_out.strip():
        defects.append({"code": "UNTRACKED_FILES", "detail": "Unignored untracked files exist"})

    rc_df, df_out, _ = _run_git(resolved_root, "-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", f"{base_sha}..{head_sha}")
    if rc_df != 0:
        return {"ok": False, "status": "BLOCKED", "route_to": "ARCHITECT", "defects": [{"code": "GIT_DIFF_FAILED", "detail": "git diff failed"}]}
    changed_files = sorted(line.strip() for line in df_out.splitlines() if line.strip())
    if not changed_files:
        defects.append({"code": "EMPTY_DIFF", "detail": "No committed changes in range"})

    out_of_scope = [path for path in changed_files if not _matches_allowed(path, allowed_patterns)]
    if out_of_scope:
        defects.append({"code": "OUT_OF_ALLOWED_FILES", "detail": ", ".join(out_of_scope)})

    forbidden_prefixes = tuple(cfg.get("forbidden_prefixes") or ())
    forbidden_suffixes = tuple(cfg.get("forbidden_suffixes") or ())
    forbidden_hits = [
        p for p in changed_files
        if any(p.startswith(pfx) for pfx in forbidden_prefixes)
        or Path(p).name == ".env" or Path(p).name.startswith(".env.")
        or p.endswith(forbidden_suffixes)
    ]
    if forbidden_hits:
        defects.append({"code": "FORBIDDEN_ARTIFACT_PATH", "detail": ", ".join(forbidden_hits)})

    doc_caps = cfg.get("doc_line_caps") if isinstance(cfg.get("doc_line_caps"), dict) else {}
    for rel_doc, max_lines in doc_caps.items():
        doc_path = resolved_root / str(rel_doc)
        if doc_path.is_file() and isinstance(max_lines, int):
            line_count = len(doc_path.read_text(encoding="utf-8").splitlines())
            if line_count > max_lines:
                defects.append({"code": "DOC_LINE_CAP_EXCEEDED", "detail": f"{rel_doc}: {line_count} > {max_lines}"})

    redlines: list[str] = []
    flags = spec.get("redline_flags") if isinstance(spec.get("redline_flags"), dict) else {}
    if flags.get("touches_auth_or_governance_admission") is True:
        redlines.append("redline_flags.touches_auth_or_governance_admission=true")
    if flags.get("touches_live_runtime_or_deploy") is True:
        redlines.append("redline_flags.touches_live_runtime_or_deploy=true")
    redline_patterns = ("dev-harness.json", *tuple(cfg.get("redline_paths") or ()))
    redline_hits = [p for p in changed_files if _matches_allowed(p, redline_patterns)]
    if redline_hits:
        redlines.append("redline_paths:" + ",".join(redline_hits))
    regexes = [re.compile(r) for r in (cfg.get("forbidden_diff_regexes") or ()) if isinstance(r, str) and r]
    if regexes and changed_files:
        rc_d, diff_txt, _ = _run_git(resolved_root, "-c", "core.quotePath=false", "diff", "--no-renames", "-U0", f"{base_sha}..{head_sha}", "--", *changed_files)
        if rc_d == 0:
            for line in diff_txt.splitlines():
                if line.startswith("+") and not line.startswith("+++ "):
                    if any(rx.search(line[1:]) for rx in regexes):
                        redlines.append("forbidden_diff_regex_matched")
                        break

    if redlines and spec.get("owner_redline_approved") is not True:
        defects.append({"code": "REDLINE_TRIGGERED", "detail": "; ".join(redlines)})
        return {
            "ok": False, "status": "BLOCKED", "route_to": "OWNER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "base_sha": base_sha, "head_sha": head_sha, "changed_files": changed_files, "defects": defects,
        }

    try:
        checks = _check_plan(resolved_root, cfg, changed_files)
    except ValueError as exc:
        return {"ok": False, "status": "BLOCKED", "route_to": "ARCHITECT",
                "defects": [{"code": "INVALID_CHECK_RULE", "detail": str(exc)}]}
    if run_checks and not defects:
        for check in checks:
            cmd = check["command"]
            rc_c, out_c, err_c = _run_cmd(resolved_root / check["cwd"], ["sh", "-c", cmd])
            check["status"] = "failed" if rc_c else "passed"
            if rc_c:
                defects.append({"code": "CHECK_COMMAND_FAILED", "detail": f"{cmd} (rc={rc_c}): {(err_c or out_c).strip()[:240]}"})
                break

    if defects:
        return {
            "ok": False, "status": "REJECTED", "route_to": "DEVELOPER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "base_sha": base_sha, "head_sha": head_sha, "changed_files": changed_files, "checks": checks, "defects": defects,
        }

    if not checks and (resolved_root / "dev-harness.json").is_file() and cfg.get("allow_no_checks") is not True:
        return {"ok": False, "status": "BLOCKED", "route_to": "ARCHITECT", "checks": [],
                "defects": [{"code": "NO_MATCHING_CHECKS", "detail": "Configure checks for these changes"}]}
    pending_checks = bool(checks) and not run_checks
    success = {
        "ok": not pending_checks,
        "status": "CHECKS_PENDING" if pending_checks else "ACCEPTED",
        "route_to": "DEVELOPER" if pending_checks else None,
        "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
        "base_sha": base_sha, "head_sha": head_sha, "changed_files": changed_files, "checks": checks,
        "defects": [],
    }
    if review_level != "C":
        return success

    if verdict_path is None or not verdict_path.is_file():
        return {
            "ok": False, "status": "BLOCKED", "route_to": "REVIEWER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "base_sha": base_sha, "head_sha": head_sha, "changed_files": changed_files, "checks": checks,
            "defects": [{"code": "MISSING_C_VERDICT", "detail": "C-level PR requires verdict JSON"}],
        }

    verdict = _load_json(verdict_path)
    if str(verdict.get("pr_id") or "").strip() != pr_id:
        defects.append({"code": "VERDICT_PR_MISMATCH", "detail": "Verdict pr_id mismatch"})
    if str(verdict.get("base_sha") or "").strip() != base_sha:
        defects.append({"code": "VERDICT_BASE_SHA_MISMATCH", "detail": "Verdict base_sha mismatch"})
    if str(verdict.get("head_sha") or "").strip() != head_sha:
        defects.append({"code": "STALE_VERDICT_SHA", "detail": f"Verdict head_sha != actual {head_sha}"})
    scope_check = verdict.get("scope_check") if isinstance(verdict.get("scope_check"), dict) else {}
    if scope_check.get("allowed_files_only") is not True:
        defects.append({"code": "VERDICT_SCOPE_FAILED", "detail": "scope_check.allowed_files_only is not true"})
    if scope_check.get("docs_and_changelog_synced") is False:
        defects.append({"code": "VERDICT_DOCS_NOT_SYNCED", "detail": "scope_check.docs_and_changelog_synced is false"})
    if scope_check.get("module_line_limit_ok") is False:
        defects.append({"code": "VERDICT_LINE_LIMIT_FAILED", "detail": "scope_check.module_line_limit_ok is false"})
    if scope_check.get("redline_triggered") is True and spec.get("owner_redline_approved") is not True:
        defects.append({"code": "REDLINE_TRIGGERED", "detail": "Verdict reported redline_triggered=true"})
    try:
        blocking = _blocking_findings(verdict)
    except ValueError as exc:
        defects.append({"code": "INVALID_VERDICT_FINDINGS", "detail": str(exc)})
        blocking = []
    try:
        history = _load_verdict_history(verdict_path, verdict, verdict_history)
    except FileNotFoundError as exc:
        defects.append({"code": "MISSING_VERDICT_HISTORY", "detail": str(exc)})
        history = []
    if defects:
        return {
            "ok": False, "status": "BLOCKED", "route_to": "REVIEWER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "base_sha": base_sha, "head_sha": head_sha, "changed_files": changed_files, "checks": checks, "defects": defects,
        }

    verdict_status = str(verdict.get("verdict") or "").strip().upper()
    current_round = int(verdict.get("round") or 1)

    if blocking or verdict_status != "PASS_SCOPED":
        if verdict_status == "BLOCKED_ESCALATE" or current_round >= 3:
            return {
                "ok": False, "status": "EXHAUSTED", "route_to": "OWNER",
                "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
                "round": current_round, "base_sha": base_sha, "head_sha": head_sha,
                "changed_files": changed_files, "checks": checks,
                "defects": [{"code": "REVIEW_ROUNDS_EXHAUSTED", "detail": f"round={current_round}, blocking={len(blocking)}"}],
            }
        if verdict_status == "DESIGN_REJECTED" or any(str(i.get("route_to") or "").upper() == "ARCHITECT" for i in blocking):
            return {
                "ok": False, "status": "BLOCKED", "route_to": "ARCHITECT",
                "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
                "round": current_round, "base_sha": base_sha, "head_sha": head_sha,
                "changed_files": changed_files, "checks": checks,
                "defects": [{"code": "DESIGN_OR_CONTRACT_DEFECT", "detail": f"blocking={len(blocking)}"}],
            }
        if current_round >= 2 and history and blocking:
            prev_blocking = _blocking_findings(history[-1])
            prev_ids = {str(i.get("id") or "").strip() for i in prev_blocking if i.get("id")}
            curr_ids = {str(i.get("id") or "").strip() for i in blocking if i.get("id")}
            prev_sigs = {_finding_sig(i) for i in prev_blocking}
            curr_sigs = {_finding_sig(i) for i in blocking}
            if (prev_ids & curr_ids) or (prev_sigs & curr_sigs) or (len(blocking) >= len(prev_blocking) > 0):
                return {
                    "ok": False, "status": "STALLED", "route_to": "ARCHITECT",
                    "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
                    "round": current_round, "base_sha": base_sha, "head_sha": head_sha,
                    "changed_files": changed_files, "checks": checks,
                    "defects": [{"code": "STALLED_IDENTICAL_OR_NON_DECREASING_DEFECTS", "detail": f"round={current_round}"}],
                }
        return {
            "ok": False, "status": "REJECTED", "route_to": "DEVELOPER",
            "pr_id": pr_id, "blueprint_id": blueprint_id, "review_level": review_level,
            "round": current_round, "base_sha": base_sha, "head_sha": head_sha,
            "changed_files": changed_files, "checks": checks,
            "defects": [{"code": "CHANGES_REQUESTED", "detail": f"verdict={verdict_status}, blocking={len(blocking)}"}],
        }

    return {**success, "round": current_round}


def sync_roadmap(roadmap_path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Selectively invalidate non-merged downstream PRs when upstream SHAs change."""
    roadmap = _load_json(roadmap_path)
    prs = roadmap.get("prs")
    if not isinstance(prs, list):
        raise ValueError("roadmap_state.json missing 'prs' list")
    by_id = {str(e["pr_id"]): e for e in prs if isinstance(e, dict) and e.get("pr_id")}
    missing = []
    waiting = []
    for pr_id, entry in by_id.items():
        if str(entry.get("status") or "").upper() in {"MERGED", "ABANDONED"}:
            continue
        dependencies = entry.get("depends_on")
        for dependency in dependencies if isinstance(dependencies, list) else []:
            up_id = str(dependency)
            upstream = by_id.get(up_id)
            edge = {"pr_id": pr_id, "upstream": up_id}
            if upstream is None:
                missing.append(edge)
            elif not (upstream.get("merge_sha") or upstream.get("head_sha")):
                waiting.append(edge)

    result = {"ok": not missing, "missing_dependencies": missing, "waiting_for_sha": waiting,
              "invalidated_prs": [], "total_prs": len(prs), "dry_run": dry_run}
    if missing:
        return result

    invalidated: list[str] = []
    changed = True
    while changed:
        changed = False
        for entry in prs:
            if not isinstance(entry, dict):
                continue
            pr_id = str(entry.get("pr_id") or "")
            status = str(entry.get("status") or "").upper()
            if status in {"MERGED", "ABANDONED", "NEEDS_REVALIDATION"}:
                continue
            deps = entry.get("depends_on") if isinstance(entry.get("depends_on"), list) else []
            dep_shas = entry.get("depends_on_shas") if isinstance(entry.get("depends_on_shas"), dict) else {}
            reasons: list[str] = []
            for up_raw in deps:
                up_id = str(up_raw)
                up = by_id.get(up_id)
                if up is None:
                    continue
                up_status = str(up.get("status") or "").upper()
                up_sha = str(up.get("merge_sha") or up.get("head_sha") or "").strip()
                rec_sha = str(dep_shas.get(up_id) or "").strip()
                if up_status == "NEEDS_REVALIDATION":
                    reasons.append(f"{up_id}:NEEDS_REVALIDATION")
                elif rec_sha and up_sha and rec_sha != up_sha:
                    reasons.append(f"{up_id}:SHA_CHANGED")
            if reasons and status in ACTIVE_REVALIDATION_STATUSES:
                entry["status"] = "NEEDS_REVALIDATION"
                entry["invalidated_by"] = sorted(set(reasons))
                invalidated.append(pr_id)
                changed = True
    if invalidated and not dry_run:
        _atomic_write_text(roadmap_path, json.dumps(roadmap, ensure_ascii=False, indent=2) + "\n")
    result["invalidated_prs"] = invalidated
    return result


def record_run(
    *,
    spec_path: Path,
    outcome: str,
    verdict_path: Optional[Path] = None,
    verdict_history: Optional[Sequence[str]] = None,
    ledger_path: Optional[Path] = None,
    repo_root: Optional[Path] = None,
    tokens: Optional[int] = None,
    duration_sec: Optional[float] = None,
    human_override_reason: Optional[str] = None,
) -> dict[str, Any]:
    """Append one structured PR execution entry to runs.jsonl."""
    norm_outcome = outcome.strip().upper()
    if norm_outcome not in VALID_OUTCOMES:
        raise ValueError(f"Unsupported outcome: {outcome!r}")
    resolved_root = (repo_root or Path.cwd()).resolve()
    spec = _load_json(spec_path)
    target_ledger = ledger_path or (resolved_root / ".harness" / "ledger" / "runs.jsonl")
    rounds = 0
    defects_logged: list[dict[str, str]] = []
    if verdict_path is not None:
        if not verdict_path.is_file():
            raise FileNotFoundError(f"Verdict file not found: {verdict_path}")
        curr = _load_json(verdict_path)
        rounds = int(curr.get("round") or 1)
        for v in _load_verdict_history(verdict_path, curr, verdict_history) + [curr]:
            for item in _blocking_findings(v):
                defects_logged.append(
                    {
                        "round": str(v.get("round") or ""),
                        "severity": str(item.get("severity") or "").upper(),
                        "category": str(item.get("category") or "UNKNOWN").upper(),
                        "location": str(item.get("location") or ""),
                    }
                )
    entry = {
        "ts": _utc_now_iso(),
        "blueprint_id": str(spec.get("blueprint_id") or ""),
        "pr_id": str(spec.get("pr_id") or ""),
        "review_level": str(spec.get("review_level") or "").upper(),
        "outcome": norm_outcome,
        "rounds": rounds,
        "defects": defects_logged,
        "tokens": tokens,
        "duration_sec": duration_sec,
        "human_override_reason": human_override_reason,
    }
    target_ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(target_ledger, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "ledger_path": str(target_ledger), "entry": entry}


def _ratchet_recommendation(category: str) -> tuple[str, str]:
    cat = category.upper()
    if any(k in cat for k in ("IMPLEMENTATION", "BOUNDARY", "ASSERT", "SCHEMA", "SCOPE", "TYPE")):
        return ("TIER_1_CODE_GATE", "Add a deterministic static check or negative regression test.")
    if any(k in cat for k in ("TOOL", "CLI", "COMMAND", "SHELL")):
        return ("TIER_2_TOOL_OR_SKILL", "Wrap multi-step failure-prone commands into a narrow validated tool or SKILL.md.")
    if any(k in cat for k in ("DESIGN", "CONTRACT", "ARCHITECTURE", "DOC")):
        return ("TIER_3_RULE_COMPACTION", "Clarify architectural boundary in-place in AGENTS.md within line cap.")
    return ("TIER_4_ENTROPY_GC", "Run /simplify-codebase Survey and /ponytail-debt to prune redundant complexity.")


def retrospect_ledger(
    *,
    ledger_path: Path,
    last: Optional[int] = None,
    min_repeat: int = 2,
) -> dict[str, Any]:
    """Analyze runs.jsonl and generate ranked 4-tier Meta-PR evolution proposals."""
    if not ledger_path.is_file():
        return {
            "ok": True, "total_runs": 0, "accepted_runs": 0, "first_pass_rate": 0.0,
            "stalled_runs": 0, "cost_per_accepted_pr": {"tokens": None, "duration_sec": None}, "proposals": [],
        }
    records = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if last is not None:
        records = [] if last <= 0 else records[-last:]
    total = len(records)
    accepted = [r for r in records if r.get("outcome") in {"ACCEPTED", "MERGED"}]
    first_pass = [r for r in accepted if int(r.get("rounds") or 0) <= 1]
    stalled = [r for r in records if r.get("outcome") == "STALLED"]
    token_vals = [float(r["tokens"]) for r in accepted if isinstance(r.get("tokens"), (int, float)) and not isinstance(r.get("tokens"), bool)]
    dur_vals = [float(r["duration_sec"]) for r in accepted if isinstance(r.get("duration_sec"), (int, float)) and not isinstance(r.get("duration_sec"), bool)]

    counts: Counter[tuple[str, str]] = Counter()
    for r in records:
        seen: set[tuple[str, str]] = set()
        for d in r.get("defects") or []:
            if isinstance(d, dict):
                cat = str(d.get("category") or "UNKNOWN").upper()
                area = str(d.get("location") or "*").split(":", 1)[0].split("/", 1)[0] or "*"
                seen.add((cat, area))
        for k in seen:
            counts[k] += 1

    proposals = []
    for (cat, area), occ in counts.most_common():
        if occ < min_repeat:
            continue
        tier, action = _ratchet_recommendation(cat)
        proposals.append({"category": cat, "area": area, "occurrences": occ, "ratchet_tier": tier, "recommended_action": action})

    return {
        "ok": True,
        "total_runs": total,
        "accepted_runs": len(accepted),
        "first_pass_rate": round(len(first_pass) / total, 4) if total else 0.0,
        "stalled_runs": len(stalled),
        "cost_per_accepted_pr": {
            "tokens": round(sum(token_vals) / len(token_vals), 2) if token_vals else None,
            "duration_sec": round(sum(dur_vals) / len(dur_vals), 2) if dur_vals else None,
        },
        "proposals": proposals,
    }


def render_retro_markdown(report: dict[str, Any]) -> str:
    cost = report["cost_per_accepted_pr"]
    lines = [
        "# Dev Harness Retrospective",
        "",
        f"- Total runs: `{report['total_runs']}` | Accepted: `{report['accepted_runs']}` | First-pass rate: `{report['first_pass_rate']:.1%}` | Stalled: `{report['stalled_runs']}`",
        f"- Cost per accepted PR: tokens=`{cost['tokens']}`, duration_sec=`{cost['duration_sec']}`",
        "",
        "## Meta-PR Evolution Proposals",
    ]
    proposals = report.get("proposals") or []
    if not proposals:
        lines.append("- No repeated defect patterns met threshold.")
    else:
        for p in proposals:
            lines.append(f"- **[{p['ratchet_tier']}]** `{p['category']}` (`{p['area']}`, x{p['occurrences']}): {p['recommended_action']}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Bootstrap dev-harness into a target project")
    p_init.add_argument("--target", type=Path, default=Path.cwd())
    p_init.add_argument("--name", default=None)
    p_init.add_argument("--force", action="store_true")
    p_init.add_argument("--json", action="store_true")

    p_spec = sub.add_parser("new-spec", help="Generate scoped pr_task_spec.json")
    p_spec.add_argument("--repo-root", type=Path, default=Path.cwd())
    p_spec.add_argument("--pr-id", required=True)
    p_spec.add_argument("--title", required=True)
    p_spec.add_argument("--level", choices=("A", "B", "C"), required=True)
    p_spec.add_argument("--allowed", nargs="+", required=True)
    p_spec.add_argument("--blueprint", default="bp-default")
    p_spec.add_argument("--out", type=Path, default=None)

    p_gate = sub.add_parser("gate", help="Run deterministic pre-merge gate")
    p_gate.add_argument("--spec", type=Path, required=True)
    p_gate.add_argument("--verdict", type=Path, default=None)
    p_gate.add_argument("--verdict-history", nargs="*", default=None)
    p_gate.add_argument("--repo-root", type=Path, default=Path.cwd())
    p_gate.add_argument("--head-ref", default="HEAD")
    p_gate.add_argument("--run-checks", action="store_true")
    p_gate.add_argument("--json", action="store_true")

    p_sync = sub.add_parser("sync-roadmap", help="Selectively invalidate downstream PRs on upstream SHA change")
    p_sync.add_argument("--roadmap", type=Path, required=True)
    p_sync.add_argument("--dry-run", action="store_true")
    p_sync.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("record", help="Record PR execution outcome into runs.jsonl")
    p_rec.add_argument("--spec", type=Path, required=True)
    p_rec.add_argument("--outcome", required=True)
    p_rec.add_argument("--verdict", type=Path, default=None)
    p_rec.add_argument("--verdict-history", nargs="*", default=None)
    p_rec.add_argument("--ledger", type=Path, default=None)
    p_rec.add_argument("--repo-root", type=Path, default=Path.cwd())
    p_rec.add_argument("--tokens", type=int, default=None)
    p_rec.add_argument("--duration-sec", type=float, default=None)
    p_rec.add_argument("--human-override-reason", default=None)
    p_rec.add_argument("--json", action="store_true")

    p_retro = sub.add_parser("retro", help="Analyze runs.jsonl and propose Meta-PR upgrades")
    p_retro.add_argument("--ledger", type=Path, default=Path(".harness/ledger/runs.jsonl"))
    p_retro.add_argument("--last", type=int, default=None)
    p_retro.add_argument("--min-repeat", type=int, default=2)
    p_retro.add_argument("--format", choices=("json", "markdown"), default="markdown")

    args = parser.parse_args(argv)
    if args.command == "init":
        res = init_project(target=args.target, name=args.name, force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Initialized dev-harness in {res['target']}")
        return 0
    if args.command == "new-spec":
        res = create_spec(
            repo_root=args.repo_root, pr_id=args.pr_id, title=args.title,
            level=args.level, allowed_files=args.allowed, blueprint_id=args.blueprint, out_path=args.out,
        )
        print(res["spec_path"])
        return 0
    if args.command == "gate":
        res = evaluate_gate(
            spec_path=args.spec, verdict_path=args.verdict, verdict_history=args.verdict_history,
            repo_root=args.repo_root, head_ref=args.head_ref, run_checks=args.run_checks,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"{res['status']} ({res.get('route_to') or 'OK'})")
        return 0 if res["ok"] else 1
    if args.command == "sync-roadmap":
        res = sync_roadmap(args.roadmap, dry_run=args.dry_run)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"invalidated={len(res['invalidated_prs'])}")
            for field in ("missing_dependencies", "waiting_for_sha"):
                for edge in res[field]:
                    print(f"{field}: {edge['pr_id']} -> {edge['upstream']}")
        return 0 if res["ok"] else 1
    if args.command == "record":
        res = record_run(
            spec_path=args.spec, outcome=args.outcome, verdict_path=args.verdict,
            verdict_history=args.verdict_history, ledger_path=args.ledger, repo_root=args.repo_root,
            tokens=args.tokens, duration_sec=args.duration_sec, human_override_reason=args.human_override_reason,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else res["ledger_path"])
        return 0
    report = retrospect_ledger(ledger_path=args.ledger, last=args.last, min_repeat=args.min_repeat)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.format == "json" else render_retro_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
