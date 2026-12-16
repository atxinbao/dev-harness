---
name: harness-retro
description: Run the outer evolution loop on .harness/ledger/runs.jsonl (or .codex/orchestrator/ledger/runs.jsonl): analyze recurring defects, measure cost per accepted PR, and draft a 4-tier Meta-PR upgrade for Owner approval.
---

# Outer Evolution Loop (`harness-retro`)

Turn recurring delivery failures into deterministic engineering upgrades without bloating prompts.

## Procedure

1. **Analyze the Ledger**
   - Run:
     ```bash
     dev-harness retro --ledger .harness/ledger/runs.jsonl --min-repeat 2
     ```
     (In QSTR or repos using `.codex/`, point `--ledger` to `.codex/orchestrator/ledger/runs.jsonl`.)
   - If `agy-fast` benchmark is available (`node ~/.gemini/config/plugins/agy-fast/dist/benchmark.mjs analyze --local --split-usage`), include token/turn efficiency trends alongside `cost_per_accepted_pr`.
2. **Apply the 4-Tier Ratchet Priority**
   For each pattern repeating `>= 2` times:
   - **Tier 1 (`TIER_1_CODE_GATE`)**: Add a deterministic script check or negative regression test (zero LLM token cost, 100% enforcement).
   - **Tier 2 (`TIER_2_TOOL_OR_SKILL`)**: Wrap repeated multi-step CLI/workflow mistakes into a narrow validated tool or on-demand `SKILL.md`.
   - **Tier 3 (`TIER_3_RULE_COMPACTION`)**: Only when code/tooling cannot express the rule, update `AGENTS.md` **in-place** while strictly obeying the line cap (`<= 300` lines) and deleting obsolete text.
   - **Tier 4 (`TIER_4_ENTROPY_GC`)**: Run `/simplify-codebase` (Survey mode) and `/ponytail-debt` to remove dead code, duplicate state, and stale rules.
3. **Draft a Meta-PR & Wait for Owner Approval**
   - Keep system upgrades in a dedicated **Meta-PR** (never mixed with business features), replay historical failing diff cases from the ledger to prove the new gate catches old bugs without false positives, and pause for explicit Owner confirmation before merging.
