# L1 ben-s01e03 正式档（付费）实跑报告

- 时间：2026-12-10，10:18（第一次冒烟）→ 10:36（导出完成）。代码基线为 `257d7256`，之后的改动未提交。
- Flow 项目：`457a583e-5927-4387-b711-10a5829d6db5`。生成模型为 Omni 1.2 Flash，720p、8 秒、x1，首帧 i2v；sh050 用首尾帧（kf_t01 → ef_t01）。
- **余额：23,952 → 23,808，实扣 144 点**。这与 run ledger 一致：6 镜 × 24，全部 confirmed，没有 held 或 unknown。余额由 `gflow credits list` 读取；该 profile 与 Ego 是同一账号，开跑前两边都读到 23,952。
- **风控**：正式档没有出现「异常活动」（lane `abnormal_streak=0`）。草稿档的 1 次已在 L1_draft_run.md 中记录。
- **成片 contact sheet**：`/Volumes/1TB/个人项目/paoma-dub/.gflow-next/review/ben-s01e03/vf/contact_sheet.png`，6 条 vf，每条 4 帧。
- **导出**：`paoma-dub/episodes/ben-s01e03/work/keyframes/sh0x0.*` 和 `work/clips/sh0x0.mp4`，7 镜齐全。逐个核对过 sha，均与 approved.json 一致。sh010 是 `vd_t01`，按指示作为成片。
- 测试：`uv run pytest` 242 passed；`ruff check src tests` 通过。

## 逐镜

| 镜 | 报价 | 实扣 | gflow 提交→落盘 | 尝试次数 | 6 帧自检结论 |
|---|---|---|---|---|---|
| sh010 | 未跑 final | 0 | — | — | 沿用草稿 `vd_t01`（Veo 3.1 Lite LP），已导出为 `work/clips/sh010.mp4` |
| sh020 | 24 | 24 | 98 s | 1 次付费；此前有 1 次报价 36 被拦，未提交 | ✅ Ben 一直是四轮、单臂、戴安全帽；落叶飘过，挖斗抬起；没有多余道具；彩铅风格一致 |
| sh030 | 24 | 24 | 96 s | 1 | ✅ 一只红桶（底板）；Ben 和田鼠稳定，风车一支；没有变形 |
| sh040 | 24 | 24 | 97 s | 1 | ✅ 第 2 帧挖斗处有一团尘土拖影，属轻微问题；角色和道具都正确 |
| sh050 | 24 | 24 | 116 s | 1 | ✅ 首尾帧模式：挖斗把田鼠举到彩旗高度，与尾帧吻合；第 5 帧有轻微运动模糊 |
| sh060 | 24 | 24 | 99 s | 1 | ✅ 田鼠近景，风车转动；镜头略微上移，挖斗边沿出画，可以接受 |
| sh070 | 24 | 24 | 97 s | 1 次付费；此前 2 次报价阶段 UI 失败，未提交 | ✅ 一只红桶（底板）；田鼠在挖斗里，风车一支；Ben 稳定 |

没有任何一镜需要重拍，无重拍费用。整个阶段（含修 bug）用了约 18 分钟。

vf 的批准方式：`final` 落盘后会自动把 vf 写入 approved.json（REVIEW2 F4 指出的行为）。我逐镜抽 6 帧自检，全部通过，所以保留了这些批准，没有撤回任何一条。

## 预算口径说明

`--max-credits` 是整个 run 的累计上限，ledger 的 cap 计入已花的部分。冒烟阶段 sh020 已在同一 run（`ben-s01e03-final`）里花掉 24，所以后 5 镜用的是 `--max-credits 144`（24 + 120），新增花费仍然封顶 120。全程没有余量可用于重拍：如果出现需要重拍的镜头，我会停下来报告，而不是加钱。

## 修掉的 bug（都有回归测试，测试先失败后通过）

20. **（险情）Omni 时长滑块按位置设置，而不是按秒**：滑块 `value` 是位置 0..12，对应 3..15 秒。脚本把它设成 8，结果是 **11 秒，报价 36**。回读也读的是同一个 value，于是「8 == 8」通过了校验。
    - 修法：设置和回读都改为看面板上显示的「N 秒」，设置后再核对一次（`video_generate.js::sliderSteps`、`composer.js::shownSeconds`）。
    - 测试：`test_omni_duration_is_set_and_read_in_shown_seconds_not_slider_position`。
    - 如果没有修，冒烟时预算闸（24）也会拦下这次提交；但给更宽的上限跑全集，就会按 11 秒多付钱。
21. **正式档报价必须等于注册表估价**：原逻辑只检查报价大于 0，现在报价 ≠ 路由估价时直接 blocked，不提交（`Omni quote X != expected Y; not submitted`）。正是这条拦下了上面的 36。
    - 测试：`test_episode_workflow_chooses_fixes_quotes_and_exports`（fake 的报价改为按秒计价，并新增 33 ≠ 27 的拦截断言）。
22. **资源选择器搜索太早放弃**：sh070 的首帧是几分钟前上传的（命中缓存，所以不走索引等待），但「帧」选择器约 1 分钟后才搜得到。现在搜索最多重试 7 次（约 60 秒）再报 `picker_stale`。
    - 测试：`test_media_picker_searches_again_before_failing`。
23. **报价失败的 blocked 原因不带脚本 detail**：现在会附上，例如 `page.waitForFunction timed out after 8500ms`。
24. **`export` 来源不透明（REVIEW2 F4）**：现在逐镜打印来源，vf 或 vd；vd 会注明「approved draft clip」。没有片段或没有批准关键帧的镜头也会列出，不再静默。
    - 测试：`test_episode_workflow_chooses_fixes_quotes_and_exports`。

## 改动文件（未提交）

- `src/gflow_next/adapters/ego/scripts/common.js`
- `src/gflow_next/adapters/ego/scripts/composer.js`
- `src/gflow_next/adapters/ego/scripts/video_generate.js`
- `src/gflow_next/cli_episode.py`
- `src/gflow_next/scheduler/runner.py`
- `tests/ego/test_ego.py`
- `tests/integration/fakes.py`
- `tests/integration/test_cli_run.py`

## 遗留与建议

1. **自动批准 vf**（F4 第 2 条）仍是现行为。建议改为 final 落盘后只登记、不批准，由 `review approve --stage vf` 显式批准。这次因为逐镜自检都通过，没有造成问题。
2. **注册表估价成了硬闸**：如果 Flow 调价，所有镜头都会被 blocked，需要先更新 `model_registry.yaml`。这是有意的「宁停不付」设计。
3. **REVIEW2 F8-6 的双会话**：final 由 Ego 报价、gflow 0.116 提交，两套浏览器会话同时操作一个项目。这次 6 镜没有触发风控，但样本量小。
4. 日志在 `paoma-dub/.gflow-next/l1/final1.log` ~ `final5.log`；报价截图在 `l1/quote/q.png`（11 秒，36 点）和 `q2.png`。
