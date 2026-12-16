---
name: harness-run
description: Execute the inner delivery loop for a scoped task using dev-harness: isolated worktree, pr_task_spec.json contract, deterministic gate, fresh read-only independent review for C-level changes, 2-round stall stop, and structured runs.jsonl recording.
---

# Run Inner Delivery Loop (`harness-run`)

Follow the dual-loop contract so code changes stay scoped, verifiable, and recorded for outer-loop learning.

## Procedure

1. **Scope & Spec**
   - Classify the task as `A` (docs/style only), `B` (non-core feature/tests), or `C` (core logic, persistence, security/auth, or gates/governance).
   - Create an isolated branch/worktree from `origin/main` (or `main`) and generate a spec:
     ```bash
     dev-harness new-spec --pr-id PR-XX --title "<short title>" --level <A|B|C> --allowed <file_or_dir_1> <file_or_dir_2>
     ```
   - Never include `AGENTS.md`, `.github/workflows/`, or `tools/dev_harness.py` in a normal business PR's `allowed_files`.
2. **Implement & Self-Check**
   - Make the smallest complete change strictly within `allowed_files`, add negative tests for edge cases, and commit cleanly.
3. **Independent Blind Review (C-level PRs)**
   - Launch a **fresh read-only** `research` subagent (never fork the developer session) with only `base_sha`, `head_sha`, `pr_task_spec.json`, and `AGENTS.md`.
   - Have it emit `c_review_verdict.json` bound to exact `head_sha` with `P0/P1/P2` findings.
4. **Deterministic Gate & Bounded Repair**
   - Run:
     ```bash
     dev-harness gate --spec .harness/specs/PR-XX.json [--verdict .harness/reviews/PR-XX_r1.json] --run-checks --json
     ```
   - If `status == "STALLED"` (same defect repeated at Round 2) or `BLOCKED` (`route_to: OWNER` / `ARCHITECT`), stop immediately and escalate instead of burning Round 3.
5. **Merge, Invalidate & Record**
   - After merge, record the outcome in `.harness/ledger/runs.jsonl`:
     ```bash
     dev-harness record --spec .harness/specs/PR-XX.json --outcome MERGED --verdict .harness/reviews/PR-XX_r1.json --tokens <n> --duration-sec <s>
     ```
   - If running a multi-PR roadmap, run `dev-harness sync-roadmap --roadmap .harness/roadmap_state.json`.
