# OpenCode 多角色无人值守研发工作流

一套与具体仓库无关的工程流水线：**PD、Plan Reviewer、Developer、Reviewer、Controller、Verify Runner、GitHub Gate**。流程状态由确定性 Controller 管理，三个/四个 LLM 角色只负责认知工作和写各自产物文件。

本目录是**源码/工具包**；安装后会把可运行脚本和模板复制到 `$WORKFLOW_DIR`，并把 Agent 定义写入目标仓库的 `.opencode/`。

---

## 1. 核心约束（六条铁律）

1. **状态唯一写入者**：只有 Controller 读写 SQLite `state.db`；Agent 只写各自产物文件，不接触数据库。
2. **远端凭证物理隔离**：Controller 持有 `GH_TOKEN` 并执行 `git push` / `gh pr` / `gh api`；启动 Worker Agent 时剥离 `GH_TOKEN`、`GITHUB_TOKEN` 等变量，Agent 只做本地 commit。
3. **契约哈希锁**：派发 Developer/Reviewer 前对 `ticket.yaml`、`ticket.md`、关联 OpenSpec `proposal.md` + `specs/**` 做 SHA-256 快照；Worker 退出后校验，篡改则硬回滚并作废当轮。
4. **确定性预检前置**：未 commit、工作区脏、报告字段不全或 `verify-ticket` 失败，由 Controller 原地打回 Developer，计入 `dev_attempts`，不消耗 `review_round`。
5. **只读快照审查**：Reviewer 在 `git worktree add --detach` 目录运行；退出后校验 `git status --porcelain` 为空且 HEAD 未变。
6. **产物按代数隔离**：Redesign 递增 `generation`（`gen-0` → `gen-1`）；每代内所有派发使用单调 `cycle` 命名产物，`dev-<cycle>.md` / `verify-<cycle>.log` / `review-<cycle>.md` 永不覆盖。

修正版额外约定：

- `max_generations` 表示**总代数**（含初始代）。`max_generations=2` 允许 `gen-0`、`gen-1`；再失败进入 `human_escalation`。
- `cycle` 每次派发 Developer 自增；`review_round` 只记录被 Reviewer 打回次数。
- `step_by_step` 额外增加 `before_review` 门禁与 `awaiting_review_confirm` 状态，满足“每轮转换前暂停确认”。
- 三者 CLI 的目录由 Controller 通过 `subprocess cwd=worktree` 指定，不给 `opencode run` 传目录位置参数（`opencode run` 没有该参数）。

---

## 2. 安装

要求：

- Python 3.9+（Controller 默认使用标准库；检测到 PyYAML 会优先使用，没有也内置轻量 YAML 解析器）
- Git
- OpenCode V2（`opencode` 在 PATH 或配置 `commands.opencode`）
- GitHub 模式需要 `gh` CLI 已登录（`gh auth login`），且仓库有可推送 remote

### 2.1 安装到任意仓库

```bash
python3 tools/opencode_workflow/install.py \
  --repo-root /path/to/your/repo \
  --workflow-dir ~/opencode-workflow/YourRepo \
  --github-repo owner/repo \
  --autonomy-mode semi_auto \
  --model developer=provider/model \
  --model reviewer=other-provider/other-model
```

参数说明：

| 参数 | 说明 |
|---|---|
| `--repo-root` | 目标 git 仓库根目录（默认当前目录） |
| `--workflow-dir` | 仓库外黑板目录（默认 `~/opencode-workflow/<repo-name>`） |
| `--github-repo` | `owner/repo`，提供后启用 GitHub PR + Commit Status 门禁 |
| `--no-github` | 关闭远端门禁（仅用于本地测试/演练；不会创建 PR） |
| `--autonomy-mode` | `full_auto` / `semi_auto` / `step_by_step` |
| `--model role=provider/model` | 可重复；role 为 `pd` / `plan_reviewer` / `developer` / `reviewer` |
| `--force` | 覆盖已有 `config.json`、Agent 文件和 `.opencode/opencode.jsonc` |

安装器会：

1. 创建 `$WORKFLOW_DIR`（`tasks/ worktrees/ snapshots/ logs/ templates/ scripts/ state/`）。
2. 复制 `scripts/`、`templates/`、本 README 到 `$WORKFLOW_DIR`。
3. 生成 `$WORKFLOW_DIR/config.json` 并初始化 `state.db`、`index.json`。
4. 把 4 个 Agent 渲染到 `<repo>/.opencode/agents/{pd,plan_reviewer,developer,reviewer}.md`。
5. 生成 `<repo>/.opencode/opencode.jsonc` 权限基线（放行 workflow 目录读写）。

> `$HOME` 路径会以 `$HOME/...` 形式写入权限规则（OpenCode 对 `external_directory`/`read`/`edit` 支持 `$HOME` 展开）；如仓库不在用户主目录，会写入绝对路径。Windows 同样支持。

安装后先检查：

```bash
cd ~/opencode-workflow/YourRepo
python3 scripts/controller.py ctl status
```

---

## 3. GitHub 分支保护与双绿标门禁

GitHub 仓库 `Settings → Rulesets`（或 Branch protection）对 `main` 配置：

- 禁止删除分支、禁止 force push
- 要求通过 PR 合并，`Required approvals = 0`（允许单账号）
- 要求状态检查必须通过，添加：
  - `ai-workflow/verify`
  - `ai-workflow/reviewer`

Controller 行为：

- `verifying` 通过：`git push` 分支、`gh pr create`（如已存在则复用）、给当前 HEAD 打 `ai-workflow/verify = success`
- Reviewer 产出结论：把完整 review 报告 `gh pr comment` 到 PR，并给 HEAD 打 `ai-workflow/reviewer = success/failure`
- Dev 推新 commit 后新 HEAD 默认没有旧状态，无法绕过门禁
- `approved` 阶段：`gh pr view --json mergeable`，`CONFLICTING` 进入 `rebasing`；`MERGEABLE` 执行 `gh pr merge --squash --delete-branch`

### 3.1 人工放行双通道

停在 `awaiting_*` 状态时：

1. 本地 CLI：
   ```bash
   cd ~/opencode-workflow/YourRepo
   python3 scripts/controller.py ctl approve T-20270102-001
   ```
2. GitHub PR 标签（要求该 ticket 已有 PR）：给 PR 加上一次性标签 `workflow:approve`，Controller 轮询检测到后放行并自动移除标签。首次使用前创建该标签：
   ```bash
   gh label create "workflow:approve" --repo owner/repo --color 0E8A16 --description "Approve the current workflow gate"
   ```

`high_risk: true` 或 `verification: manual` 的 ticket 即使 `full_auto` 也强制停在 `awaiting_merge_confirm`。

---

## 4. 配置 `config.json`

安装后位于 `$WORKFLOW_DIR/config.json`，主要字段：

```json
{
  "repo_root": "/abs/path/to/repo",
  "repo_name": "YourRepo",
  "github_repo": "owner/repo",
  "autonomy_mode": "semi_auto",
  "gates": {
    "after_plan_review": null,
    "before_review": null,
    "after_redesign": null,
    "before_merge": null
  },
  "models": {
    "pd": "",
    "plan_reviewer": "",
    "developer": "",
    "reviewer": ""
  },
  "commands": {
    "opencode": "opencode",
    "gh": "gh",
    "git": "git",
    "python": "/path/to/python"
  },
  "github": {
    "enabled": true,
    "require_status_checks": true,
    "status_contexts": {
      "verify": "ai-workflow/verify",
      "reviewer": "ai-workflow/reviewer"
    },
    "approval_label": "workflow:approve",
    "pr_title_prefix": ""
  },
  "plan_reviewer": {
    "driver": "cli",
    "cli_command": "opencode run --archived --auto --standalone --agent plan_reviewer"
  },
  "limits": {
    "max_review_rounds": 3,
    "max_generations": 2,
    "max_dev_attempts_per_round": 2,
    "max_merge_retries": 3,
    "dev_lease_minutes": 90,
    "verify_timeout_minutes": 20,
    "review_lease_minutes": 45,
    "plan_review_lease_minutes": 30,
    "pd_lease_minutes": 60,
    "poll_seconds": 20,
    "max_concurrent_dev": 1,
    "max_concurrent_review": 1
  },
  "hooks": {
    "worktree_bootstrap": "scripts/bootstrap-worktree.sh",
    "verify_ticket": "scripts/verify-ticket.sh",
    "run_plan_reviewer": "scripts/run-plan-reviewer.sh"
  },
  "bootstrap": {
    "symlinks": [],
    "commands": []
  }
}
```

### 4.1 自动化模式

| 门禁 | `full_auto` | `semi_auto`（默认推荐） | `step_by_step` |
|---|---|---|---|
| `after_plan_review` | 自动 | `pass` 自动；`refine/rewrite` 需确认 | 必停 |
| `before_review` | 自动 | 自动 | 必停 |
| `after_redesign` | 自动 | 必停 | 必停 |
| `before_merge` | 自动（高风险/manual 除外） | 必停 | 必停 |

`gates` 字段可覆盖预设：`"auto"` / `"always"` / `"confirm_on_change"`（`after_plan_review` 有意义）。单 ticket 可用 `ticket.yaml` 的 `autonomy_override` 覆盖全局。

### 4.2 备用二审 Agent

- `plan_reviewer.driver = "cli"`：Controller 调用 `run-plan-reviewer.sh`，执行 `cli_command`（默认 OpenCode `plan_reviewer` Agent）。
- `plan_reviewer.driver = "external"`：Controller 不拉起 CLI，等待外部 Agent（如 Antigravity）写入 `tasks/<ID>/plan/review-<generation+1>.md`，之后自动流转。
- `enable_plan_review: auto` 时，`type=feature` 或 `touches` 超过 3 条自动开启二审。

### 4.3 Worktree 依赖隔离

`bootstrap-worktree.sh` 会在新建开发 worktree 后执行；可在 `config.json` 配置：

```json
"bootstrap": {
  "symlinks": [".venv", "node_modules"],
  "commands": ["python -m pip install -r requirements-dev.txt"]
}
```

`commands` 在 worktree 内运行，失败会把 ticket 置为 `blocked`。

---

## 5. 目录与产物契约

```text
~/opencode-workflow/<Repo>/
  config.json
  state.db                    # SQLite WAL，唯一状态真源
  index.json                  # 只读看板摘要（Controller 生成）
  controller.lock             # daemon 单实例锁
  worktrees/
    <ID>-g<G>/                # Developer worktree
    <ID>-review-<cycle>/      # Reviewer 一次性 detached worktree
  snapshots/<ID>/gen-<G>-cycle-<C>/   # 契约快照，用于篡改恢复
  logs/<ID>-<role>-gen<G>-cycle<C>.log
  archive-ready/<change>.json # openspec_change 全部子 ticket merged 后出现
  tasks/<ID>/
    ticket.yaml
    ticket.md
    ticket.v0.md              # 可选：plan_reviewer refine/rewrite 前的原始备份
    plan/review-<gen+1>.md    # 二审报告
    pd/redesign-<next-gen>.md
    runs/gen-<G>/
      dev-<cycle>.md
      verify-<cycle>.log
      review-<cycle>.md
```

状态枚举（18 个）：

`draft`, `plan_review`, `awaiting_plan_confirm`, `ready`, `in_progress`, `verifying`, `in_review`, `awaiting_review_confirm`, `changes_requested`, `rebasing`, `awaiting_merge_confirm`, `approved`, `merged`, `needs_redesign`, `awaiting_redesign_confirm`, `blocked`, `human_escalation`, `cancelled`。

状态迁移核心：

```text
draft -> plan_review -> awaiting_plan_confirm -> ready -> in_progress -> verifying
      -> awaiting_review_confirm -> in_review -> (changes_requested -> in_progress) | approved
      -> awaiting_merge_confirm -> approved -> merged
3 次 changes_requested -> needs_redesign -> awaiting_redesign_confirm -> ready (gen+1)
```

### 5.1 OpenSpec 三种模式

`ticket.yaml` 的 `spec_mode`：

- `standalone`：全部写 `ticket.md`，不依赖 OpenSpec。
- `openspec_full`：`openspec_change` 必填，要求 `openspec/changes/<name>/{proposal.md,design.md,tasks.md,specs/**}`。
- `openspec_slice`：多个 ticket 指向同一 `openspec_change`，每个 ticket 用 `openspec_tasks` 声明子任务，用 `depends_on` 排序；全部关联 ticket 进入 `merged` 后 Controller 写 `archive-ready/<change>.json` 并记录 `openspec_ready_to_archive` 事件。

契约哈希包含 `ticket.yaml`、`ticket.md`、`proposal.md` 和 `specs/**`；`verify-ticket` 还会检查 commit 是否修改了 `proposal.md` 或 `specs/**`。

---

## 6. 日常使用

### 6.1 创建 Ticket

方式 A：人工复制模板：

```bash
cp templates/ticket.yaml tasks/T-20270102-001/ticket.yaml
cp templates/ticket.md   tasks/T-20270102-001/ticket.md
```

方式 B：CLI 生成骨架：

```bash
cd ~/opencode-workflow/YourRepo
python3 scripts/controller.py ctl init-ticket T-20270102-001 \
  --title "修复登录过期返回 500" \
  --type bug --priority P1 \
  --touches "app/auth/**" --touches "tests/test_auth.py" \
  --test-command "pytest tests/test_auth.py -q"
```

方式 C：在业务仓库启动交互式 OpenCode 与 PD Agent 讨论，由 PD 写 `ticket.yaml` + `ticket.md`。

### 6.2 启动守护进程

建议放在 tmux / screen 中（macOS 自带 `caffeinate` 防休眠，Linux 使用 `systemd-inhibit`，Windows 调用 `SetThreadExecutionState`，由 Controller 自动处理）：

```bash
cd ~/opencode-workflow/YourRepo
tmux new -s workflow
python3 scripts/controller.py daemon
```

其他方式：

```bash
# 输出一次状态后退出（测试）
python3 scripts/controller.py daemon --max-ticks 1

# 覆盖轮询间隔
python3 scripts/controller.py daemon --poll-seconds 10

# 指定 workdir
python3 scripts/controller.py --workflow-dir ~/opencode-workflow/YourRepo daemon
```

### 6.3 管理命令

```bash
python3 scripts/controller.py ctl status
python3 scripts/controller.py ctl status T-20270102-001 --json
python3 scripts/controller.py ctl approve T-20270102-001
python3 scripts/controller.py ctl pause T-20270102-001
python3 scripts/controller.py ctl resume T-20270102-001
python3 scripts/controller.py ctl cancel T-20270102-001
python3 scripts/controller.py ctl mode full_auto
python3 scripts/controller.py ctl mode semi_auto --ticket T-20270102-001
python3 scripts/controller.py ctl reset-infra
python3 scripts/controller.py ctl init-ticket T-20270102-002 --title "..." --test-command "pytest -q"
```

### 6.4 崩溃/异常恢复

- **Worker 崩溃/超时**：Controller 对新会话使用独立 PGID，租约到期先 `SIGTERM` 再 `SIGKILL` 整个进程组；Developer 超时计入 `dev_attempts`，Reviewer 重试不超过 2 次后 `blocked`。
- **基础设施抖动**：日志包含 `ECONNREFUSED` / `429` / 鉴权失败等，或 15 秒内非零退出且无报告，归为 `infra_error`，不扣 `dev_attempts`，指数退避 30s → 120s → 300s；连续 5 次失败设置 `global_alert=1` 暂停派发，人工检查后执行 `ctl reset-infra`。
- **PR 冲突**：`mergeable=CONFLICTING` 进入 `rebasing`，由 Developer 拉取最新 base 解冲突后重新 `verifying -> in_review`；超过 `max_merge_retries` 进入 `blocked`。
- **Redesign 循环上限**：默认 `max_generations=2` 只允许 `gen-0` 和 `gen-1`；再失败 `human_escalation`。
- **重启 daemon**：重新运行 `controller.py daemon`；它会通过 DB 中 `worker_pid` 检查运行中的 Worker，进程已死则根据产物文件收尾或重试。

---

## 7. 权限与安全说明

Agent 文件中的权限示例：

- Developer：允许编辑 worktree，禁止 edit workflow 目录（仅允许写 `runs/*/dev-*.md`），禁止 shell 中 `git push` / `gh pr` / `sudo` / `rm -rf /`，禁止 `question`。
- Reviewer：禁止 edit 所有路径（仅允许写 `runs/*/review-*.md`），shell 只白名单 `git status/diff/log/show`。
- Plan Reviewer：禁止 shell；仅允许编辑 ticket 文件与 OpenSpec `proposal/design/tasks`。
- PD：仅允许编辑 workflow 目录，禁止代码编辑。

**重要**：Shell 文本规则不是沙箱，`*git push*` 等模式不能替代操作系统隔离；`env -u GH_TOKEN` 也不能移除本机 `~/.git-credentials` 或已登录的 `gh` 配置。生产无人值守建议：

- 给 Worker 使用独立 OS 用户/容器，或移除可写远端凭据、用只读 remote；
- `state.db`、`config.json` 权限设为仅 Controller 用户可读写；
- Controller 独占 `GH_TOKEN`、执行 push/PR/merge；
- 保留 GitHub 分支保护作为最终门禁。

---

## 8. 测试

工具包自带 12+ 个单元/集成测试（无需真实模型或 GitHub 账号，使用 mock OpenCode / mock gh）：

```bash
python3 -m unittest discover -s tools/opencode_workflow/tests -v
# 或 .venv/bin/python -m unittest discover -s tools/opencode_workflow/tests -v
```

覆盖：

- schema 校验、YAML fallback、契约哈希篡改恢复、门禁矩阵、高风险/手动验证强制确认
- verify-ticket 四种场景（脏工作区、无 commit、单测失败、单测通过）
- 完整路径：`draft → plan_review → ready → in_progress → verifying(失败1次后成功) → in_review(打回1次后通过) → merged`，并验证 GitHub 双绿标与 PR 评论
- 连续 3 次 `changes_requested → needs_redesign → gen-1`，验证 `gen-0` 历史产物不被覆盖
- `step_by_step` 人工放行与 GitHub PR `workflow:approve` 标签放行
- Agent 文件渲染、`.opencode/opencode.jsonc` 权限基线与安装器行为

---

## 9. 常见问题

| 现象 | 处理 |
|---|---|
| daemon 启动即退出 | 已有实例运行，检查 `controller.lock` / `ctl status` |
| ticket 一直 `draft` 且 `pause_reason=invalid_ticket` | 补齐 `ticket.yaml` 必填字段和验收标准；Controller 下轮自动重试 |
| 停在 `awaiting_*` | 使用 `ctl approve` 或给 PR 贴 `workflow:approve` 标签；若 `gh pr edit --add-label` 报 label not found，先在仓库执行 `gh label create "workflow:approve"`；`step_by_step` 下所有门禁都会停 |
| 一直 `blocked` | `ctl status <ID>` 查看 `pause_reason`；修复后可用 `ctl mode`/重建 ticket 或人工处理，不会无限重试 |
| 连续 `infra_error` | 检查模型地址/Key/网络；执行 `ctl reset-infra` 清除全局告警与退避 |
| Reviewer 无法写报告 | 确认 `.opencode/agents/reviewer.md` 中 `<WORKFLOW_DIR>` 已渲染为正确 `$HOME/...` 或绝对路径，并检查 `.opencode/opencode.jsonc` 的 `external_directory` |
| OpenSpec ticket 校验失败 | 检查 `openspec/changes/<name>/proposal.md`、`specs/**` 以及 `openspec_full` 的 `design.md`/`tasks.md` 是否存在 |
| 需要换个项目用 | 对另一个仓库重新运行 `install.py`，各自使用不同 `--workflow-dir` 与 `--github-repo`，工具代码和模板完全相同 |
