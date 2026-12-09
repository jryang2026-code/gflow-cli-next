# Phase 1 综合结论（总调度，2026-12-10）

以 R2 在线实测为准，覆盖 R3 中与之冲突的说法。

## 模型事实（R2 实测，本账户 Ultra）
- 视频菜单仅 3 项：Omni 1.2 Flash（3–15s，360p/720p；720p 3–10s 3 点/秒、11–15s 每秒 +6；360p 1 点/秒、10s 后每秒 +2）、Veo 3.1 Lite（4/6/8s，720p，5 点/条）、**Veo 3.1 Lite [Lower Priority]（4/6/8s，720p，0 点）**。
- 图像：Nano Banana 3（1K/2K，思考低/中/高，0 点）、Nano Banana 2.1（0 点）、Nano Banana 2 Lite（0 点）、Nano Banana Pro（0 点，**12-22 停用**）。Imagen 不在菜单。14 种宽高比。
- **NB3 在 Flow 内可直接出真透明 RGBA PNG，0 点**（R3 称“Flow 未开放、需走 API”不成立 → 透明素材不花 API 赠金）。
- Flow Tools 有 Image Extract（自动分层、单层导出透明 PNG，费用未测）、SVG Editor、Sticker Maker、Image Brush、Shot Explorer 等。原生编辑器支持对象点选后编辑/提取/换色/移除。
- 提交时出现过“异常活动 / 本次生成不计费”提示，随后结果仍出现 → 风控信号，需节流。

## 实体映射（“固化角色/场景”）
| 我们的卡片 | Flow 侧载体 |
|---|---|
| 角色卡 | Flow 角色：人像(≥1)+全身像、名称、性格、预设音色；视频/图片中用 `@角色` 挂载（RPC C4BZMd 建、rzMKMb 改字段） |
| 场景/地点卡 | **Flow 的“场景”是剪辑时间线，不是地点资产**。地点用 图片素材 + 库“集合” 固化，并作为参考图挂载 |
| 风格圣经 | Flow 智能体“记忆”卡（Kcr7Ub，可带参考图、可启停） |
| 道具卡 | 透明 PNG 素材（NB3 0 点，或 gpt-image 补位）+ 集合 |

## 路由修正
- 草稿/动作预演：**Veo 3.1 Lite LP（0 点）** 优先于 Omni 360p。
- 正式镜头：Omni 1.2 Flash 720p ≤10s（超过 10s 单价翻倍，拆镜头更省）；≤8s 静态/空镜可试 Veo Lite。
- 透明角色/道具/空景：NB3 in Flow（0 点）→ gpt-image（Codex 会员额度）补位，需加风格参考与“画面中不得出现任何道具”约束；合成后需补接地阴影。
- 上游 gflow 选择器假设 Slate，实测提示框为 ProseMirror。
