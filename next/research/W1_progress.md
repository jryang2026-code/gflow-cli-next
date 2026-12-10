# W1 · Ego 质量档迁移

2026-12-10 · 实施中。在线侦察项目为 `65e4c83f-d4ab-432c-b2c5-c53ea5408199`，使用 Ego 空间 15。起始余额 **23,592**，上限 **300**。选 ben-s01e03 sh020，测试文件写入独立 run `ben-s01e03-w1-recon`，制作目录的批准记录与产物仅作输入。

- NB3 已完成，两张均 2720×1530，报价 0。回执 `nb3-receipt.json`，参数面板回读「2K、高、x2」。
- 首次 Omni 720p 8 秒 x2：面板回读设置、报价 48 与估价一致。点击后约 4 秒报「异常活动」，暂记未知，禁止直接重试；待余额和项目回读确认，累计异常 1 次。
- 首次 Omni 请求对账：余额 23,592，刷新未见该请求结果。等待冷却后清理其待对账标记，保留原回执。
- Omni 同空间重试完成：8 秒、720p、x2，报价 48，原片 ID `adc0954c-acdc-4878-b2a6-6580dcc3a5d3`、`1a36426e-4901-4c8c-91ed-b141fbb0e7c0`，两条均 1280×720。第一条 1080p 超分成功，1920×1080，报价 0。Extend 首次选项读取失败，没有点击；修正滑块判定后读到 +10 秒 30 点，尝试点击时出现本轮第 2 次异常，待对账。
- Extend 对账与重试收尾：首次异常未扣费、无新增历史版本，已释放 `ledger.json` 中 `extend` 占位并清理 `submissions.json` 待对账标记（保留 `reconcile/omni.json`、`reconcile/extend.json` 与原回执作审计记录）。冷却后重试成功（`extend-retry-receipt.json`），成片 `86ad8205-bc8b-42b0-bd05-73d5f95cfb6e`（1280×720、18.0 秒，扣 30 点）；在线回读 `/edit/adc0954c-acdc-4878-b2a6-6580dcc3a5d3` 确认历史仅 2 条（8 秒原片 + 18 秒续拍）。
- 余额总对账：在线读取账号面板余额 **23,514**（起始 23,592，总实耗 **78** = Omni 48 + Extend 30，NB3 与 1080p 超分均 0 点；本轮收尾 0 新增付费），与 `ledger.json`（`confirmed=78, reserved=0, unknown=0`）完全一致。
- 项目记忆卡 `style_memory_upsert` 在线验证：修复 `style_memory_upsert.js` 回读前未清空残留 `Kcr7Ub` RPC 缓存导致的更新回读误报；实测更新 `W1 sh020 pencil QA`（`c6efb2ca-c57a-4a0e-acf6-cec58da1d88e`）保存、重进设置回读均通过，`aria-checked="false"` 默认停用（`style-memory-receipt.json`）。
- 代码与测试收尾：修复 `flow.py:video_transform` 缺失 `history_parent`/`history_key` 参数（解决 ruff F821 与运行时 NameError）；`runner.py:_backends` 增加 `episode_workflow` 下 `upstream_fallback` 硬守卫；按 W1 新契约更新 5 处过时单测/Fake（Omni 付费上限与报价闸门、默认 x2 估算与 Ego 正式档流程、R6 `first_last_max_sec=15`）并补充 `qa-pack`/`apply-qa` 集成测试。`uv run pytest`（245 passed）与 `uvx ruff check src tests` 全通过。
- W1 结论：**已完成**。原任务清单全部落位（正式档全走 Ego + 报价闸门 + run 级上限、Omni 3–15s、默认 x2、上游 `gflow` 回退默认关闭、`review qa-pack`/`apply-qa`、`model_registry.yaml` 按 R6 更新）。
