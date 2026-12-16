# 通用双环自我迭代开发流程规范

> 本项目由 `dev-harness` 管理，严格隔离 **内环业务交付** 与 **外环系统演进**，确保所有 AI 协作可校验、可阻断、可追溯、可自我进化。

## 一、内环：单 PR 确定性交付闭环

1. **派单（Architect / Coordinator）**
   - 在独立 `git worktree` 中开工，禁止多任务共用同一工作目录编辑冲突文件。
   - 通过 `dev-harness new-spec` 生成 `pr_task_spec.json`，写死 `base_sha`、`review_level`（A/B/C）、`allowed_files` 白名单与必补负例测试。
2. **开发与自检（Developer）**
   - 仅修改 `allowed_files` 范围内的文件并提交干净 commit；禁止留下未跟踪杂项或 `.harness/` 运行产物。
3. **独立盲审（仅 C 级 PR）**
   - 必须在**全新只读会话**中启动审阅者（禁止 fork 开发会话），只输入 `base_sha..head_sha` diff、`pr_task_spec.json` 与 `AGENTS.md`。
   - 审结单（`c_review_verdict.json`）必须绑定精确 `base_sha` 与 `head_sha`；新提交后旧 `PASS_SCOPED` 自动失效。
4. **门禁放行与 2 轮停滞止损（`dev-harness gate`）**
   - 检查工作区干净、`allowed_files` 越界、禁止产物、红线路径/规则、`AGENTS.md` 行数上限及 `--run-checks`。
   - 对 C 级 PR，若第 2 轮仍有未闭合阻塞缺陷且与第 1 轮同根因复现或阻塞总数未降，立即判定 `STALLED` 并 `route_to: ARCHITECT` 拆单或修契约，避免第 3 轮空转；满 3 轮仍未闭合则 `EXHAUSTED` 上报 Owner。
5. **串行合并、局部失效与记账**
   - 门禁通过后合并进主干，执行 `dev-harness record` 归档进 `.harness/ledger/runs.jsonl`。
   - 多 PR 并行时，在 `roadmap_state.json` 维护 `depends_on_shas`；上游 SHA 变更后运行 `dev-harness sync-roadmap`，只将受影响下游标记为 `NEEDS_REVALIDATION`。

## 二、外环：按批复盘与四级棘轮演进

每完成 5 到 10 个 PR（或一个阶段里程碑）后，运行：

```bash
dev-harness retro --ledger .harness/ledger/runs.jsonl --min-repeat 2
```

针对重复出现的缺陷，严格按以下四级优先级起草独立的 **Meta-PR**，并在历史错题上回归验证通过、经 **Owner 批准** 后合并：

1. **第 1 优先（`TIER_1_CODE_GATE`）**：将可程序化检查的故障沉淀为静态校验或负例单测；
2. **第 2 优先（`TIER_2_TOOL_OR_SKILL`）**：将多步易错操作封装为窄接口脚本或按需 `SKILL.md`；
3. **第 3 优先（`TIER_3_RULE_COMPACTION`）**：无法代码化的规则，原地改写 `AGENTS.md` 并严守 `<= 300 行` 上限；
4. **第 4 优先（`TIER_4_ENTROPY_GC`）**：定期运行 `/simplify-codebase` 与 `/ponytail-debt` 清理冗余复杂度与过期规则。
