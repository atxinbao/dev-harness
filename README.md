# dev-harness

**可自我迭代的通用 AI 开发与项目管理包**（零外部依赖，兼容 Antigravity、Codex 及任意支持 `SKILL.md` / Git 的开发环境）。

它将研发流程拆为物理隔离的**双环结构**：
- **内环（业务交付环）**：`独立 Worktree -> 契约卡 (pr_task_spec.json) -> 编码自检 -> 确定性门禁 (dev-harness gate) -> 异构只读盲审 -> 有界修复（2 轮停滞即断） -> 串行合并 -> 结构化记账 (runs.jsonl)`。
- **外环（系统进化环）**：按批分析 `runs.jsonl`，将高频返工按 **4 级棘轮优先级**（`代码门禁 -> 窄工具/Skill -> 原地精简规则 -> 定期熵回收`）沉淀为独立的 **Meta-PR**，经历史错题回放验证并由 Owner 批准后升级工程底座。

---

## 快速安装（全局一次安装，所有新项目复用）

```bash
sh /Users/mac/Documents/dev-harness/install.sh
```

安装后自动完成：
1. 安装 Antigravity 插件至 `~/.gemini/config/plugins/dev-harness`；
2. 链接 3 个跨项目技能至 `~/.agents/skills/` 与 `~/.gemini/config/skills/`（`/harness-init`、`/harness-run`、`/harness-retro`，Codex 下用 `$harness-init` 等）；
3. 安装全局 CLI 到 `~/.local/bin/dev-harness`。

---

## 新项目 1 步接入

在任意新项目根目录运行：

```bash
dev-harness init
```

或在 Antigravity / Codex 对话中直接输入：
- `/harness-init`（或 `$harness-init`）：自动探测技术栈（Python / Node / Go / Rust），注入 `tools/dev_harness.py`、`dev-harness.json`、`AGENTS.md`（已存在时写入 `docs/AGENTS.harness-template.md` 不覆盖）、`docs/orchestrator-workflow.md` 并更新 `.gitignore`。

---

### 从空目录开始或接入多模块项目

在项目根目录运行 `git init` 和 `dev-harness init`。把生成的 `dev-harness.json`、工具、文档和忽略规则放入首个 Git 提交，再用 `new-spec` 开第一单。干净克隆会继承同一套规则；每次任务生成的契约与审查记录仍留在本机。

初始化会探测根目录和最多三层子目录内的 Python、Node、Rust、Go 项目标记。探测结果是起点；刚建的空项目、其他语言或后续新增模块，直接编辑配置即可。比如已有自己的校验脚本时：

```json
{
  "required_commands": ["sh scripts/check-common.sh"],
  "check_rules": [
    {"paths": ["frontend/", "shared/schema.json"], "cwd": "frontend", "commands": ["npm test"]},
    {"paths": ["backend/"], "cwd": "backend", "commands": ["make check"]}
  ]
}
```

以上字段合入初始化生成的配置。`paths` 支持文件名和以斜杠结尾的目录前缀（相对仓库根）；跨目录修改取并集，同一目录的同一命令只跑一次。`cwd` 默认是仓库根。运行 `gate --run-checks --json` 可查看每项命令、目录、触发规则和结果。未匹配任何检查的新配置返回 `NO_MATCHING_CHECKS`；明确允许这种情况下仅做结构检查，可设置 `"allow_no_checks": true`。命令由本机 shell 运行，项目需提供对应工具链。

旧项目仍可读取本地 `.harness/config.json`；重新初始化会把已有配置复制到 `dev-harness.json`，之后优先使用根配置。提交前请检查迁移内容适合团队共享。

## 核心命令速查

```bash
# 1. 为当前 PR 生成契约卡（写入 .harness/specs/）
dev-harness new-spec --pr-id PR-01 --title "实现认证中间件" --level C --allowed src/auth/ tests/test_auth.py

# 2. 合并前确定性硬门禁（校验工作区干净、allowed_files 范围、红线、doc 行数上限、可选 --run-checks、C 审 SHA 与 2 轮停滞）
dev-harness gate --spec .harness/specs/PR-01.json --verdict .harness/reviews/PR-01_r1.json --run-checks --json

# 3. 上游 PR SHA 变化后，仅作废受影响的下游未合并 PR
dev-harness sync-roadmap --roadmap .harness/roadmap_state.json --json

# 4. PR 结束自动记入错题账本（.harness/ledger/runs.jsonl）
dev-harness record --spec .harness/specs/PR-01.json --outcome ACCEPTED --verdict .harness/reviews/PR-01_r1.json --tokens 18000 --duration-sec 95

# 5. 外环批次复盘，生成 4 级棘轮 Meta-PR 升级提案
dev-harness retro --ledger .harness/ledger/runs.jsonl --min-repeat 2
```

---

项目配置了必跑命令时，省略 `--run-checks` 的预检即使其余条件通过，也返回 `CHECKS_PENDING` 和非零退出码。

同步路线图时，活动 PR 引用不存在的上游会返回 `missing_dependencies`、以非零码退出，并保留原路线图。已登记但尚无提交 SHA 的上游列在 `waiting_for_sha`，同步命令可以成功；调度方应等该上游就绪后再派发依赖任务。

## 仓库结构

```text
dev-harness/
├── plugin.json                     # Antigravity 插件声明
├── install.sh                      # 全局一键安装脚本
├── scripts/dev_harness.py          # 零依赖独立 Python CLI（同时内嵌分发到目标项目）
├── templates/
│   ├── AGENTS.md.tmpl              # 精简通用工程与 A/B/C 治理模板（<= 300 行）
│   └── orchestrator-workflow.md    # 双环编排与 JSON 契约说明
├── skills/
│   ├── harness-init/SKILL.md       # /harness-init
│   ├── harness-run/SKILL.md        # /harness-run
│   └── harness-retro/SKILL.md      # /harness-retro
└── tests/test_dev_harness.py       # 端到端自测用例
```
