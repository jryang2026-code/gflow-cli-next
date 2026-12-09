# REVIEW_gemini.md 修复记录

- 基准：`next/main` HEAD `435fc136`（修复期间 P3b 已提交 `c730daef`）；未 commit，由总调度提交。
- 验证：`uv run pytest` **205 passed**（含新增 54 条回归测试）；改动文件 `uvx ruff check` 干净。
- “先失败后通过”：把 HEAD 导出到 scratch 副本，跑新测试 → 51 条失败；只补了新测试 import 用到的三个辅助函数（`exclusive_or_fail/LockBusy`、`atomic_copy_file`、`acquire_lane/lane_path`，旧代码不调用它们，所以不改变旧行为）。旧代码上仍通过的只有 3 条：两条接口冒烟测试（`acquire_lane`、`atomic_copy_file`）和一条反向守卫（`looks_abnormal` 对普通错误仍返回 False）。
- 测试文件：`tests/test_review_fixes.py`（单元）、`tests/integration/test_review_fixes.py`（DAG + fakes），下表用 `U::` / `I::` 指代。
- 统计：**fixed 33**（7 critical + 11 important + 5 nit，另 C2/I4/I9 有子项单独定性），**not-a-bug 4**（N6、I4-2、I1 子项“Veo 风格描述”、C2 子项“charged=no 映射本身”），**交给 P3b 3**（C7 的 Ego 脚本节流和 CLI 接线、N4 的 cli_sync），**deferred 3**。

## Critical

| # | 结论 | 说明 | 测试 |
|---|---|---|---|
| C1 | fixed | `_reuse_from` 只接管本 run 从未动过的关键帧（`pending`，且无 history、无 attempt）。在本 run 的 `reject.json` 里被驳回过的 sha 永远不会被复活。 | `I::test_C1_reject_after_reuse_from_regenerates_instead_of_reviving` |
| C2 | fixed（重新定性） | 查了上游 `gflow_cli/_errors/base.py`：`Charged = "no"/"maybe"/"yes"` 表示“Flow 是否可能计费”；`api/transports/_mc_common.py` 规定提交时异常活动拒绝如果只有一个拒绝帧、没有生成记录，就是 `"no"`。所以 `"no"` ≈ 未计费、也未生成，映射成 NOT_SENT 本身**不算错**（not-a-bug）。但有两点确实有问题：① `completed_media_ids` 是“已接受”的证据，应该优先；`operation_id` 可能只是本地 job id，不能当证据 → 已改 `upstream.interpret`。② R2 实测：“异常活动 / 本次生成不计费”提示之后成品照样出现。所以 runner 现在对“请求已发出（checkpoint 已写）+ 异常信号”的 NOT_SENT 一律按 **unknown** 处理：预算保留，发 CU 对账任务；`resume` 不会凭 checkpoint 自动放行，只能由 CU 结果或人工 `reconcile --not-sent/--artifact` 结算。进程内的自动重试循环已删除。 | `U::test_C2_completed_media_beats_charged_no`、`U::test_C2_operation_id_alone_is_not_a_media_id_when_nothing_was_charged`、`I::test_C2_unusual_activity_is_held_never_resubmitted_automatically`（同时改写了 `test_unusual_activity_backs_off_then_pauses_the_lane`） |
| C3 | fixed | `EpisodeRunner.run()` 在入口拿非阻塞的 `runs/<id>/.run.lock`（`locks.exclusive_or_fail`）。第二个进程立刻 `LockBusy`，CLI 把它转成 ClickException。 | `I::test_C3_one_process_per_run` |
| C4 | fixed | `_check_paused()` 移到 reserve 之前。新增 `_submit_slot()`：拿不到 lane（LanePaused、被中断）时释放预留。`_needs_ui` 发布失败时也释放。 | `I::test_C4_paused_lane_never_strands_a_reservation`、`I::test_C4_lane_paused_by_another_process_between_check_and_submit` |
| C5 | fixed（防御性） | 正常经过 UiQueue 时其实走不到：completed 结果必须经过带报价的 `sending` checkpoint，报价也必须一致。即便如此，`_collect_ui` 在报价为 None 时改按预留额结算并记账，不再记 0。 | `I::test_C5_cu_take_without_quote_counts_the_reservation` |
| C6 | fixed | ① 分层 lint 改为只针对该层实体（`Compiler._layer_shot`），并跳过 layer 目标的画外道具和 cast-total 规则；28 镜头分层提示词的拦截从 99 条降到 0。② NB3 两个 layer 模板按 R2 实测改成“真 alpha、无白底、无棋盘格”，不再用洋红抠像底；道具层的 `Exactly one {{prop_head_noun}}` 也避免了 canonical 描述重复。NB3 回 `accepted + invalid_artifact`（不透明）时按 0 点结算，回退到 gpt-image。③ 每层的在途尝试记在 `data.layer_inflight`；对账找回的一层只写回 `data.layers[ent]`，步骤回到 pending 继续画其余层并合成，不会再把单层当成整张关键帧。 | `I::test_C6_layer_lint_checks_only_that_layer`、`U::test_C6_nb3_layer_templates_ask_for_real_alpha`、`I::test_C6_opaque_nb3_layer_falls_back_to_gptimage`、`I::test_C6_reconciled_layer_does_not_finish_the_whole_keyframe` |
| C7 | fixed（本代理负责的部分） | `looks_abnormal` 现在也扫 `error.details`（stderr_tail/title/failure_reasons/remediation_hint）、`raw`、`observations`，以及任一层的 `abnormal_activity: true`；`from_ego` 保留该字段。Ego 返回异常活动后**不回退**到 upstream。CU：`mark_sending`（即 `cu sending`）要经过 `FlowLane.submit`：暂停时拒绝，同时遵守间隔并记录 `last_submit_at`；`cu run` 在 lane 暂停时不启动执行型任务；CU 导入的提交结果会回报 lane。新增 `scheduler.lane.acquire_lane(root)` / `lane_path(root)`，可用 `GFLOW_NEXT_LANE_FILE` 覆盖成账号级路径。`nb3_generate.js` 的硬编码节流以及 `sync push`/`ego nb3` 接入 lane 归 **P3b**。 | `U::test_C7_looks_abnormal_reads_details_and_the_explicit_flag[*]`、`U::test_C7_ego_abnormal_flag_survives_receipt_normalisation`、`U::test_C7_acquire_lane_is_shared_and_overridable`、`U::test_C7_cu_sending_refuses_while_the_lane_is_paused`、`U::test_C7_cu_sending_takes_the_lane`、`U::test_C7_cu_launch_waits_while_the_lane_is_paused`、`U::test_C7_cu_result_with_unusual_activity_feeds_the_lane`、`I::test_C7_ego_unusual_activity_does_not_fall_back_to_gflow` |

## Important

| # | 结论 | 说明 | 测试 |
|---|---|---|---|
| I1 | fixed | Veo 模板加了一行 `Continuity:`，写出全部角色/群体数量不变量和每个道具的数量、位置、“原地不动”子句；超过软长度时编译器去掉逐段重复；4 个以上角色时连续性用角色名；`SFX:` 改为有内容才输出；静态镜头不再重复景别；`fmt_ts` 改成四舍五入（half-up）；`preview_shot` 按整秒对齐。整集 28 镜头 draft 拦截 17 → 2，剩下两条都是卡片内容问题：s21 的 “bucket” 名词冲突、s28 单段 12 s（见 deferred）。子项“>4 s 分支缺 medium_descriptor”判 not-a-bug：`video_style_anchor` 已经写明介质（L46 检查），再补会超长度。 | `I::test_I1_draft_veo_prompts_pass_lint_for_the_whole_episode` |
| I2 | fixed | 先筛出 VIDEO_TRIGGERS 不变量，再拆分 counts/others。 | `U::test_I2_count_invariant_survives_a_filtered_invariant_before_it` |
| I3 | fixed | 已接受但没有产物时不再立刻结算，改为 `ledger.hold`（unknown），手工 `reconcile --artifact --credits N` / `--not-sent` 仍可更正。产物落盘后才 settle。 | `I::test_I3_accepted_without_artifact_stays_correctable` |
| I4 | 1/3/4 fixed，2 not-a-bug | ① CU 对账写回 `media_ids`（取自 effects）和 `credits`。③ keyframe/upscale 对账成 `done` 后在同一次 resume 里继续往下走。④ 重新发布对账任务失败时保留原 `ui_task_id`。② not-a-bug：对账任务的导入只接受 accepted；`failed_safe` 要求 phase=not_sent，而 `UiQueue._result_phase` 拒绝从 unknown 导回 not_sent，所以这个分支走不到，人工 `reconcile --not-sent` 是唯一出口。 | `I::test_I4_cu_reconcile_keeps_media_ids_and_continues_in_the_same_resume`、`I::test_I4_reconciled_keyframe_continues_to_qa_in_the_same_resume`、`I::test_I4_reconcile_keeps_the_existing_ui_task` |
| I5 | fixed | `--root` 外的参考图按内容寻址复制到 `runs/<run>/ui_inputs/` 再发布；缺文件就显式报错，不再静默丢弃。 | `I::test_I5_cu_task_carries_library_references` |
| I6 | fixed | gpt-image 输出目录改用 `_new_dir()`（`gptimage-…-N`），不覆盖旧图。另修了相关问题：`review reject` 会清空分层关键帧的 `data.layers`，否则驳回后只会用旧层重新合成。 | `I::test_I6_gptimage_redo_never_collides_with_the_first_take` |
| I7 | fixed | `_i2v_frame`：超过 1920×1080 或 ≥1 MB 的首帧，按内容寻址导出 ≤1920×1080、<1 MB 的 JPEG 给 gflow/CU。原 2K PNG 仍是关键帧的正式记录，审批 sha 不变。 | `I::test_I7_2k_keyframe_is_downscaled_for_i2v` |
| I8 | fixed | 注册表 `codex_gpt_image.max_refs.total` 改为 5。`gptimage_layer` 支持 `style_ref`（runner 传入场景板作风格参考，缺省时给 warning）；模板加入“no other objects or props”约束和道具 disambiguator。 | `U::test_I8_codex_gpt_image_ref_cap_matches_the_provider`、`U::test_I8_gptimage_layer_has_style_ref_and_no_props` |
| I9 | fixed | L44 改为不区分大小写；`avoid_line` 兼容 `Constraints:`，L40 按 `;` 计数；L34 识别小数时间戳；L10 先去重再检查序号，Veo ingredients 改成 `Image N is …`；L21 改为不区分大小写；L36 只扫动作段，排除 `next to/close to`，并补上 approaches/heads for/goes to 和最多两个修饰词。L21 的“改写检测”列为 deferred。 | `U::test_I9_*`（7 条） |
| I10 | fixed | `plan_episode` 编译视频提示词前，和 runner 一样用 `preview_shot` 重定时。`dry_run` 对分层镜头检查板图是否存在，并 lint 每一层；与 runner 共用 `_layer_plate/_layer_jobs`。 | `I::test_I10_plan_lints_the_retimed_draft_prompt`、`I::test_I10_dry_run_checks_layered_shots` |
| I11 | fixed | ① CU checkpoint 的读改写加了按任务的 `file_lock`。② `.gflow-next/` 下的非媒体文件（state/ledger/json/lock）不能作为产物导入。③ contact sheet 改为持 `.review.lock` + 唯一临时文件（`atomic_write_bytes`）。④ `upstream._run` 用 `start_new_session` 启动，超时时对整个进程组 SIGTERM，不退出再 SIGKILL。⑤ `RunStore.shot_dir`/`run_path` 拒绝 `/`、`\`、`..`、NUL。 | `U::test_I11_state_files_cannot_be_imported_as_artifacts`、`U::test_I11_checkpoint_writes_hold_the_task_lock`、`U::test_I11_contact_sheet_uses_a_unique_temp_file`、`U::test_I11_timeout_kills_the_whole_process_group`、`U::test_I11_shot_id_cannot_escape_the_run_dir` |

## Nit

| # | 结论 | 说明 | 测试 |
|---|---|---|---|
| N1 | fixed | `in its place`；sfx/ambience 去掉末尾标点。 | `I::test_N1_static_prop_without_position_reads_in_its_place` |
| N2 | fixed | README 示例改为 `account_tier: ultra` 并加注释；lane 一节同步更新了新行为。 | —（文档） |
| N3 | fixed | `doctor` 读取 `GFLOW_NEXT_ROOT/.gflow-next/runs`，`GFLOW_NEXT_RUNS_DIR` 仍然优先。 | `U::test_N3_doctor_follows_gflow_next_root` |
| N4 | fixed（cli_run 部分） | `reconcile` 遇到不存在的镜头报 ClickException；cli_sync 部分归 P3b。 | `I::test_N4_reconcile_unknown_shot_is_a_clean_error` |
| N5 | fixed | 新增 `jsonio.atomic_copy_file`/`atomic_write_bytes`，runner（reuse、reuse_from）、`reconcile --artifact`、upstream fetch 全部改用。 | `U::test_N5_atomic_copy_file` |
| N6 | not-a-bug | 查过上游 `cli_video.py`/`_cli_helpers.py`：`--max-credits` 是 `IntRange(min=0)`，判断用的是 `is not None`，所以 0 就是硬上限 0，不是“无上限”；Veo 的 `--duration` 接受 4/6/8，账号没有时长控件时在提交前拒绝（不扣费）。建议首次 draft 实跑时顺带确认。 | — |

## 简化建议

1. 死代码：删除了 `CreditLedger.confirm()`（它把 job_id 当 key，语义是错的）。`BudgetLedger` Protocol、`flow_shapes.py`、`routing_presets`、omni `{{#camera}}` 不动，因为它们不增加出错面。
2. 锁：`locks.py` 新增 `exclusive_or_fail`（run 锁）；ego/sync 的锁属于 P3b 文件，没有动。
3. 重复常量：runner 改为从 routing 导入 `KEYFRAME_EXTERNAL`，其余重复常量保持不变。
4. `dry_run` 的 `__new__` 绕过：没有重构，但分层逻辑已抽成 `_layer_plate/_layer_jobs` 供两边共用，降低分叉风险。
5. `OpenAIImagesAPIProvider`：不动。

## 给 P3b 的接口

```python
from gflow_next.scheduler.lane import acquire_lane, looks_abnormal, LanePaused
lane = acquire_lane(root)            # root = --root / GFLOW_NEXT_ROOT；GFLOW_NEXT_LANE_FILE 可指向账号级文件
with lane.write():                   # 上传 / 实体保存：先检查暂停，独占，不受提交间隔限制
    ...
with lane.submit(job_id):            # 生成提交：先检查暂停，遵守间隔/退避，记录 last_submit_at
    receipt = ...
    lane.report(looks_abnormal(receipt))   # 必须在 with 内
# LanePaused -> 建议退出码 4，并提示 `gflow-next resume`
```
Ego 回执带 `abnormal_activity: true`（顶层或 raw）即可被识别。

## Deferred / 遗留

- s21（“bucket” 同时是 Ben 的部件名和道具名）与 s28（单个 12 s 动作段）在 Veo/Omni 下仍被 lint 拦截：这是卡片/镜头内容问题，需要在卡片里改。
- L21 的“改写检测”（短描述被换词）没有实现。
- Lane 默认路径仍是 `<root>/.gflow-next/flow_lane.json`，没有默认改成 `~/.cache`（会破坏测试隔离），需要账号级共享时用 `GFLOW_NEXT_LANE_FILE`。
- NB3 透明层的新提示词没有实测（本次禁止打开 Flow）；第一次实跑时请确认下载的是 RGBA。不透明时会自动回退 gpt-image。
