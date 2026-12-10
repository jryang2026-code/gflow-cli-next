# L1 ben-s01e03 草稿档实跑报告

- 时间：2026-12-10 08:42 → 10:14（draft 主跑 09:24 → 10:12，中间含修 bug）
- Flow 项目：`457a583e-5927-4387-b711-10a5829d6db5`，常驻生产项目，页面标题为 ben_birthday_ep01_keyframes
- 档位：draft，全程只做 0 积分提交。未运行 `final`，未做 Omni 或普通 Veo Lite 提交，未运行上游 gflow 视频命令，未自行 approve。
- **余额：开始 23,952 → 结束 23,952 点**，实耗 0。两次都从账户菜单读取，截图在 `paoma-dub/.gflow-next/l1/balance-start.png` 和 `balance-end.png`。
- **审片 contact sheet：`/Volumes/1TB/个人项目/paoma-dub/.gflow-next/review/ben-s01e03/all/contact_sheet.png`**
  - 包含 7 镜全部关键帧 take。
  - 每条草稿视频抽 4 帧，位置为 0/35/70/97%。
- 结果：7/7 镜都已出关键帧（sh010 用的是复用底板，见下）和 ≥2 条 Veo 3.1 Lite [Lower Priority] 草稿视频。run 状态 `done`，ledger 0/0。
- `uv run pytest`：240 passed；`ruff check src tests` 通过。

## 提交统计（≤45 的硬限）

Flow 实际收到的生成提交共 **20 次**，全部报价为 0：

| 阶段 | 次数 | 明细 |
|---|---|---|
| 补卡 | 4 | 风车透明参考 1，setup 底板 3 |
| draft 主跑 | 15 | 各镜明细见下表 |
| sh050 尾帧 | 1 | |

另有若干实体写入（角色、收藏夹、记忆），不是生成提交。`flow_lane.json` 的 `submits=29` 还把本地拒绝、未发出的尝试计算在内（例如 pending_submission、ego_action），所以比 20 多。

## 逐镜

| 镜 | 产物（`paoma-dub/episodes/ben-s01e03/takes/<镜>/`） | 实际提交 | Flow 耗时（提交→下载） | 备注 |
|---|---|---|---|---|
| sh010 | `bg_t01.jpg`（复用 setup A 宽景底板），`vd_t01/t02.mp4` | 1 | 约 1.6 分 | 关键帧由工具的 reuse-plate 逻辑自动写入 approved.json（见遗留） |
| sh020 | `kf_t01/t02.jpg`，`vd_t01/t02.mp4` | 2 | 约 4 分，另加人工对账约 5 分 | 视频误判 ambiguous_result，人工对账登记两条，见 bug 14、16 |
| sh030 | `cmp_t01.png` 合成，`ly_chr-ben_t01.png`，`ly_chr-mice_t01.png`，`vd_t01/t02.mp4` | 3 | 约 4.2 分 | 分层合成：底板 + Ben 层 + 田鼠层 + 风车库内透明参考（不再生成）；`layouts/sh030.json` |
| sh040 | `kf_t01/t02.jpg`，`vd_t01/t02.mp4` | 2 | 约 3.6 分 | |
| sh050 | `kf_t01/t02.jpg`，`ef_t01.png` 尾帧，`vd_t01/t02.mp4` | 2 + 尾帧 1 | 约 4 分 + 尾帧 2.8 分 | 尾帧用 NB3 2K i2i，以 kf_t01 为图 1 |
| sh060 | `kf_t01/t02.jpg`，`vd_t01/t02.mp4` | 3 | 约 3.6 分，另加冷却 5 分 | 第一次关键帧提交触发「异常活动」 |
| sh070 | `kf_t01/t02.jpg`，`vd_t01/t02.mp4` | 2 | 约 3.1 分 | 第一次视频尝试本地 ego_action，未发出；第二次成功 |

每条视频回执都是 credits 0，模型 `Veo 3.1 - Lite [Lower Priority]`，8 秒，x2，720p 原始下载。回执在 `paoma-dub/.gflow-next/runs/ben-s01e03-draft/shots/<镜>/<step>/*.flow.json`。

## 风控事件

- **共 1 次「异常活动」**，在 09:52:09，sh060 关键帧 a2 提交后约 1 秒出现。
  - Flow 页面在两个失败 tile 上显示：「我们发现了一些异常活动……本次生成不计费」。截图 `paoma-dub/.gflow-next/l1/sh060-abnormal.png`。
  - 处理：
    - 只读核实之后，用 `x reconcile … --not-sent` 结案。
    - 冷却 5 分钟后才恢复提交，下一次提交在 09:57 之后。
    - 失败 tile 留在 Flow 上，没有删除。
- 累计 1 次，未达到 3 次的上限。lane 没有暂停。

## 修掉的 bug（都有回归测试，测试先失败后通过）

前段（补卡、sync、首镜阶段）：

1. **搜索结算**：大项目搜不到时显示「相关结果」而不是无结果提示，`searchMedia` 因此超时。现在把「相关结果」也当作已结算（common.js `SEARCH_SETTLED`）。
2. **刚上传的图在资源选择器里查不到**：只对本次新上传的参考执行 `awaitPickerIndex`，每 10 秒刷新一次，最长等 120 秒。
3. **提示词回读失败**：文件末尾的换行导致 `prompt_mismatch`。现在粘贴前先 trim，回读时归一化段落空行。
4. **草稿视频必须先 approve**：新增 `draft --preview-unapproved`，可以直接用未批的 take 出预览视频，不写入 approved.json。
5. **contact sheet 只给视频取单帧**：视频改为 2×2 四帧缩略图，并新增 `--stage all`。
6. **sync 范围太大**：sync 只同步本集涉及的卡片（`episode_cards`）。
7. **合成画面里出现第二只红桶**：底板已含的固定道具不再生成图层；道具卡上已批的透明 PNG 直接复用。
8. **REVIEW2 F1**（总调度插入项，修在实跑镜头之前）：
   - Ego 返回 `quote_nonzero`、`quote_unknown`、`model_not_allowed`、`credit_cap_exceeded` 时，该镜直接 blocked，不回退上游 `gflow image`，也不回退 gpt-image。
   - draft 档所有上游调用强制带 `--max-credits 0`；命令不支持该参数时本地拒绝（`credit_cap_unenforceable`），不启动进程。因此 draft 关键帧实际上不再回退到上游。
   - 原 fake 把 `not_sent` 模拟成 `quote_nonzero`，等于把 F1 当成预期行为，已改为 `ego_action`。
   - 测试：`test_F1_*` × 4，`test_F1_required_cap_refuses_image_and_caps_video_at_zero`。
9. **sync 快照超时**：快照会逐个打开根目录图片，360 秒超时。sync 改用 `include_images=False`。
10. **上传 tile 等待太短**：2K 上传要 35 秒以上，等待时间改为 150 秒。
11. **收藏夹拖放假成功**：6 张只真正归档了 2 张。现在每次拖放都在收藏夹里确认，失败重试；用 `filedSoon` 避免延迟显示被误判为失败。
12. **空记忆列表解析错误**：空列表 `[[null,null,null,null,1]]` 被误判。
13. **道具与地点底板同一张图时被重复归档**：此类道具不再单独归档。

本段（主跑阶段）：

14. **视频结果误判 ambiguous_result**（sh020）：x2 视频统计到 3 个「新媒体」。
    - 当时网格里实际只多了 2 条新视频。我核实过缩略图 URL 不会轮换，所以多出来的是虚拟网格窗口里滚进来的旧 tile。
    - 修法：新结果只取网格顶部连续出现的、提交前未见过的 tile（composer.js `newResults`）。
    - 测试：`test_only_the_leading_unseen_tiles_count_as_new_results`。
15. **透明层误回退到 Codex gpt-image**（sh030）：上一提交未对账时，NB3 返回 `pending_submission`，透明层却回退到 Codex gpt-image（本机没有 codex，于是报错）。这是一道闸，不是「NB3 画不了」，现在改为直接 blocked。
    - 测试：`test_unreconciled_flow_submit_blocks_a_layer_instead_of_gptimage`。
16. **`x reconcile --artifact` 只能登记一个文件**：x2 提交需要登记两条，现在可以重复传 `--artifact`。
    - 测试：`test_manual_reconcile_registers_every_take_of_an_x2_submit`。
17. **未发出的尝试清零了异常计数**：sh060 异常之后，sh070 被本地闸拒绝、根本没发出，却调用了 `lane.report(False)`，把异常连续计数清零。现在只有 Flow 实际收到的提交才能清零。
    - 测试：`test_a_gate_refusal_does_not_reset_the_abnormal_streak`。
    - 本次 lane 文件里的 streak 已人工改回 1。
18. **异常冷却不可配置**：原先写死 120 秒。新增 `RunConfig.abnormal_cooldown_s` 和 `gflow-next.toml` 的 `abnormal_cooldown`，paoma-dub 设为 300。
    - 测试：`test_abnormal_cooldown_is_configurable`。
19. **Ego 失败回执丢了原因**：回执丢掉了脚本的 `detail`，sh070 的 ego_action 因此看不出具体原因。现在 `detail` 会进入 error.message、details 和 raw。
    - 测试：`test_ego_failure_detail_survives_into_the_receipt`。

## 卡片与本集改动（paoma-dub）

- **新增 `gflow-next.toml`**：`project = 457a583e…`，`interval = 60`，`abnormal_cooldown = 300`。
- **`library/ben/prp/prp-paper-pinwheel/card.json`**：
  - 改到 rev 2。
  - 新增 ref `refs/prp-paper-pinwheel_alpha_v01.png`，approved，sha `e7da9dbe…`。来源是 NB3 透明图，Flow media `4b21ff1a…`。
  - note 改为记录 L1 来源。
  - sync 写入 flow_binding，绑定收藏夹「ben · 道具」。
- **`library/ben/loc/loc-birthday-yard/card.json`**（备份 `.gflow-next/l1/loc-card.before-L1.json`）：
  - 改到 rev 2。
  - 新增三张 setup 底板，均为 approved：
    - `refs/loc-birthday-yard_plate-b-side-low_v01.jpg`
    - `refs/loc-birthday-yard_plate-c-med-close_v01.jpg`
    - `refs/loc-birthday-yard_plate-d-close-sky_v01.jpg`
  - note 改为记录 L1 来源。
  - sync 写入 flow_binding，绑定收藏夹「ben · 地点」。
- **`library/ben/chr/chr-ben`、`chr-mice` 的 card.json**：sync 写入 flow_binding。这是新建的角色「本 Ben」（145f4bad…）和「两只田鼠 Mice」（688a1fa3…）。没有动 ep01 的任何东西。
- **`episodes/ben-s01e03/production.json`**（备份 `.gflow-next/l1/production.before-L1.json`）：
  - 改了 sh070 的 composition：原为「Pail far left, Ben centre-left, mice in scoop.」，改为「Ben centre-left; mice in his scoop.」。
  - background_elements 从 5 项减为 `["bunting"]`。
  - 原因：加了风车参考后，提示词超过 L01 的 1400 字上限。
- **新增 `library/ben/episodes/ben-s01e03/layouts/sh030.json`**：sh030 合成的站位。
- **sync 基线 `library/ben/.gflow-next/sync/457a583e….json`**：清过一次陈旧的 style pending（备份 `l1/sync-baseline.before-clear.json`）。之后重试失败，它又回到了 pending，见遗留第 1 条。
- **新增 `episodes/ben-s01e03/takes/sh050/ben-s01e03_sh050_ef_t01.png`** 和 meta：尾帧，未批。

## 质量初判（总调度审片时参考，我没有 approve 任何东西）

| 镜 | 红桶恰一个？ | 角色漂移 | 2D 彩铅风格 |
|---|---|---|---|
| sh010 | ✅ 1 个（底板） | 无角色 | ✅；视频只有落叶飘动，画面稳定 |
| sh020 | ✅ 0 个（侧低机位，按 setup 不入画） | Ben 两条 take 一致，单臂四轮安全帽 ✅ | ✅ |
| sh030 | ✅ 1 个（底板） | 合成图 ✅，但 Ben 和田鼠略有贴图感。**vd_t02 结尾 Ben 变成带「Ben」字样的履带推土机，挖斗臂也没了：严重漂移，建议弃用**。vd_t01 可用 | ✅ |
| sh040 | ✅ 0 个 | ✅；田鼠两只，风车一支 | ✅ |
| sh050 | ✅ 0 个 | 关键帧 ✅。尾帧机位稍推近，Ben 变大约 10%。**vd_t01 中段有重影和风痕伪影，风车也重影**。vd_t02 较干净 | ✅ |
| sh060 | ✅ 0 个 | 田鼠近景一致，风车一支（视频里转动模糊，正常） | ✅ |
| sh070 | ✅ 1 个（底板） | ✅；田鼠在挖斗里，风车可见 | ✅ |

整体：7 镜风格统一，都是彩铅加水彩、奶油纸纹、棕色描边。没有出现两个红桶，没有双挖斗臂，也没有人手。主要问题只有上表加粗的两处：sh030 vd_t02 漂移，sh050 vd_t01 有伪影。

## 遗留问题

1. **style 记忆同步失败**：记忆卡 UI 找不到 `input.card-title`（匹配 0 个元素）。Flow 上留下一张空白记忆卡 `3dbf855d-1af1-4127-95ec-f9de34625713`，没有删除；sync 基线里 style 仍是 pending。只影响 agent 模式，本次 agent 模式关闭，没有影响。
2. **sh010 关键帧被工具自动批准**：「复用底板」逻辑在 `_step_qa` 里自动写入了 approved.json，不是我批的。请总调度决定这个设计是否保留。
3. **draft 关键帧没有可用的上游回退**：F1 修复之后，`gflow image` 不支持 `--max-credits`，所以 Ego 失败时会直接 blocked。这是有意为之，但意味着 Ego 一出故障就没有备用通道。
4. **L01 1400 字上限与多参考冲突**：这次靠缩短卡片文字和 sh070 的构图来压长度。参考图更多时还会再碰上限。
5. **plate C（中近景）没有浅景深**，而且背景里有空白牌和吊车，略显杂乱。
6. **`flow_lane.json` 的 submits 计数口径**：把本地拒绝的尝试也算了进去，可能需要拆成「Flow 实收」和「尝试」两个计数。
7. **sh070 视频第一次 ego_action 的具体原因没拿到**：当时 detail 被丢掉，bug 19 是之后才修的。第二次重试成功，推测是 UI 瞬时状态问题。
8. **`x ego` 单次命令与 run 的提交日志分开记**：sh050 尾帧不在 run ledger 里，只记在 `paoma-dub/.gflow-next/l1/ef/` 的回执中。

## 日志与回执

`paoma-dub/.gflow-next/l1/`：
- `draft1.log` ~ `draft4.log`
- `sync*.log`
- `plates/`、`pinwheel/`、`ef/`
- `sh020-reconcile/`（人工下载的两条视频）
- `sh060-abnormal.png`
- 余额截图

run 状态：`paoma-dub/.gflow-next/runs/ben-s01e03-draft/`
