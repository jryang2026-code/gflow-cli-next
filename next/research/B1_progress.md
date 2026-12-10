# B1 交接

## 已完成

- 主入口为 `init → lint → sync → draft → review → final → status → export`。高级入口在 `x`，A2 命令组在 `x ego`，恢复走 `x resume` / `x reconcile`。README 已更新。
- 串行执行镜头，去掉多 worker、重复的规划和运行入口、计时记录、生成的 schema、未接线的接口和重复的产物总表。旧卡片布局和旧 run 状态仍可读取。src Python 行数为 10,215（HEAD）→ 9,804（完成），接手时半成品为 9,913。
- NB3 关键帧默认 2K / 高思考 / 16:9 / x2，已同步角色用 @ 引用。只有明确未提交且无风控信号才回退上游。分层保留透明 NB3、Codex 补位与合成。
- `review fix` 支持对象移除和换色，独立记录 `fix` take。Veo LP 支持首帧、首尾帧和 8 秒素材模式，预演 x2–x4。正式 Omni 720p 通过 Ego quote-only 报价，使用该金额预留并传给上游 `--max-credits`。工具类只开放报价。
- 命名 take 和侧车写入集目录，审批以 `approved.json` 保存并校验哈希。导出匹配当前关键帧的批准视频与关键帧。保留预算预留和结算、提交未知时冻结、FlowLane 单写和退避、驳回历史及 run 锁。
- 离线检查通过：217 个 pytest，Ruff、`git diff --check` 与修改的 JS 语法检查通过。fake 流水线覆盖多 take、修图、素材/尾帧、报价超限、审批和导出。用 12 张真实卡的临时副本跑 fake 同步，11 张完成绑定，地点/道具分成两组集合，第二次同步无新增写入。

## ben-s01e03 验收

真实剧本和卡片作为只读输入。临时工作区完成 init、lint 和两种 dry-run。7 镜，lint 0 错误。草稿估算 0 点；正式 Omni 720p 按 54 秒估算 162 点（sh010 为 18，其余每镜 24）。真实提交以 Ego 报价为准。

- `sh050` 的计划需要 `takes/sh050/ben-s01e03_sh050_ef_t01.png`，当前缺失。dry-run 显示依赖与估算，提交前校验文件。
- `prp-paper-pinwheel` 没有图片 refs，卡片备注要求制作透明图。同步会显示 `no_reference_media` 并继续其它卡，提示词与分层仍可使用卡片文字。
- 地点卡的 `B_SIDE_LOW`、`C_MED_CLOSE`、`D_CLOSE_SKY` 都指向 `loc-birthday-yard_plate_v01.jpg`，尚无各自机位底板。`chr-mice` 卡已用多视图设定图作主参考，备注说明 3/4 图裁掉了一部分灰棕田鼠。

全程未打开 Flow 或调用真实生成、上传。真实账号上的首帧模式、正式报价和集生成均留待上线验证。未修改真实剧本和卡片，未提交 Git。
