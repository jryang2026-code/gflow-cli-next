# gflow-next 付费路径独立审查报告（REVIEW2）

- **审查日期**：2026-12-10
- **审查基准**：`/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/`，严格以 `HEAD`（`3244756015f97a808c9ee315d5e9807bae0ea7d2`）为准（全程通过 `git show 32447560:<path>` 核对源码与行号；另只读核对同仓上游 `src/gflow_cli/` 与 `/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/production.json`）。
- **验证方式**：只读静态审计 + 离线命令验证（`gflow --version` = `0.116.0`；`gflow video i2v/r2v --help`；`uv run gflow-next final/draft --episode .../ben-s01e03/production.json --dry-run --json`；`uv run pytest -q` 全部通过，工作区含并行代理改动共 218 passed）。未修改任何代码，未做 git 写操作，未打开 Flow，未执行任何生成命令。
- **放行建议**：**有条件放行**（见文末放行条件）。发现 **Critical 1 条 · Important 6 条 · Nit 6 条（含 1 条 PLAUSIBLE）**。

---

## 一、上轮保护项核对表（`REVIEW_gemini.md` / `REVIEW_fixes.md` → `32447560`）

> `U::` 指 [tests/test_review_fixes.py](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/tests/test_review_fixes.py)，`I::` 指 [tests/integration/test_review_fixes.py](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/tests/integration/test_review_fixes.py)。

| 编号 | 保护项 | 现在的代码位置（`32447560`） | 是否仍有效 | 对应测试 |
|---|---|---|---|---|
| **C1** | 驳回关键帧后 `resume` 不复活旧图 | 重构移除 `--reuse-from`，改集级 `approved.json` + `rejected` 校验：[takes.py:73-120](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/takes.py:73-120)、[runner.py:206-226](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:206-226)、[runner.py:435](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:435)、[runner.py:988-1006](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:988-1006) | **有效** | `I::test_C1_reject_after_reuse_regenerates_instead_of_reviving` |
| **C2** | `completed_media_ids` 优先于 `charged="no"`；`operation_id` 不单独当证据；异常活动 + checkpoint 强制转 `UNKNOWN` 冻结预算且无自动重试 | [upstream.py:170-192](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:170-192)、[runner.py:307-314](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:307-314)、[runner.py:602-612](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:602-612)、[runner.py:831](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:831) | **有效** | `U::test_C2_completed_media_beats_charged_no`、`U::test_C2_operation_id_alone_is_not_a_media_id_when_nothing_was_charged`、`I::test_C2_unusual_activity_is_held_never_resubmitted_automatically` |
| **C3** | 单 `run_id` 非阻塞 `.run.lock` 互斥，防双进程并发重提 | [locks.py:54-69](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/locks.py:54-69)、[runner.py:235](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:235)、[runner.py:335](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:335)、[cli_run.py:178](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:178)、[cli_episode.py:253](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_episode.py:253) | **有效**（`review approve --stage kf` 未锁 final run，见 F8） | `I::test_C3_one_process_per_run` |
| **C4** | `_check_paused` 在 `reserve` 之前；未入 lane 或 UI 发布失败时释放预留 | [runner.py:522-532](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:522-532)、[runner.py:586-590](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:586-590)、[runner.py:636-645](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:636-645)、[runner.py:795-802](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:795-802) | **有效** | `I::test_C4_paused_lane_never_strands_a_reservation`、`I::test_C4_lane_paused_by_another_process_between_check_and_submit` |
| **C5** | `_collect_ui` 在 `quote_credits=None` 时按预留额结算记账，不记 0 | [runner.py:815-818](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:815-818) | **有效** | `I::test_C5_cu_take_without_quote_counts_the_reservation` |
| **C6** | 分层单实体 lint、NB3 真透明模板 + 不透明回退 gpt-image、`layer_inflight` 对账不跳过合成 | [compiler.py:209](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:209)、[nb3_layer_character.tmpl:8](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/nb3_layer_character.tmpl:8)、[nb3_layer_prop.tmpl:7](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/nb3_layer_prop.tmpl:7)、[runner.py:504-512](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:504-512)、[runner.py:861-871](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:861-871) | **有效** | `I::test_C6_layer_lint_checks_only_that_layer`、`U::test_C6_nb3_layer_templates_ask_for_real_alpha`、`I::test_C6_opaque_nb3_layer_falls_back_to_gptimage`、`I::test_C6_reconciled_layer_does_not_finish_the_whole_keyframe` |
| **C7** | `looks_abnormal` 扫 `error.details`/`raw`/`abnormal_activity`；Ego 异常不回退；移除 JS 12 次/60s 硬节流；全入口接入 `FlowLane` | [lane.py:52-72](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/lane.py:52-72)、[backends.py:93-95](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/backends.py:93-95)、[runner.py:495-498](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:495-498)、[flow.py:309-312](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/flow.py:309-312)、[cli_sync.py:60-67](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_sync.py:60-67)、[cli_features.py:59-70](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/cli_features.py:59-70)、[computer_use.py:227-233,293-296,451-452](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:227-233) | **部分缺口**：`cli_cu.py:21` 未用 `find_root`/`GFLOW_NEXT_ROOT` 导致 `x cu` 可能绕过工作区 lane（见 **F3**） | `U::test_C7_*`（7 条）、`I::test_C7_ego_unusual_activity_does_not_fall_back_to_gflow` |
| **I1** | `video_veo.tmpl` 补 `Continuity:`、`{{#sfx}}`、超长降级、`preview_shot` 整秒对齐 | [video_veo.tmpl:13,22](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_veo.tmpl:13)、[compiler.py:184-188,477-538](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:184-188)、[runner.py:82-100](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:82-100) | **有效** | `I::test_I1_draft_veo_prompts_pass_lint_for_the_whole_episode` |
| **I2** | 先过滤 `VIDEO_TRIGGERS` 再拆分 `counts`/`others` | [compiler.py:479-481](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:479-481) | **有效** | `U::test_I2_count_invariant_survives_a_filtered_invariant_before_it` |
| **I3** | `accepted` 但缺本地产物时 `ledger.hold` 保留可对账，不提前 `settle` | [runner.py:695-703](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:695-703) | **有效** | `I::test_I3_accepted_without_artifact_stays_correctable` |
| **I4** | CU 对账写回 `media_ids`/`credits`；keyframe/upscale 对账同轮继续；不覆盖原 `ui_task_id` | [runner.py:275,680-686,699-701,815-820,1135](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:815-820) | **有效** | `I::test_I4_*`（3 条） |
| **I5** | `--root` 外参考图内容寻址暂存到 `ui_inputs/`，缺文件显式报错 | [runner.py:747-757](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:747-757) | **有效** | `I::test_I5_cu_task_carries_library_references` |
| **I6** | gpt-image 使用 `_new_dir()` 防重做冲突；`reject` 清空 `data.layers` | [runner.py:224-225,958-986](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:958-986) | **有效** | `I::test_I6_gptimage_redo_never_collides_with_the_first_take` |
| **I7** | `_i2v_frame` 将 >1920×1080 或 ≥1 MB 首/尾帧导出 JPEG（防 Flow #719） | [runner.py:51-52,1045-1046,1108-1132](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1108-1132) | **有效** | `I::test_I7_2k_keyframe_is_downscaled_for_i2v` |
| **I8** | `codex_gpt_image.max_refs.total = 5`；`gptimage_layer` 带 `style_ref` 与无多余道具约束 | [model_registry.yaml:724](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:724)、[compiler.py:362-368](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:362-368)、[runner.py:902-911](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:902-911)、[gptimage_layer.tmpl:9-10](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/gptimage_layer.tmpl:9-10) | **有效** | `U::test_I8_*`（2 条） |
| **I9** | `lint.py` 7 项误报/漏报修复（L44/Constraints/L34/L10/L21/L36） | [lint.py:132-142,204-213,264-268,427-432,443-455,526-530](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/lint.py:132-142)、[video_veo.tmpl:7](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/templates/video_veo.tmpl:7) | **有效** | `U::test_I9_*`（7 条） |
| **I10** | `dry_run` 检查分层底板与逐层 lint；重构后已删除分裂的 `plan_episode` 和 `__new__` 绕过 | [runner.py:1063-1068,1196-1241](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1196-1241) | **有效** | `I::test_I10_dry_run_checks_layered_shots`、`I::test_I10_plan_lints_the_retimed_draft_prompt` |
| **I11** | CU checkpoint 锁、禁导状态文件、contact sheet 锁+原子写、`upstream` 杀进程组、`shot_id`/`run_id` 禁路径穿越 | [computer_use.py:139-145,304-308](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:139-145)、[review.py:31,49](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/review.py:31)、[upstream.py:210-235](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:210-235)、[state.py:146-149,182-185](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/state.py:146-149) | **有效** | `U::test_I11_*`（5 条） |
| **N1–N5** | `in its place`/标点、README 去掉 `free_or_pro`、`doctor` 读 `GFLOW_NEXT_ROOT`、`reconcile` 未知镜头报错、`atomic_copy_file` | [compiler.py:503,577-578](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/prompts/compiler.py:503)、[README.md:1-63](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/README.md:1-63)、[cli_doctor.py:104-110](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_doctor.py:104-110)、[cli_run.py:173-174](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:173-174)、[jsonio.py:55-70](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/jsonio.py:55-70) | **有效**（`cli_sync.py:73-74` 仍未显式 `Exit(1)`，见 F8） | `I::test_N1_*`、`U::test_N3_*`、`I::test_N4_*`、`U::test_N5_*` |

---

## 二、五大重点专项核对结论

### 1. `final` 全链路与 6 个具体失败场景
`final` 主链路：`cli_episode.final`（强校验 `--max-credits`，不传则 `UsageError`）→ `EpisodeRunner`（`episode_workflow=True`，关闭 `upscale`，单进程 `.run.lock`，只认已审批且 `input_digest` 匹配的关键帧，不生成关键帧）→ `_episode_video_submit`（`lane.write(wait_for_backoff=True)` 下调 Ego `quote_only=True` 读取实时报价 `credits`）→ `_port_submit`（`ledger.reserve(attempt_id, job_id, credits)`）→ `lane.submit` → `UpstreamAdapter.submit`（**必定携带 `--max-credits <单镜报价>`**，见 [upstream.py:422,463-464](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:422)，已核对上游 `gflow 0.116` `generation_route.py:341` 与 `migrated_composer.py:426-451`：带 `--max-credits` 时强制走 UI 并在提交前二次读取报价，超限/不可读/变动即以 exit 45、`charged="no"` 拒提）→ `_record_receipt` / `_settle_receipt` → `_register_final`。

| 失败场景 | 当前代码行为 | 结论 |
|---|---|---|
| **① 报价读不到** | `composer.js:48` 抛 `quote_unknown`（`credits: null`）；[runner.py:1100-1102](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1100-1102) 校验 `status == "ok"`、`type(credits) is int`、`credits > 0` 且 `not abnormal`，不满足即 `_block`，不预留预算、不调 `gflow`。 | **安全**（但未检 `submit_enabled`，见 F8） |
| **② 报价与实际扣费不同** | `gflow` 报价 > Ego 报价：`--max-credits <ego_quote>` 在上游提交前拦截（exit 45 → `NOT_SENT` → 释放预留）；`gflow` 报价 < Ego 报价：[runner.py:686](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:686) 用 `receipt.quoted_credits` 结算并退回差额；`gflow` 未返回 `quoted_credits` 则按预留额结算并标 `estimated=True`；`accepted` 但缺文件则 `hold` 留待人工 `reconcile --credits` 修正。 | **安全**（注：`gflow` 不核对账户余额前后差，仅信 UI 提交前报价） |
| **③ 提交后进程被杀** | `upstream.py:492` 在 `Popen` 前原子写 `checkpoint(phase="sending")`。若在此前被杀：`_recover_interrupted` 释放预留并重置；若在此后被杀：下次运行进入 `unknown` + `ledger.hold`，绝不重提；若 `gflow` 已写 `phase="accepted"` 且本地文件已落盘：`_reconcile` 自动完成 fetch、记账与 `done`。 | **不重复扣费**，但有对账任务缺失与孤儿进程风险（见 **F6**） |
| **④ 同一镜头 x2** | `final` 无 `--count` 参数，[runner.py:1035,1080](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1035) 硬编码单次 `count=1`；同参数重跑 `final` 命中 `_fresh` 幂等跳过；若人工 `review reject --stage vf` 后再跑 `final`，会在同一 `ledger.json` 累计上限内再预留并生成 `vf_t02`（两次分别记账）。 | **受控** |
| **⑤ `--max-credits` 小于单镜报价** | Ego 报价后 `_port_submit` L645 `ledger.reserve` 抛 `BudgetExceeded` → `_block`，不进入 `lane.submit`、不调 `gflow`。实测 `test_episode_workflow_chooses_fixes_quotes_and_exports` 已覆盖。 | **安全**（注意全集 7 镜需 **162** 点，见 **F7**） |
| **⑥ `resume` 时 `approved` 改变** | 改成不匹配 `input_digest` 或被 `reject` 的图：`_step_qa`/`_step_keyframe` 拦回 `waiting_review`，不花钱；但改成**同 `input_digest` 的另一张图**（如 x2 另一版或 `fix` 图）会触发静默重生成并再次扣费，且若原视频在 `unknown` 状态会同轮对账后立即二提（见 **F5**）。 | **有风险**（见 **F5**） |

### 2. `draft` 档能否提交非 0 报价（Python + Ego JS 双层检查）
- **草稿视频（Veo Lite LP）**：`routing.py:345,353-354` 锁死 `flow_veo_3_1_lite_lp` 且 `cost == 0`；`flow.py:209-210`（Python 层）与 `video_generate.js:88-90`、`composer.js:49-50,145-147`（JS 层）三重拦截非 LP 与 `credits !== 0`，**无法提交非 0 视频**。
- **草稿关键帧（NB3）存在 Critical 绕过路径（见 F1）**：Ego 自身有 `composer.js:49,145` 拦截非 0，但一旦 Ego 返回 `quote_nonzero` / `quote_unknown`（`phase="not_sent"`），[runner.py:495-498](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:495-498) 会**静默回退到上游 `gflow image`**，而 `gflow image` 完全不支持 `--max-credits`！
- **`review fix` / `x ego`**：`nb3_edit.js`、`nb3_generate.js`、`video_generate.js` 均走 `composer.js` 强校验 `credits === 0` 且无上游回退；`cli_features.py:152-153` 与 `flow.py:209-210` 双层拦截非 `lp` 的非 `quote_only` 视频提交；`tool-quote` 只读不生成。

### 3. `FlowLane` 入口覆盖审计
| 入口 | 是否走 `FlowLane` | 共享同一 `flow_lane.json`？ | 备注 |
|---|---|---|---|
| `draft` | 是（`lane.submit`） | 是（`workspace.root`） | 关键帧、透明层、草稿视频均覆盖 |
| `final` | 是（报价 `lane.write(wait_for_backoff=True)` + 提交 `lane.submit`） | 是（`workspace.root`） | 异常信号触发退避与 3 次熔断 |
| `review fix` | 是（`runner.fix` → `_ego_action` → `lane.submit`） | 是（`workspace.root`） | 未捕获 `LanePaused` 友好退出（见 F8） |
| `sync` / `x sync push` | 是（`lane.write(wait_for_backoff=True)`） | 是（`workspace.root` / `find_root`） | `plan`/`pull` 为只读 snapshot |
| `x ego *` | 是（生成 `lane.submit`，报价/tool-quote `lane.write()`） | 是（`find_root` / `GFLOW_NEXT_ROOT`） | `quote_only` 未传 `wait_for_backoff=True`（见 F8） |
| `x cu` | 是（`mark_sending` 调 `lane.submit`，`launch_ui_task` 检 `paused`，`import_result` 调 `lane.report`） | **否**（`cli_cu.py:21` 默认 `"."` 且不读 `GFLOW_NEXT_ROOT`） | 子目录或用 `GFLOW_NEXT_ROOT` 时绕过主 lane（见 **F3**） |

### 4. `export` 是否只导出 `approved` 的 take
- [cli_episode.py:299-317](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_episode.py:299-317) 与 [takes.py:73-90](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/takes.py:73-90) 严格校验：必须在 `approved.json` 中、文件存在、SHA-256 一致、不在 `rejected` 列表，且视频的 `keyframe_sha256` 必须等于当前批准关键帧的 SHA-256；过期文件会自动从 `work/` 清理。
- **但有两点必须注意（见 F4）**：① `export` 在没有 `vf` 时会**静默回退导出已批准的草稿 `vd`**；② `final` 跑完单镜后 `_register_final` 会**自动把 `vf` 写入 `approved.json`**，未经人工审片即可被 `export`。

### 5. 预估（162 点）vs R2 实测逐秒价核对
- **完全一致**。R2 实测（[R2_flow_recon.md:32-37](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R2_flow_recon.md:32-37)）Omni 1.2 Flash 720p x1 为 **3–10s 每秒 3 点**（6s=18、8s=24）、11–15s 超出部分每秒 6 点，[model_registry.yaml:68-78](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/data/model_registry.yaml:68-78) 与 [routing.py:194-215](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/routing.py:194-215) 公式逐秒吻合。
- `ben-s01e03` 离线 `final --dry-run --json` 实测：`sh010`（6s, 18 点）+ `sh020`–`sh070`（6 × 8s, 每镜 24 点）= **54 秒 / 162 点**（`sh050` 为 `frames` 模式，其余 6 镜为 `i2v`，全部 0 lint error，不跑 upscale）。实操差异见 **F7**。

---

## 三、Findings

### F1 [critical]：`draft` 档关键帧在 Ego 拦截 `quote_nonzero` / `quote_unknown` 时静默回退到无 `--max-credits` 的上游 `gflow image`
- **位置**：[runner.py:488-498](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:488-498)、[upstream.py:421-422](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:421-422)、[upstream.py:463-464](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:463-464)
- **失败场景**：
  1. 在 `gflow-next draft` 中生成非透明关键帧（`transparent=False`），`_backends()` 返回 `["ego", "upstream"]`。
  2. 若 Flow 对 NB3 突然开始计费（或限额后改为收费），Ego `composer.js:49` 正确拦截并返回 `status="error", code="quote_nonzero", phase="not_sent"`（同理 `quote_unknown`）。
  3. [runner.py:495-498](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:495-498) 只排除了 `wants_ui`、`pending_submission` 和 `looks_abnormal`，**没有排除 `quote_nonzero` / `quote_unknown`**，于是 `continue` 切到 `upstream` 后端。
  4. `upstream.py:422` 对 `op == "image"` 设 `supports_max_credits=False`（已查上游 `src/gflow_cli/cli_image.py`，`gflow image` 确实没有任何 `--max-credits` 能力），`ledger.reserve(..., 0)` 又因注册表写死 NB3 为 0 点而放行，最终在 `draft` 档**绕过 0 点闸门直接向 Flow 提交收费出图**。
- **修复建议**：
  - 在 `runner.py:495-498` 禁止在 `receipt.error.code in {"quote_nonzero", "quote_unknown", "model_not_allowed", "pending_submission"}` 时回退；
  - 在 `config.episode_workflow and config.tier == "draft"`（或 `max_credits == 0`）下，除非用户显式指定 `keyframe_backend="upstream"`，否则禁止关键帧自动回退到无实时报价保护的 `gflow image`。

### F2 [important]：`final` 的 `r2v` 模式向 `gflow video r2v` 传角色名而非角色实体 UUID，且缺少 `--reference-entity-name`
- **位置**：[runner.py:1084-1089](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1084-1089)、[upstream.py:413-414](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:413-414)
- **失败场景**：
  - 上游 `gflow 0.116`（`src/gflow_cli/cli_video.py:133-144`、`src/gflow_cli/api/transports/_mc_common.py:611-638`）要求 `--reference-entity` 传 Flow CHARACTER 实体 ID（UUID），并配对 `--reference-entity-name` 传显示名；缺失后者时迁移编辑器直接以 exit 36 拒收（不扣费）。
  - `runner.py:1089` 错误地传了 `reference_entities=[char["name"] for char in chars]`，且未传 `reference_entity_names`；`upstream.py:413-414` 也不透传 `--reference-entity-name`。
  - 注：`ben-s01e03` 7 镜无 `r2v` 镜，不阻断本集首次付费，但后续任何带同步角色的 `r2v` 正式镜必失败。
- **修复建议**：`runner.py:1089` 改为传 `reference_entities=[char["id"] for char in chars]` 与 `reference_entity_names=[char["name"] for char in chars]`，`upstream.py:413-414` 补齐 `--reference-entity-name`。

### F3 [important]：`gflow-next x cu` 未接入 `find_root` / `GFLOW_NEXT_ROOT`，容易绕过工作区共享 `FlowLane`
- **位置**：[cli_cu.py:21](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_cu.py:21)、[computer_use.py:227-229](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/computer_use.py:227-229)
- **失败场景**：
  1. `cli_cu.py:21` 写死 `default="."` 且仅读 `GFLOW_NEXT_CU_ROOT`，而 `draft`/`final`/`sync`/`x ego`/`x resume` 均用 `find_root` + `GFLOW_NEXT_ROOT`。在子目录运行 `gflow-next x cu run/sending`，或仅设 `GFLOW_NEXT_ROOT` 时，CU 会读写另一份 `flow_lane.json`，绕过主通道的 `paused` 熔断、锁与提交间隔。
  2. `mark_sending` 仅在写 `checkpoint.json` 时瞬时持锁，点击提交阶段锁已释放，并发 `lane.write()`（`sync`/`final` 报价）可能与 CU 操作重叠。
- **修复建议**：将 `cli_cu.py:21` 改为 `default=find_root` 并兼容 `GFLOW_NEXT_ROOT`；跨命令/多终端操作时统一设置环境变量 `GFLOW_NEXT_LANE_FILE` 指向账号级路径。

### F4 [important]：`export` 静默回退导出草稿 `vd`，且 `final` 生成完毕自动写入 `approved.json["vf"]`
- **位置**：[cli_episode.py:305-310](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_episode.py:305-310)、[runner.py:1152-1158](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1152-1158)
- **失败场景**：
  1. `draft` 阶段批准过 `vd`，随后 `final` 某镜失败/阻塞（如 `sh050` 缺尾帧或 `sh070` 超预算）；此时执行 `gflow-next export`，`for stage in ("vf", "vd"):` 会静默把草稿 `vd` 拷入 `work/clips/<shot>.mp4`，汇总仅输出 `Exported N approved clips`，成片混入低质草稿无提示。
  2. `_register_final` 在 `final` 落盘后直接批准 `vf`，若未人工审片就 `export`，异常画面也会被导出。
- **修复建议**：为 `export` 增加 `--final-only`（或输出每镜导出的 `vf`/`vd` 来源明细）；本次实跑后先逐镜人工审看 `takes/<shot>/*_vf_*.mp4` 再执行 `export`。

### F5 [important]：`resume` 时 `approved.json` 改动会无确认重新扣费，且 `unknown` 对账恢复同轮可能二次提交
- **位置**：[runner.py:274-283](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:274-283)、[runner.py:988-1002](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:988-1002)、[runner.py:1033-1042](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1033-1042)
- **失败场景**：
  1. 已付费完成 `sh020` 后，在草稿评审里把 `approved.json["sh020"]["kf"]` 换成了同 `input_digest` 的另一张图（如 `kf_t02` 或 `fix_t01`），随后跑 `x resume` 仅想继续其他镜头 → `_adopt_approved` 静默换图 → `_step_video` 发现 `keyframe` sha 变更即自动再花 24 点重做 `sh020`。
  2. 若 `sh020:video` 原先因崩溃停在 `unknown`（但本地 checkpoint 已 `accepted` 且成品已落盘），在对账前改了 `approved.json["sh020"]["kf"]` 再跑 `x resume`：`_step_keyframe` 先把关键帧换成新图，`_step_video` 对账结清旧视频后紧接着又因 sha 变更在同一轮 `resume` 发起第二次付费提交。
- **修复建议**：对账恢复（`recovered`）或 `x resume` 检测到已付费完成的镜头因 `approved.json` 变更将触发重抽时，默认提示或暂停，要求显式通过 `final --shots <sid>` 确认重抽。

### F6 [important]：`final` 遭 `SIGKILL` 后 `_recover_interrupted` 未回填 `reconcile_task` / CU 对账任务，且 `gflow` 孤儿进程可能继续扣费
- **位置**：[runner.py:308-314](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:308-314)、[upstream.py:235](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/upstream.py:235)
- **失败场景**：`upstream._run` 以 `start_new_session=True` 启动 `gflow`。若 `gflow-next` 在提交中途被 `SIGKILL`，`gflow` 可能在后台继续完成生成并把 `.mp4` 写入 `shots/<sid>/video/gflow/`，而 `checkpoint.json` 停留在 `phase="sending"`。下次运行虽会安全地将步骤置为 `unknown` 并 `ledger.hold` 锁住预算（不重提），但 `_recover_interrupted` 既丢弃了 `ledger.hold()` 返回的 `reconcile_task` 路径，也没发布 CU 对账任务（`ui_task_id=None`）。
- **修复建议**：`_recover_interrupted` 将 `reconcile_task=str(task)` 写回 `StepState` 并补发只读 CU `reconcile` 任务；实操若遇 `unknown`，先检查 `shots/<sid>/video/gflow/` 与 Flow 项目页，再用 `gflow-next x reconcile` 结案。

### F7 [important]：`ben-s01e03` 首次付费的 3 个实操差异（162 vs 160、`sh050` 缺尾帧、`sh010` 模型覆写）
- **位置**：[routing.py:342-360](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/routing.py:342-360)、[production.json](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/production.json)
- **说明**：
  1. 7 镜总估算 **162 点**（`sh010` 18 + `sh020`–`sh070` 6×24）。若给 `--max-credits 160` 跑全集，前 6 镜花完 138 点后 `sh070`（24 点 > 剩余 22 点）会被预算闸门拦截；要全集跑完需给 `--max-credits 162`。
  2. `sh050` 依赖尾帧 `takes/sh050/ben-s01e03_sh050_ef_t01.png`（当前缺失，`runner.py:1031` 会在报价前阻塞；若本轮跳过 `sh050`，其余 6 镜为 **138 点** ≤ 160）。
  3. `production.json` 中 `sh010` 原标 `veo-lite`（Ultra 5 点），被 `episode_video()` 统一覆写为 Omni 720p（18 点），多 13 点，请确认符合预期。

### F8 [nit]：其他边界瑕疵与实测注意点
1. [runner.py:1100-1102](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1100-1102)：Ego `quote_only` 已返回 `submit_enabled` / `submit_disabled_reason`（[video_generate.js:108-109](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/scripts/video_generate.js:108-109)），但未检查 `submit_enabled is False`，按钮不可用时仍会拉起 `gflow`。
2. [cli_episode.py:283](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_episode.py:283)：`review fix` 未捕获 `LanePaused`（虽安全拒提，但会吐 traceback 而非 exit 4）。
3. [cli_episode.py:251](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_episode.py:251)：`review approve/reject`（默认 `stage=kf`）只锁 `<ep>-draft/.run.lock`，不锁 `<ep>-final/.run.lock`。
4. [cli_features.py:62](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/adapters/ego/cli_features.py:62)：`x ego * --quote-only` 调 `lane.write()` 未传 `wait_for_backoff=True`。
5. [cli_sync.py:73-74](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_sync.py:73-74)：`FlowOperationError` 块未显式 `Exit(1)`（若回执缺 `status` 字段会 exit 0）；[cli_run.py:128-131](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/cli_run.py:128-131) `x resume` 在拿 `.run.lock` 前就调用了 `lane.unpause()`。
6. **[PLAUSIBLE]** [runner.py:1098-1104](/Volumes/1TB/个人项目/gflow-cli-next/next/gflow-next/src/gflow_next/scheduler/runner.py:1098-1104)：`final` 每镜先后经 Ego Lite（上传+报价）和 `gflow 0.116`（上传+提交）两套浏览器会话操作同一项目。需确认两套浏览器登录**同一 Ultra 账号**且 `gflow` profile 登录有效，并关注双会话频次是否更易触发风控。

---

## 四、首次付费放行条件（Checklist）

1. **修复 F1**（禁止 `draft` 关键帧在 `quote_nonzero` / `quote_unknown` 时回退无 `--max-credits` 的 `gflow image`），或在本次付费前后不执行 `draft` 关键帧生成。
2. **单镜冒烟先行**：先跑 `gflow-next final --shots sh010 --max-credits 18` 验证 Ego 实时报价 → `gflow --max-credits 18` → 落盘 → 账本结算全链路，确认余额扣减与账本一致后再跑其余镜头。
3. **核对预算与尾帧**：全集 7 镜需 `--max-credits 162` 且补齐 `sh050` 尾帧；若暂缺 `sh050` 尾帧，其余 6 镜为 138 点（`--max-credits 160` 足够）。
4. **人工核片与谨慎 `resume`**：跑完 `final` 先看 `vf` 成品再 `export`（并确认未混入 `vd`）；运行期间及 `unknown` 未结案前不改 `approved.json`；跨工具操作设 `GFLOW_NEXT_LANE_FILE`。
