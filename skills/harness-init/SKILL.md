---
name: harness-init
description: Bootstrap the self-iterating dual-loop development harness (dev-harness) into the current project. Use when setting up a new repo or adding deterministic PR gates, worktree specs, run ledgers, and Meta-PR retrospectives.
---

# Initialize Self-Iterating Dev Harness

Set up `dev-harness` in the active workspace root in one step without overwriting existing project rules.

## Procedure

1. Run the CLI in the workspace root (prefer `dev-harness`, fallback `python3 ~/.gemini/config/plugins/dev-harness/scripts/dev_harness.py`):
   ```bash
   dev-harness init --target . --json
   ```
2. Inspect the generated `dev-harness.json`:
   - Confirm `required_commands` matches the repository's real test/typecheck/lint commands (adjust if empty or custom).
   - Review nested `check_rules` (paths, cwd, commands). For empty or unrecognized stacks, add project-defined checks when available. Include dev-harness.json in the initial project commit.
   - Confirm `redline_paths` protects `AGENTS.md`, `.github/workflows/`, and `tools/dev_harness.py` (plus any auth/billing/schema paths critical to this repo).
3. If `AGENTS.md` already existed and `docs/AGENTS.harness-template.md` was written instead, tell the user what was kept untouched and offer a concise merge diff if they want A/B/C rules added.
4. Confirm `.harness/` and `.codex/` are ignored in `.gitignore`, then report created files cleanly.
