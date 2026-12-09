# gflow-next 独立代码审查报告（Gemini）

- **审查日期**：2026-12-10
- **审查基准**：`/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/`（分支 `next/main`，HEAD `435fc136`；对比 `fcbf06dc..HEAD` 共 6 次提交）
- **验证方式**：只读静态审计 + 离线验证（`uv run pytest` 147/147 通过；环境未安装 `ruff`；使用 `/Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/production.json` 与 `examples/ben_birthday_ep01.cards.r4.json` 离线编译/lint 全集 28 镜头及单层素材）。
- **统计**：**Critical 7 条 · Important 11 条 · Nit 6 条（含 1 条 PLAUSIBLE）**，另附简化建议 5 项。

---

## 一、Critical（会多花积分、重复提交、绕过风控或主流程完全不可用）

### C1. `--reuse-from` 在 `review reject` 后 `resume` 会复活被驳回关键帧并直接扣费生成视频
- **位置**：[runner.py:234-235](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:234-235)、[runner.py:924-947](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:924-947)、[cli_run.py:173](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:173)、[cli_run.py:279-288](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:279-288)
- **严重度**：`critical`
- **失败场景**：
  1. 按 README 推荐流程执行 `gflow-next run ... --tier final --reuse-from ep01-draft --run-id ep01-final`（`reuse_from` 被持久化进 `run.json`）。
  2. 发现 `s05` 关键帧有问题，执行 `gflow-next review reject s05 --run ep01-final`，`keyframe` 和 `qa` 被重置为 `pending`、`digest=None`，`approve.json` 中移除 `s05`。
  3. 执行 `gflow-next resume ep01-final` → `runner.run()` 再次调用 `_reuse_from("ep01-draft")` → 看到 `kf.status != "done"`，于是把 `ep01-draft` 中那张**刚被驳回的旧图**重新拷回、将 `keyframe.status` 改回 `done`，并在 L947 调用 `approve()` 重新批准 → 紧接着 `_step_video` 直接向 Flow 提交 Omni 720p 生成，白白扣掉 27–30 积分。
- **修复建议**：
  - `_reuse_from` 仅应在 `kf.status == "pending" and not kf.history and kf.attempt == 0`（首次初始化且从未被 reject/reset 过）时执行，或仅在首次创建 run 时运行一次，并在 `reject.json` 中检查是否已驳回相同 `sha256`。

### C2. `upstream.py` 优先按 `charged == "no"` 判 `NOT_SENT`，叠加风控异常信号自动重试会重复提交并升级账号风控
- **位置**：[upstream.py:170-189](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:170-189)、[runner.py:540-545](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:540-545)
- **严重度**：`critical`
- **失败场景**：
  1. [SYNTHESIS.md:10](/Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md:10) 实测记录：“提交时出现过‘异常活动 / 本次生成不计费’提示，随后结果仍出现”。
  2. 若 `gflow` 返回的 error JSON 带 `charged: "no"`（甚至同时带有 `operation_id` 或 `completed_media_ids`），`upstream.py:176` 先判断 `if charged == "no": phase = SubmitPhase.NOT_SENT`，直接忽略 `ids`。
  3. 回到 `runner.py:540-544`，当 `phase == NOT_SENT` 且 `abnormal == True` 时，账本释放额度并在循环内自动重试最多 2 次（共 3 次提交）。一旦请求实际已送达 Flow，就会重复生成且加速触发账号风控封禁。
- **修复建议**：
  - `upstream.py:176` 改为先判断 `if ids: phase = SubmitPhase.ACCEPTED`；即使无 `ids`，当命中异常活动信号（`looks_abnormal`）且已写 `sending` checkpoint 时，应映射到 `UNKNOWN` 进入只读对账，**绝不在异常活动信号下自动重提**。

### C3. `EpisodeRunner.run()` 缺少 run 级互斥锁，同 `run_id` 双进程并发会重复提交同一镜头
- **位置**：[runner.py:231-243](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:231-243)、[runner.py:457-475](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:457-475)、[runner.py:513-539](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:513-539)、[ledger.py:93-94](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/ledger.py:93-94)
- **严重度**：`critical`
- **失败场景**：
  1. 两个终端同时运行 `gflow-next resume ep01-final`（或两次 `run --run-id ep01-final`）。
  2. 两个进程各自加载 `state.json`，都看到 `s03:video` 为 `pending` 且 `attempt=0`，都生成 `attempt_id="s03-video-a1"`；`ledger.reserve` 对同一 open key 幂等返回成功（[ledger.py:93-94](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/ledger.py:93-94)）。
  3. 进程 A 先进入 `lane.submit()` 完成提交并把 `state.json` 更新为 `done`；进程 B 在 `lane.submit()` 等待结束后不会重新检查步骤是否已 `done`，直接用同一 checkpoint（或若错峰读到 `attempt=1` 则用 `a2`）再次发起提交，导致重复扣费或脏 checkpoint 覆盖状态。
- **修复建议**：
  - 在 `EpisodeRunner.run()` 入口获取非阻塞（或快速失败的）run 级文件锁 `.gflow-next/runs/<run_id>/.run.lock`，明确拒绝两个进程同时驱动同一个 run。

### C4. 先预留额度后检查暂停/等待通道，抛 `LanePaused` 或发布异常时永久泄漏预留积分
- **位置**：[runner.py:515-526](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:515-526)、[runner.py:470-474](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:470-474)、[runner.py:638-649](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:638-649)
- **严重度**：`critical`
- **失败场景**：
  1. 4 个 worker 并发跑 final 集，shot A 触发第 3 次异常活动将 `FlowLane` 暂停；shot B/C/D 已经执行 `self.ledger.reserve(attempt_id, job_id, 27)`，随后在 L522 `_check_paused()` 或 L526 `lane.submit()` 抛出 `LanePaused`。
  2. `_pipeline` 捕获 `LanePaused` 后只把步骤标为 `paused`，未调用 `ledger.release(attempt_id)`；用户解除暂停后 `resume` 会分配新的 `attempt_id` (`a2`) 再次预留 27 积分，旧的 `a1` 预留额永远停留在 `reserved` 状态，导致整集可用预算缩水、误报 `budget exceeded`。
  3. 同理，`_needs_ui` (L641-646) 若在 `ledger.reserve()` 后 `_publish_ui()` 抛 `ValueError`/`OSError`，预留额同样永久锁死。
- **修复建议**：
  - 把 `_check_paused()` 移到 `ledger.reserve()` 之前；在 `lane.submit()` 等待期间及 `_publish_ui()` 外层加 `except BaseException:`（仅在尚未进入实际提交/写 `sending` 之前）释放该 `attempt_id` 预留。

### C5. `_collect_ui` 将 `quote_credits=None` 按 `0` 结算，导致 CU 实际消费漏记账并突破 `--max-credits`
- **位置**：[runner.py:660-667](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:660-667)
- **严重度**：`critical`
- **失败场景**：
  1. 某镜头进入 CU 队列，账本预留 30 积分（`entry["amount"] == 30`）。
  2. CU 结果以 `status="completed"`, `artifacts=[...]`, `quote_credits=None` 导入（例如人工导入或对账未填报价）。
  3. L663 执行 `self.ledger.settle(key, result.quote_credits or 0, ...)`，把这笔 30 积分的视频记成 **0 积分**（对比 `_reconcile` L686 正确回退到了 `entry["amount"]`），多余释放出的 30 积分会被后续镜头花掉，突破整集 `--max-credits` 上限。
- **修复建议**：
  - 改为 `charged = result.quote_credits if result.quote_credits is not None else int(entry["amount"])`，并在 `_upd(..., credits=charged)` 中记录同一数值。

### C6. 分层关键帧（`_layered_keyframe`）存在三重阻断性缺陷，多实体镜头 100% 不可用
- **位置**：[runner.py:744-783](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:744-783)、[runner.py:453-455](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:453-455)、[runner.py:691-705](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:691-705)、[nb3_layer_character.tmpl:7](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/nb3_layer_character.tmpl:7)、[nb3_layer_prop.tmpl:7](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/nb3_layer_prop.tmpl:7)、[lint.py:243-252](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:243-252)、[lint.py:311-316](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:311-316)
- **严重度**：`critical`
- **失败场景**（已离线复现）：
  1. **单层 lint 100% 误报拦截**：`_layered_keyframe` L746-750 将整个 `shot` 传给 `compile("nb3_layer_character", shot, entity=c.id)`。实测 `s18`（含 `ben`、`mice`、`red_pail`）编译 `ben` 单层时，`L20_canonical_verbatim` 报错 `['mice×0', 'red_pail×0']`，`L24_invariants_present` 报错缺少 `mice` 不变量，`gptimage_layer` 另报 `L23`/`L26`，全部 `blocked=True`（集成测试 [test_episode_run.py:338-352](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/tests/integration/test_episode_run.py:338-352) 仅用了单角色无道具的 `s04` 且 mock 了 NB3，未能测出）。
  2. **模板与透明校验直接矛盾**：`nb3_layer_character.tmpl:7` 与 `nb3_layer_prop.tmpl:7` 明确要求画 **实心洋红抠像底 (`solid magenta #FF00FF`)**，而 `runner.py:771` 调 Ego NB3 时传 `transparent=True`（且无本地抠像步骤）。Flow 画出洋红实心底后，`EgoFlowProject` 的 `validate_download(transparent=True)` ([flow.py:151-153](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/flow.py:151-153)) 判定无透明通道，返回 `phase="accepted", status="error", code="invalid_artifact"`；`runner.py:453` 仅在 `NOT_SENT` 时回退 `codex_gptimage`，结果直接把镜头卡死在 `unknown` 状态，既不回退也不合成。
  3. **多图层共享单个 `StepState`，对账完成会跳过合成**：若第 2 层超时变 `unknown`，后续对账确认该层已完成时，`_reconcile` (L703) 直接把该单层透明图写成整个 `keyframe` 步骤的 `outputs` 并将步骤标为 `done`，剩余层与 `compose_to_png` 被彻底跳过。
- **修复建议**：
  - `LintContext.for_compiled` 对 `layer` 目标只校验当前 `opts.entity` 对应单卡，不再遍历整镜头的 `cast`/`props_in_frame`；
  - 按 [SYNTHESIS.md:8](/Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md:8) 实测结果更新 `nb3_layer_character/prop.tmpl`（请求真透明 RGBA 背景、无白底无棋盘格无地面），并在 `invalid_artifact`（明确生成了不透明图）时允许自动回退到 `codex_gpt_image`；
  - 在 `StepState.data["layers"][ent]` 中独立追踪每层的 `attempt_id`/`checkpoint`/`status`，对账完成后只更新该层条目并继续走合成流程。

### C7. 风控单写通道被多处绕过，且 `nb3_generate.js` 硬编码限流与 `FlowLane` 冲突、`looks_abnormal` 漏检 stderr
- **位置**：[lane.py:33-42](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/lane.py:33-42)、[nb3_generate.js:94-104](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/scripts/nb3_generate.js:94-104)、[runner.py:440-451](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:440-451)、[cli_sync.py:54](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_sync.py:54)、[cli_ego.py:72](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_ego.py:72)、[computer_use.py:396-444](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:396-444)
- **严重度**：`critical`
- **失败场景**：
  1. **单写通道被绕过**：`gflow-next sync push`、`gflow-next ego nb3` 仅持 `~/.cache/gflow-next/ego/flow.lock`，而 `gflow-next cu run` / `cu sending` 完全不检查 `FlowLane`（`.gflow-next/flow_lane.json`）。当主调度器正在推视频或通道已 `paused` 时，这些命令仍可并发向同一 Google Flow 账号发写请求/提交，且提交后不更新 `last_submit_at`。
  2. **两套限流打架导致第 13 镜起全量回退 upstream**：`FlowLane` 默认 `--interval 45` 秒，但 `nb3_generate.js:95-98` 硬编码了 **60 秒冷却** 与单项目 **12 次永久上限**（永不按日重置）及 2 次异常永久锁死。整集 28 镜跑到第 13 镜（或上镜耗时 <15s 触发 60s 冷却）时，Ego 返回 `not_sent`，`runner.py:449` 立刻静默回退到有头 `upstream` gflow（且在 `unusual_activity` + `not_sent` 时也会直接切到 `upstream` 硬推）。
  3. **`looks_abnormal` 漏检 `details`/`stderr_tail`**：`upstream.py:543` 将 gflow 的 stderr 和 `failure_reasons`/`title` 放在 `error.details` 中，但 `lane.py:37-42` 只扫 `error.code`/`error.message`/`warnings`，未检查 `error.details`。当 gflow 非 JSON 退出且 stderr 含 `429`/`unusual activity` 时，风控退避与暂停完全不触发。
- **修复建议**：
  - 将账号级 `FlowLane` 移到统一路径（如 `~/.cache/gflow-next/flow_lane.json`，可被配置覆盖），让 `run`、`sync push`、`ego nb3`、`cu run`/`cu sending` 共用同一把锁与 `paused`/`last_submit_at` 状态；
  - 统一 Ego 与 `FlowLane` 的节流参数（取消 `nb3_generate.js` 的 12 次永久硬顶或改为可配置滚动窗口；遇到 `unusual_activity` 时禁止 `runner.py:449` 回退到下一后端）；
  - 扩展 `looks_abnormal()`，把 `error.details`（含 `stderr_tail`、`title`、`failure_reasons`、`remediation_hint`）纳入匹配。

---

## 二、Important（影响核心主流程可用性、账本准确性、合规或安全）

### I1. `video_veo.tmpl` + `compiler.py` 缺陷导致 `tier=draft`（Veo Lite LP）下 18/28 镜头被 lint 拦截
- **位置**：[compiler.py:460-493](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:460-493)、[compiler.py:511](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:511)、[compiler.py:124-126](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:124-126)、[video_veo.tmpl:10-19](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_veo.tmpl:10-19)
- **严重度**：`important`
- **失败场景**（已离线实测 `ben_birthday_ep01` + R4 精修卡全集 28 镜头）：
  - **18/28 镜头在 `draft` 模式下直接 `BLOCKED`**（包括精修过的 `s09` 和 `s18`）：
    - `video_veo.tmpl` 未渲染 `props_in_frame`，且 `repeat_bits` 对 static 道具只写 `"The giant red pail stays where it is."`（无数量词）、对 carried 道具（如 `s09` `red_bundle`）完全不输出 → 11 个带道具镜头触发 `L23_count_declared` error。
    - `repeat_bits` 仅拼了 `others` 而遗漏 `counts`，导致群体角色 `mice` 的不变量在 Veo 提示词中丢失 → 7 个镜头触发 `L24_invariants_present` error。
    - `video_veo.tmpl` 在 `duration > 4` 分支未输出 `style.medium_descriptor`（违背 [R4_prompting.md:211](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R4_prompting.md:211) “Veo 风格完整写一遍”）。
    - `shot.sfx` 为 `None` 时 `SFX: {{sfx}}.` 被 `normalise()` 清洗成孤立词 `SFX.`（`s01`/`s20` 复现）；静态镜头在首段重复输出两次景别（`Locked-off wide shot ..., wide shot:`）；多角色镜头因每段重复 `continuity_repeat` 在 `s19`(1553 字符)/`s22`(2098 字符) 触发 `L01_length` error。
    - `fmt_ts(t)` 用 `round()` 把 `preview_shot` 产出的 0.5s 边界做整数四舍五入，可能把合法 1.5s 段落压成 1s 或把 4.5s 拉成 5+s 触发 `L33`。
- **修复建议**：
  - 在 `video_veo.tmpl` 中为 `duration > 4` 补上道具数量声明、群体角色 count 不变量和完整风格描述，条件化 `{{#sfx}}SFX: {{sfx}}.{{/sfx}}`，对静态镜头避免重复拼接 `shot_size_words`，并控制多角色 `continuity_repeat` 长度以免超 1400 字符；`preview_shot` 面向 Veo 时对齐整数秒。

### I2. `compiler.py` 过滤前后列表 `zip` 错位，会导致不变量分类错误
- **位置**：[compiler.py:460-461](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:460-461)
- **严重度**：`important`
- **失败场景**：
  ```python
  invs = [strip_parens(i.phrase) for i in char.invariants if i.inject_when in VIDEO_TRIGGERS]
  counts = [p for i, p in zip(char.invariants, invs, strict=False) if i.feature == "count"]
  ```
  当角色卡片的第 1 条不变量是 `inject_when="image_only"`（或 `"visible"`），第 2 条是 `feature="count", inject_when="always"` 时，`invs` 比 `char.invariants` 短 1，两者 `zip` 错位，导致真正的 count 不变量被丢弃，或把其他不变量误当作 count 句首输出。
- **修复建议**：
  - 先过滤 `video_invs = [i for i in char.invariants if i.inject_when in VIDEO_TRIGGERS]`，再从 `video_invs` 中分别拆出 `counts` 和 `others`。

### I3. `_settle_receipt` 对 `accepted` 但无产物（含 `charged="maybe"` / `generation_failed`）提前永久关单账本
- **位置**：[runner.py:570-588](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:570-588)、[cli_run.py:317-333](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:317-333)
- **严重度**：`important`
- **失败场景**：
  - gflow 返回 `generation_failed` 或超时报错，携带 `operation_id` 且 `charged="maybe"`，无本地文件。
  - `_settle_receipt` 在 L574 立即将账本条目 `settle` 为终态 `confirmed`，随后 L585 因文件不存在把步骤标为 `unknown`。
  - 人工核实 Flow 已退回积分或未扣费后执行 `gflow-next reconcile <run> <shot> video --not-sent` 或 `--artifact take.mp4 --credits 0`，因 `cli_run.py:320,328` 只处理 `reserved`/`unknown` 条目，账本无法更正，预算永久多扣。
- **修复建议**：
  - 仅在产物就位或 `receipt.charged == "yes"` 且无 error 时 `settle`；对 `accepted` 但缺少产物或 `charged == "maybe"` 的情况应调用 `ledger.hold()` 保留在 `unknown`，留待对账时按实结算。

### I4. `_reconcile` 存在 4 处状态恢复缺陷（不推进、丢 `media_ids`/`credits`、忽略 `failed_safe`、覆盖 `ui_task_id`）
- **位置**：[runner.py:402-403](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:402-403)、[runner.py:583-588](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:583-588)、[runner.py:678-717](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:678-717)、[runner.py:876-887](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:876-887)
- **严重度**：`important`
- **失败场景**：
  1. CU 对账取回 `video` 产物后，`_reconcile` (L688-689) 未写入 `media_ids` 和 `credits`，导致紧接着的 `_step_upscale` (L881) 报错 `the video take has no Flow media id to upscale` 被阻塞。
  2. CU 对账确认未发送返回 `status="failed_safe"` 时，`_reconcile` (L683) 完全忽略它，步骤永远卡在 `unknown` 无法释放额度重提。
  3. `_step_keyframe` (L402) 与 `_step_upscale` (L879) 对账成功后状态变为 `done`，但代码只检查 `if st.status != "pending": raise StepStop(...)`，未像 `_step_video` (L841) 那样放行 `done`，导致必须多跑一次 `resume`。
  4. `upstream` 对账时若 checkpoint 是 `ACCEPTED` 但仍缺文件，`_settle_receipt` (L584) 再次调用 `_publish_reconcile` 撞上已有 `task_id` 返回 `None`，L585 的 `ui_task_id=task` 把原本有效的 `ui_task_id` 覆盖成 `None`，后续再也收不到 CU 结果。
- **修复建议**：
  - `_reconcile` 补齐 `media_ids`/`credits` 写回与 `failed_safe` 释放重置分支；`_step_keyframe`/`_step_upscale` 在 `st.status == "done"` 时直接 `return`；`_settle_receipt` 仅在原 `st.ui_task_id` 为空时发布新对账任务，避免覆盖。

### I5. `_publish_ui` 按 `self.root` 过滤参考图，常规跨目录布局下 CU 任务静默丢失全部参考图
- **位置**：[runner.py:193](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:193)、[runner.py:602-606](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:602-606)
- **严重度**：`important`
- **失败场景**：
  - 按 README 推荐目录布局：`--library ~/paoma-library`、`--root .`（仓库目录）。
  - 关键帧步骤回退到 CU 时，所有卡片参考图都在 `~/paoma-library/...` 下，不在 `self.root` 内。`_rel(f, self.root)` 全部返回 `None`，L605 静默跳过，发布出的 `UiTask.inputs.files` 为空 `[]`，CU 会话缺少参考图却仍可能提交。
- **修复建议**：
  - 发布 `UiTask` 前将位于 `self.root` 外的参考图拷贝（内容寻址）到 `.gflow-next/runs/<run_id>/ui/<task_id>/inputs/`（在 `asset_root` 内），或对丢失参考图显式报错而非静默丢弃。

### I6. `_external_layer` / `_external_keyframe` 固定写入 `image.png`，重做或驳回时必报 `FileExistsError`
- **位置**：[runner.py:790-791](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:790-791)、[runner.py:800-801](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:800-801)、[external_image.py:98-99](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/external_image.py:98-99)、[external_image.py:207](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/external_image.py:207)
- **严重度**：`important`
- **失败场景**：
  - 走 `codex_gptimage` 出图后执行 `review reject` 或改卡重跑，二次调用传相同 `out_dir`（如 `shots/s04/keyframe/gptimage`），`CodexGptImageProvider.generate()` 固定写 `out_dir / "image.png"`，而 `_output()` 禁止覆盖已有文件，直接抛 `FileExistsError` 令镜头 `failed`。
- **修复建议**：
  - 在 `out_dir` 中纳入 `attempt_id`（如 `f"gptimage-{attempt_id}"`），每次尝试写独立目录。

### I7. 注册表反复要求的 2K 关键帧缩放为 1920x1080 JPEG (<1MB) 防 Flow #719 拒收未在视频入口实现
- **位置**：[runner.py:154](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:154)、[runner.py:856-859](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:856-859)、[upstream.py:407-413](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:407-413)、[model_registry.yaml:111](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:111)、[model_registry.yaml:389](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:389)
- **严重度**：`important`
- **失败场景**：
  - `EpisodeRunner` 默认 `keyframe_resolution="2K"`（NB3 产出 2720x1530 PNG，通常 3–6 MB）。`_step_video` 直接把 `kf.outputs[0]` 原始 2K PNG 传给 `gflow video i2v --initial-frame`，容易触发已知的 Flow #719 上传拒收。
- **修复建议**：
  - 在 `_step_video` 传给 `upstream` 前，对超过 1920x1080 或 >1MB 的首/尾帧自动导出 1920x1080 JPEG (<1MB) 副本（保留原始 2K PNG 存档）。

### I8. `codex_gpt_image` 注册表上限 `16` 与实现上限 `5` 矛盾，且 `gptimage_layer` 缺失风格参考与无道具约束
- **位置**：[model_registry.yaml:724](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:724)、[external_image.py:217](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/external_image.py:217)、[compiler.py:571-635](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:571-635)、[gptimage_layer.tmpl:8-9](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/gptimage_layer.tmpl:8-9)
- **严重度**：`important`
- **失败场景**：
  1. 6 张参考图的镜头路由到 `codex_gpt_image` 时，因注册表写 `max_refs.total: 16`，`route_keyframe` 不报警，运行到 `CodexGptImageProvider` L217 `_references(prompt, 5)` 时崩溃抛 `ValueError`。
  2. `_layer_ctx` 完全未处理 `opts.style_ref`，`gptimage_layer.tmpl` 也未写“无多余道具/无其他物体”约束（及道具 `disambiguator`），不符合 [SYNTHESIS.md:23](/Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md:23) 和 [model_registry.yaml:732](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:732) 的明确要求。
- **修复建议**：
  - 将 `model_registry.yaml` 中 `codex_gpt_image.max_refs.total` 改为 `5`（与 `external_image.py` 实测上限一致）；在 `_layer_ctx` 中支持 `opts.style_ref`（缺失时给 warning），在 `gptimage_layer.tmpl` 中加入 `no extra props or other objects` 及 `disambiguator`。

### I9. 提示词 `lint.py` 存在多项误报与漏报
- **位置**：[lint.py:132-135](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:132-135)、[lint.py:195-205](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:195-205)、[lint.py:255-259](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:255-259)、[lint.py:417-423](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:417-423)、[lint.py:433-443](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:433-443)、[lint.py:512-517](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:512-517)、[video_veo.tmpl:7](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_veo.tmpl:7)
- **严重度**：`important`
- **失败场景**：
  - **漏报 (`L44_style_conflict`)**：L516 未加 `re.IGNORECASE`，输入 `"Clay"`, `"3d"`, `"pixar"` 全漏报。
  - **漏报 (`L40`/`L41`)**：`avoid_line()` 只匹配 `Avoid:`，而 `gptimage_keyframe/layer.tmpl` 使用 `Constraints:`，导致 `L40` 条数限制与 `L41` 动作否定检查对 gpt-image 模板失效。
  - **漏报 (`L34_timestamp_format`)**：L421 `\[\d+-\d+s\]` 不匹配小数时间戳（如 `[0-2.5s]`），且 `L21` 未做 R4 规定的改写检测（仅判断名字存在）。
  - **误报 (`L10_ref_labels`)**：`video_veo.tmpl:7`（ingredients/r2v 模式）输出 `Using the provided images: ...` 而非 `Image N is`，触发 `L10` error 100% 拦截 Veo r2v；且若正文重复引用 `Image 1:`，L203 误报 `out of order [1, 1]`。
  - **误报 (`L21_short_verbatim`)**：L258 区分大小写，`mice.name == "the two field mice"` 在句首大写为 `"The two field mice"` 时误报 `cast not named`（已在 `veo s18` 实测复现）。
  - **误报/漏报 (`L36_static_prop_as_destination`)**：未跳过 `Continuity:` 行（`"next to the giant red pail"` 会误报），同时不匹配带修饰语或 `approaches` 等常见动词。
- **修复建议**：
  - `L44`/`L21` 改为大小写不敏感；`avoid_line()` 同时兼容 `Constraints:`；`video_veo.tmpl` 的 ingredients 行改用 `Image {{n}} is ...` 形式或由 `L10` 识别；`L10` 去重后再检序号；`L36` 仅扫描动作段（排除 `Continuity:`/`Avoid:`）。

### I10. `plan_episode` 与 `runner.dry_run` 逻辑分裂：`plan` 在 draft 策略下全员误报 `L47`，`dry_run` 漏检分层镜头
- **位置**：[routing.py:525-546](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/routing.py:525-546)、[runner.py:1011-1015](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1011-1015)
- **严重度**：`important`
- **失败场景**：
  1. 用 `policy.yaml`（`quality: draft`）执行 `gflow-next plan` 时，`route_video` 将 9–12s 镜头路由到 8s `flow_veo_3_1_lite_lp`，但 `plan_episode` L546 直接拿未重定时的原 `shot` 编译提示词，导致几乎所有镜头在 `plan` 里触发 `L47_duration_cap` 误报 `lint_blocked`。
  2. `gflow-next run --dry-run` (L1011) 跳过了所有 `needs_alpha`/`composite` 镜头的关键帧提示词编译、lint 检查和 plate 文件存在性检查，导致 `dry-run` 报绿灯、实跑才炸。
- **修复建议**：
  - 在 `plan_episode` 中对 video 编译复用 `preview_shot(shot, duration)`；在 `dry_run` 中补齐分层镜头的 plate 存在检查与分层提示词编译/lint。

### I11. 并发读写、子进程清理与路径边界加固不足
- **位置**：[computer_use.py:196-205](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:196-205)、[computer_use.py:256-260](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:256-260)、[review.py:67-90](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/review.py:67-90)、[upstream.py:214-235](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:214-235)、[state.py:182-183](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/state.py:182-183)
- **严重度**：`important`
- **失败场景**：
  1. **CU `checkpoint.json` 无锁写**：`cu import` 与 `cu run` 并发调用 `mark_interrupted` / `import_result` 均做非加锁 Read-Modify-Write，可互相覆盖 `phase`/`imported`。
  2. **CU 产物导入未排除 `.gflow-next/` 内其他状态文件**：当 `asset_root == root` 时，`import_result` (L258) 仅排除了 4 个队列 JSON 文件名，允许将 `state.json`/`ledger.json` 或仓库源码作为 `artifact` 导入并通过校验。
  3. **`contact_sheet` 无锁且写固定临时名**：`review.py:87-89` 固定使用 `.contact_sheet.tmp.png` 且不拿 `.review.lock`，`run` 结束与 `review contact-sheet` 并发时会竞争删改导致 `FileNotFoundError`。
  4. **`upstream._run` 超时只杀主进程**：L214/234 未设 `start_new_session=True` 也未 `os.killpg`，`gflow` 有头模式超时后可能遗留孤儿 Chrome/Playwright 进程继续占着账号或完成延迟提交。
  5. **`shot_id` 未校验路径分隔符**：`state.py:183` 直接 `self.dir / "shots" / shot_id`，若 `shots.json` 含 `../`，文件写入会越出 `shots/` 目录。
- **修复建议**：
  - `UiQueue` 读写 `checkpoint.json` 与 `contact_sheet` 均加 `file_lock` 且使用 `mkstemp` 唯一临时名；`UiQueue.import_result` 拒绝整个 `queue_root` 下任何非明确产物的状态文件并校验扩展名/魔数；`upstream._run` 参照 `computer_use._run_codex` 使用 `start_new_session=True` + `os.killpg`；`shot_dir` 用 `_segment()` 校验 `shot_id`。

---

## 三、Nit（小瑕疵、文档/配置不一致与待实测项）

### N1. `compiler.py` 细节英文拼接错误
- **位置**：[compiler.py:483](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:483)、[video_omni.tmpl:26](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_omni.tmpl:26)
- **严重度**：`nit`
- **失败场景**：静态道具无 `position` 时，L483 生成 `where it is its place`（缺介词 `in`）；`shot.sfx` 末尾带句号时（如纯 draft 导入 `s09`），`Sound:` 行产出 `... with quiet autumn wind. only.`。
- **修复建议**：L483 改为 `"in its place"`；编译 `sfx` 和 `ambience` 时先 `.rstrip(" .;")`。

### N2. `README.md` 示例 `policy.yaml` 写 `account_tier: free_or_pro`，与 0 点 Veo Lite LP 路由冲突
- **位置**：[README.md:104](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/README.md:104)、[model_registry.yaml:212-214](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:212-214)
- **严重度**：`nit`
- **失败场景**：用户按 README 示例创建 `policy.yaml` 并设为 `free_or_pro`，`flow_veo_3_1_lite_lp` 在该档位无定价返回 `None`，draft 自动退回收费的 Omni 360p，违背 Ultra 账号 0 点预演的预期。
- **修复建议**：将 README 示例改为 `account_tier: ultra`（或省略以继承注册表默认 `ultra`）。

### N3. `doctor` 与 `run`/`cu` 检查的运行目录环境变量名不一致
- **位置**：[cli_doctor.py:105](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_doctor.py:105)、[cli_run.py:60](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:60)、[cli_cu.py:21](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_cu.py:21)
- **严重度**：`nit`
- **失败场景**：用户设置 `GFLOW_NEXT_ROOT=/data/work`，`run` 写入 `/data/work/.gflow-next/runs`，但 `doctor` 只读 `GFLOW_NEXT_RUNS_DIR`，实际检查的是当前目录的 `.gflow-next/runs`。
- **修复建议**：统一读取 `GFLOW_NEXT_ROOT` 推导 runs 目录。

### N4. `reconcile` 输错镜头名抛裸 `KeyError`；`cli_sync.py` 异常处理依赖 `status` 字段
- **位置**：[cli_run.py:311](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:311)、[cli_sync.py:58-59](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_sync.py:58-59)
- **严重度**：`nit`
- **失败场景**：`gflow-next reconcile ep01 s99 video --not-sent` 直接打印 Python `KeyError: 's99'` 堆栈；`cli_sync.py:58` 捕获 `FlowOperationError` 后调用 `emit(exc.receipt)`，若 receipt 未带 `status="error"` 会以 exit 0 退出。
- **修复建议**：在 `reconcile_cmd` 校验 `shot in state.shots` 否则抛 `ClickException`；`cli_sync.py` 在 `FlowOperationError` 块显式 `raise click.exceptions.Exit(1)`。

### N5. 产物拷贝使用非原子 `shutil.copyfile`/`copy2`
- **位置**：[runner.py:387](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:387)、[runner.py:938](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:938)、[upstream.py:606](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:606)、[cli_run.py:326](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:326)
- **严重度**：`nit`
- **失败场景**：大视频文件拷贝中途被 `SIGKILL`/断电打断，目标位置留下半截文件。
- **修复建议**：在 `jsonio.py` 补充 `atomic_copy_file(src, dst)`（同目录临时文件拷贝 + `fsync` + `os.replace`）统一替换。

### N6 [PLAUSIBLE]. `gflow 0.116` 对 `veo-lite-lp` 的 `--duration` 与 `--max-credits 0` 实测兼容性
- **位置**：[upstream.py:58](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:58)、[upstream.py:402-403](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:402-403)、[upstream.py:478-479](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:478-479)、[model_registry.yaml:136](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:136)
- **严重度**：`nit`（**PLAUSIBLE**）
- **失败场景**：`model_registry.yaml:136` 备注部分账号队列 Veo Lite 不显示时长选项，而 `upstream.py` 始终传 `--duration` 且草稿传 `--max-credits 0`；当前仅在离线 `fake_gflow.py` 中验证，若上游 `gflow 0.116` 对 `veo-lite-lp` 不认 `--duration` 或把 `--max-credits 0` 当“无上限/非法值”，会导致草稿阶段直接失败或跳过预算闸门。
- **修复建议**：上线前用单条离线/只读帮助检查及一次低风险实测核对 `gflow 0.116` 对 `--model veo-lite-lp --duration 8 --max-credits 0` 的参数解析行为。

---

## 四、简化建议（过度设计、重复代码与死代码）

1. **清理明确死代码与空壳**：
   - [ledger.py:142-143](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/ledger.py:142-143) `CreditLedger.confirm()` 与 [scheduler/__init__.py:20-29](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/__init__.py:20-29) `BudgetLedger` Protocol：Protocol 方法早已改叫 `settle()` 且全库无任何引用，可直接删除。
   - [adapters/flow_shapes.py](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/flow_shapes.py)：纯文档型常量与空 Protocol，全库无引用，建议移至研究文档，待真正启用 wire transport 时再建模块。
   - [routing.py:59-60](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/routing.py:59-60) `Registry.presets` 与 [model_registry.yaml:739-803](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:739-803) `routing_presets`：65 行 YAML 从未被代码消费，路由规则完全硬编码在 `routing.py` 中，容易与代码漂移，建议删除或改为数据驱动。
   - [video_omni.tmpl:15](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_omni.tmpl:15) 中的 `{{#camera}} {{camera}}{{/camera}}` 在 [compiler.py:517](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:517) 恒为 `None`，可删。
2. **统一 3 套文件锁实现**：
   - 合并 [scheduler/locks.py](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/locks.py)（线程+进程可重入）、[adapters/ego/bridge.py:23-33](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/bridge.py:23-33) (`local_lock`) 与 [assets/sync.py:229-230](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/assets/sync.py:229-230)（裸 `flock`）为一个公共锁模块；去掉 `RunStore._lock`（`file_lock` 内部已含 `RLock`）。
3. **合并多处重复常量与小工具**：
   - `KEYFRAME_EXTERNAL`（`routing.py:465` / `runner.py:62`）、`RUNS_DIR`（`observability.py:28` / `state.py:30` / `computer_use.py:25`）、`_emit()`（`cli.py` / `cli_run.py` / `cli_cu.py` / `cli_ego.py`）、`now()`/`_now()`（`state.py` / `upstream.py`）、`possessive()`（`compiler.py:107` / `importer.py:208`，两份实现还有微小行为差异）。
4. **消除 `dry_run()` 对 `EpisodeRunner.__new__` 的脆弱绕过**：
   - [runner.py:986-1033](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:986-1033) 手动拼装 9 个私有属性绕过 `__init__`，并与 `routing.py:plan_episode()` 功能重叠。建议抽一个无副作用的 `PlanContext`（或让 `EpisodeRunner.from_config(..., ports=Ports())` 支持只读 dry-run），避免两边逻辑持续分叉。
5. **收拢未接入的 `OpenAIImagesAPIProvider`**：
   - [external_image.py:311-379](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/external_image.py:311-379) 全库未装配，且 `runner.py` 写死 `max_usd_micros=0` 使其无法被调用；若当前阶段只用 NB3 + Codex 会员额度，可先标记暂缓或通过显式配置接入，减少维护面。

---

## 五、专项核对结论（路由注册表 vs `SYNTHESIS.md`）

- **已对齐项**：Omni 1.2 Flash 3–15s 阶梯计价（720p ≤10s 3 点/秒、>10s 6 点/秒；360p ≤10s 1 点/秒、>10s 2 点/秒）、Veo 3.1 Lite 5 点/条（Ultra）、Veo 3.1 Lite LP 0 点（Ultra）、Nano Banana 3/2.1/2 Lite 0 点、Nano Banana Pro 标记 `deprecated`/`selectable: false`（12-22 停用）、Omni 1.1 / Veo Fast / Veo Quality / Imagen 4 标记 `retired`/`selectable: false`、草稿优先 Veo Lite LP → Omni 360p、>10s 拆镜头建议，均与 `SYNTHESIS.md` 一致。
- **未对齐/未落地项**：见 **C6**（NB3 透明层模板仍写洋红抠像底）、**I7**（2K 关键帧喂 i2v 前未缩放到 1920x1080 JPEG）、**I8**（`codex_gpt_image` 注册表 `max_refs=16` 与实现 `5` 冲突、`gptimage_layer` 缺风格参考与无道具约束）。
