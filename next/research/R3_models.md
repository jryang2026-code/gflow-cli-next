# R3 模型能力与选型研究报告（gflow-cli-next）

> 研究日期：2026-12-10｜角色：模型研究员｜数据基线：2026-09 ~ 2026-12（优先近 3 个月）
> 配套代码注册表：[R3_model_registry.yaml](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R3_model_registry.yaml)
> 可信度标注：`[官方确认]` 官方公告/帮助中心/模型卡/Flow 更新日志 ｜ `[项目实测]` 本项目 `ben_birthday_ep01` 审计或 `gflow-cli` 抓包验证 ｜ `[社区实测]` 第三方评测与开发者实测 ｜ `[推测]` 未直接实测的推断

---

## 0. 执行摘要与核心决策

针对《小挖掘机本》（16:9，1080p，每集约 28 镜头，关键帧出图 + 图生视频；注：`ben_birthday_ep01` 实拍采用 2D 彩铅水彩绘本风，未来或扩展至 3D 卡通动画，下文路由同时适配 3D 与 2D 儿童动画），结合用户持有的 **Google AI Ultra（月配 10,000–25,000 积分）+ Gemini API 赠金 + OpenAI Codex/ChatGPT 会员**，结论如下：

1. **Flow 视频阵容已于 2026-12-05 ~ 12-07 精简为双轨** `[官方确认][项目实测]`：Omni 1.1 Flash、Veo 3.1 Fast、Veo 3.1 Quality 已下线；当前仅剩 **Omni 1.2 Flash**（旗舰全能，3–15s，720p 3 积分/秒，360p 1 积分/秒）与 **Veo 3.1 Lite**（低价基础，4/6/8s，Ultra 仅 5 积分/条，另有 Ultra 20x 专属 0 积分低优先级档 `veo-lite-lp`）。目前**不存在**公开可用的 "Veo 4"、"Veo 3.2" 或 "Omni 1.2 Pro/Quality" `[官方确认]`。
2. **每集视频最优组合**：主镜头继续用 **Omni 1.2 Flash 720p i2v**（含全片免费 `1080p` 超分），空镜/静景/纯过渡短镜头可分流至 **Veo 3.1 Lite（Ultra 5 积分/条，比 Omni 1.2 8s 省 79%）**；草稿测试先跑 **Omni 1.2 Flash 360p（1 积分/秒）**。按 28 镜测算，混合路由可将单集积分从 ~950 降至 **~600–750 积分** `[项目实测][推测]`。
3. **图像核心跃迁——Nano Banana 3（2026-12-08 正式发布）** `[官方确认]`：支持 **14 张参考图**、**原生 RGBA 透明背景**、**3–6 层自动图层分解（含隐藏背景补全）**、**可编辑文字分层 SVG**、HEX 精准配色、`thinking_level` 推理分级（`minimal`/`medium`/`high`）及最高 8K 输出。**关键落差**：在 Flow 内跑 `nano3` 虽免费（0 积分，走每日图像配额）且默认出 2K（2720×1530），但 `gflow` 0.116.0 暂未开放透明通道/分层导出，且 16:9+refs 必走有头 Chrome（90–400s）；**若要跑「角色/背景/道具分层合成」流水线，应直接用 Gemini API 赠金调用 `gemini-nano-banana-3`**（1K `$0.0336`、2K `$0.0504`，Batch 半价）`[官方确认][项目实测]`。
4. **外部补位——OpenAI GPT Image 2.6（2026-11-04 发布）** `[官方确认]`：分 `flare`（极速 ~6s）与 `sunburst`（高精），同样支持无附加费透明背景、16 张参考图、标注式局部修改（圈选涂鸦）与原生动态 GIF。在 **中文/英文标题卡排版、商业感/氛围概念图、循环动效小贴纸 GIF、以及 Google 误触发儿童安全过滤时的兜底补位** 上价值最高 `[社区实测]`。

---

## 1. Google Flow 视频模型全景对比与儿童动画路由

### 1.1 模型阵容现状与下线时间线（截至 2026-12-10）

根据 Flow 官方更新日志（2026-11-05《Introducing Omni 1.2!》）、Google Support 帮助中心及 `gflow-cli` 的 `HTrJv` 目录抓包 `[官方确认][项目实测]`：

- **2026-11-05**：发布 **Gemini Omni 1.2 Flash**（内部 family key `macaron_cookie`），同步宣布下线旧版 Veo Extend，并宣告视频阵容精简为 **Omni 1.2（旗舰）+ Veo 3.1 Lite（低价日常）** 双轨 `[官方确认]`。
- **2026-12-05 ~ 2026-12-07**：**Omni 1.1 Flash**（`abra`）、**Veo 3.1 Fast**（`veo_3_1_fast`）、**Veo 3.1 Quality**（`veo_3_1_quality`）正式到期下线（帮助中心标注 12/5，Flow 实时目录 `HTrJv` 于 12/4 延期至 12/7）`[官方确认][项目实测]`。`gflow-cli` 0.116.0 已将短别名 `omni` / `flash` 重定向至 `omni_1_2_flash`。
- **关于传闻模型**：社区流传的 "Veo 4"、"Veo 3.2"、"Omni 1.2 Pro/Quality" 均**未获 Google 官方发布**，截至 2026-12-10 Flow 仅提供以下活跃模型 `[官方确认]`。

### 1.2 Flow 全部视频模型能力对比表

| 维度 | Omni 1.2 Flash（主力） | Veo 3.1 Lite（活跃） | Veo 3.1 Lite LP（Ultra 专属） | Omni 1.1 Flash（已下线） | Veo 3.1 Fast（已下线） | Veo 3.1 Quality（已下线） |
|---|---|---|---|---|---|---|
| **状态（2026-12-10）** | **在役・旗舰** `[官方确认]` | **在役・低价** `[官方确认]` | **在役・低优先级队列** `[官方确认]` | 2026-12-07 下线 `[项目实测]` | 2026-12-07 下线 `[项目实测]` | 2026-12-07 下线 `[项目实测]` |
| **gflow 别名 / wire key** | `omni-1.2-flash`, `omni-1.2`, `omni` (`macaron_cookie`) | `veo-lite`, `lite` (`veo_3_1_lite`) | `veo-lite-lp` (`veo_3_1_lite_low_priority`) | `omni-flash` (`abra`) | `veo-fast` (`veo_3_1_fast`) | `veo-quality` (`veo_3_1_quality`) |
| **输入模态** | t2v / i2v / 首尾帧(fl) / r2v / extend / **v2v edit** `[官方确认][项目实测]` | t2v / i2v / 首尾帧(fl) / r2v（无 extend、无 edit）`[官方确认][项目实测]` | 同 Veo 3.1 Lite `[项目实测]` | t2v / i2v / fl / r2v / edit | t2v / i2v / fl / r2v | t2v / i2v / fl（无 r2v） |
| **参考上限（r2v / edit）** | gflow r2v **7 图** + `@Character`（官方称支持图/角色/声音参考，部分评测提 10 图+3 视频）；edit 截断 **5 图** `[官方确认][项目实测]` | **3 张参考图** `[官方确认][项目实测]` | **3 张参考图** `[项目实测]` | 7 图 | 3 图 | 0 图（不支持） |
| **时长选项** | **3–15s 逐秒可调**（免费档 ≤10s；付费档 11–15s；首尾帧 ≤10s；extend 每次 3–10s）`[官方确认][项目实测]` | **4 / 6 / 8s**（部分账号默认 8s）`[官方确认][项目实测]` | **4 / 6 / 8s** `[项目实测]` | 4 / 6 / 8 / 10s | 4 / 6 / 8s | 4 / 6 / 8s |
| **原生分辨率与超分** | 原生 **360p / 720p**；1080p 超分 **0 积分**（实测 H.264 24fps）；4K 超分仅 Ultra（实测约 **50 积分/镜**）`[官方确认][项目实测]` | 原生 **720p**；1080p 超分 **0 积分**；4K 仅 Ultra `[官方确认][项目实测]` | 同 Veo 3.1 Lite | 360p / 720p | 720p | 720p / 1080p |
| **积分价格（Flow）** | **按秒计费**：360p = **1 积分/秒**；720p = **3 积分/秒**（9s=27，10s=30，15s=45）；edit 与生成同价 `[官方确认][项目实测]` | **按条一口价**：标准/Pro **10 积分/条**；**Ultra 5 积分/条** `[官方确认][项目实测]` | **0 积分/条**（仅 Ultra 20x $199.99 档及家庭组管理员可用，排队较慢）`[官方确认][社区实测]` | 720p 4–10s: 7–15 积分 | 20 积分/条（Ultra 曾限时 0 积分） | 100 积分/条 |
| **原生音频与口型** | **强**：原生同步对白、音效、拟音、多语言口型；支持语音参考（Voice Ingredients，gflow 暂未接入）与动态说话动作 `[官方确认][社区实测]` | **中上**：原生同步对白与音效；8s 内静态/近景对口型稳定，但不能局部改错，错即整条重抽 `[社区实测]` | 同 Veo 3.1 Lite | 中（较 1.2 弱） | 中上 | 强 |
| **角色一致性** | **高**：多参考遵循度显著优于 1.1；i2v 锁构图、r2v 锁角色细节（`ben_ep01` s09 实测无轮子变履带）`[项目实测][官方确认]` | **中**：仅 3 图上限；单角色短镜 i2v 较稳，复杂多角色/跨镜易漂移 `[社区实测]` | 同 Veo 3.1 Lite | 中 | 中 | 高（但无 r2v） |
| **运动质量与物理** | **高**：基于深层世界知识，重力/惯性/车辆行驶与机械臂液压感自然；但高速多体碰撞或剧烈大运动仍有偶发微畸变 `[社区实测]` | **中**：偏传统平滑镜头运动，小幅度/慢速动作自然；大运动或复杂交互易僵硬或变形 `[社区实测]` | 同 Veo 3.1 Lite | 中 | 中上 | 高（影院质感最佳） |
| **镜头语言遵循** | **高**：推/拉/摇/移/跟拍/仰拍响应好，明确减少 1.1 的意外跳切（jump cut）`[官方确认][社区实测]` | **中**：简单推镜/横移稳定；复杂复合运镜（如仰拍接下摇跟吊钩）不如 Omni 1.2 `[社区实测]` | 同 Veo 3.1 Lite | 中（偶发跳切） | 中上 | 高 |
| **视频内文字渲染** | **中上**：静态/缓动招牌、Logo 较稳；动态移动或密集文本仍易变形乱码 `[社区实测]` | **弱-中**：短词偶可，易闪烁/乱码 `[社区实测]` | 同 Veo 3.1 Lite | 弱 | 弱-中 | 中 |
| **可维护性（修错成本）** | **高**：支持 `video edit` 原地对话改错（最多 5 参考图），不必整条重拍 `[官方确认][项目实测]` | **低**：无 edit、无 extend，错则整条作废 `[官方确认]` | 低 + 排队耗时不确定 | 支持 edit | 无 | 无 |

> **计费核实注记**：`gflow-cli` `tests/fixtures/flow_credit_quotes.json`（2026-12-04 实测两账号）完全验证了 Omni 1.2 Flash 360p 精确为 **1 积分/秒**（3s=3, 4s=4, 6s=6, 8s=8, 10s=10），720p 精确为 **3 积分/秒**（3s=9, 4s=12, 6s=18, 8s=24, 10s=30）；`ben_birthday_ep01` 在 Ultra 账号上实测 9s=27、10s=30，说明 **Omni 1.2 在 Pro 与 Ultra 间无折扣差价**，而 **Veo 3.1 Lite 在 Ultra 上享半价（5 积分 vs 10 积分）**，且 Ultra 20x 档位可用 0 积分的 `veo-lite-lp` `[项目实测][官方确认]`。

### 1.3 儿童 3D / 2D 动画分镜路由建议（什么镜头用什么模型）

针对《小挖掘机本》这类**固定角色群（工程车+小动物）+ 后期配音（Gemini TTS / 独立配音，而非完全依赖视频原生中文口型）+ 16:9 1080p 交付**的儿童动画，建议采用以下路由矩阵：

| 镜头类型 | 示例（对照《小挖掘机本》） | 推荐模型 & 模态 | 分辨率 & 时长 | 路由理由与实操注意 |
|---|---|---|---|---|
| **1. 静态氛围空镜 / 转场建立镜头** | s01 晨景幼儿园推近、s25 夜幕亮灯、s28 仰望月亮 | **Veo 3.1 Lite (`veo-lite`) i2v**（Ultra 20x 可用 `veo-lite-lp` 0 积分）；若需 >8s 则切 **Omni 1.2 Flash i2v** | 720p → 免费 1080p 超分；6–8s（Ultra 仅 **5 积分**！） | 空镜无复杂角色结构，Veo Lite 运动克制平滑、不易凭空刷出路人车辆；比 Omni 1.2 8s（24 积分）省 79% 积分 `[项目实测][推测]`。注意：超过 8s 的慢镜头仍需 Omni 1.2（如 10–12s）。 |
| **2. 对白特写 / 表情反应镜** | s04 失落特写、s20 惊喜感动、s23 许愿吹蜡烛；或 3D 角色说话特写 | **A. 后期配音管线（如 ep01）**：**Omni 1.2 Flash i2v**（微表情+动作精准）或 **Veo 3.1 Lite i2v**（≤8s 纯静态说话/微动）<br>**B. 原生口型管线**：**Omni 1.2 Flash i2v/r2v**（>8s 或带肢体动作）；≤8s 静态头像特写可用 **Veo 3.1 Lite** | 720p → 免费 1080p；按台词时长 `ceil(duration)` | 若用外部 TTS 配音（如 `production.json` 用 Gemini TTS），prompt 中应显式抑制乱张嘴（"gentle smiling expression, subtle eye blinks, no speaking mouth movement"）；若要原生口型，Omni 1.2 支持 `video edit` 局部修口型，容错率远高于 Veo Lite `[社区实测]`。 |
| **3. 大运动 / 追逐 / 机械交互动作** | s02 驶入伸懒腰、s09 塔吊下放布包、s11 压路机压平泥土、s13 翻斗车倒树叶、3D 角色跑跳追逐 | **Omni 1.2 Flash (`omni-1.2-flash`) i2v**（必选） | 先 360p 试动作（1 积分/s），通过后 720p 正式拍（3 积分/s）→ 免费 1080p | Omni 1.2 物理重量感、机械运动逻辑与复杂运镜遵循明显强于 Veo Lite；先用 360p 草稿验动作/防畸变可省 67% 试错积分 `[官方确认][项目实测]`。 |
| **4. 多角色同框 / 强角色一致性镜头** | s06 田鼠与本展开藏宝图、s19/s22 六车+两鼠全员庆生 | **首选：Nano Banana 3 多参考合成关键帧 + Omni 1.2 Flash i2v**<br>**备选（无理想关键帧或跨镜换角度）：Omni 1.2 Flash r2v**（最多 7 图 + `@Character`） | 720p，9–15s → 免费 1080p | `ben_ep01` s09 实测证实：**i2v 严锁分镜构图**，而 **r2v 不保证以关键帧为首帧**且更慢（197s vs 108s），但 r2v 能直接吃角色三视图锁死结构（避免轮子变履带）`[项目实测]`。因此「构图优先用 i2v，跨视角动态锁人用 r2v」。 |
| **5. 精确首尾帧衔接镜头** | A 构图平滑变形/过渡到 B 构图、道具状态明确变化（如红桶盖住→吊起露出蛋糕 s21） | **Omni 1.2 Flash i2v（`--initial-frame` + `--end-frame`）**（≤10s）；短平滑过渡（≤8s）也可用 **Veo 3.1 Lite 首尾帧** | 720p，4–10s → 免费 1080p | 两个在役模型均支持首尾帧（`i2v_fl`），Omni 1.2 上限 10s 且物理过渡更连贯；注意在 `gflow` 中带 `--end-frame` 目前必须走**有头 Chrome**（无头曾被拒）`[项目实测]`。 |
| **6. 长镜头续拍（>15s）或局部返工** | 连续歌舞/长独白、已拍好但背景多出一个道具的废片挽救 | **Omni 1.2 Flash `video extend`**（每次 3–10s，可带 3 图 ref）或 **`video edit`**（最多 5 图 ref） | 720p，按秒计费（3 积分/s） | Veo 3.1 Lite 已不支持 Extend 且无 Edit；当一镜 90% 画面完美仅局部有穿帮时，用 Omni 1.2 `video edit` 原地修补比盲目重抽更可控 `[官方确认][社区实测]`。 |

---

## 2. 图像模型对比与 Nano Banana 3 分层合成流水线

### 2.1 Google 图像模型家族全面对比（截至 2026-12-10）

2026 年 12 月 8 日 Google 正式发布 **Nano Banana 3**（官方博客：`https://blog.google/innovation-and-ai/models-and-research/gemini-models/nano-banana-3/`，基于 Gemini 3.6 Flash 架构并融合前沿视觉推理能力），至此 Google 图像模型格局彻底转向「可控编辑 + 图层化生产」`[官方确认]`：

| 维度 | Nano Banana 3（最新主力） | Nano Banana 2.1（Flow 默认） | Nano Banana Pro（旧旗舰） | Nano Banana 2 Lite（极速） | Imagen 4（已淘汰） |
|---|---|---|---|---|---|
| **发布 / 状态** | **2026-12-08 发布**，在役主力 `[官方确认]` | 2026 秋季升级替换 NB2，Flow 默认 `[官方确认][项目实测]` | 2025-11 发布，在役但性价比已落后 `[官方确认][项目实测]` | 2026-06-30 发布，轻量极速 `[官方确认]` | **已从 Gemini API 退市、2026-08-26 移出 Flow 菜单** `[官方确认][项目实测]` |
| **gflow 别名 / Flow wire key** | `nano3`, `nano-3` (`paper_volcano` / `BELUGA_THINKING_MED`) | `nano2`, `nano2.1` (`beluga_display` / `BELUGA`) | `nano-pro` (`nano_banana_pro` / `GEM_PIX_2`) | `nano2-lite` (`harbor_seal` / `HARBOR_SEAL`) | `imagen4` (`IMAGEN_3_5`，flow.google.com 报错 exit 36) |
| **Gemini API Model ID** | `gemini-nano-banana-3` `[官方确认]` | `gemini-nano-banana-2.1` `[社区实测]` | `gemini-3-pro-image` `[社区实测]` | `gemini-3.1-flash-lite-image` `[官方确认]` | 已下线 `[官方确认]` |
| **多参考图上限** | **14 张**（最多 10 物体 + 4 角色；`ben_ep01` 实测 8 张全员一次出对）`[官方确认][项目实测]` | Flow/gflow **10 张**（API 端支持至 14 张）`[项目实测][官方确认]` | Flow/gflow **10 张**（API 曾支持至 14 张）`[项目实测][社区实测]` | **3 张** `[项目实测]` | 仅 t2i（无真多图编辑） |
| **原生输出分辨率** | Flow 默认 **2K（2720×1530）**；API 支持 **1K / 2K / 4K / 8K** `[官方确认][项目实测]` | Flow 默认 **1376×768（~1K）**；可免费升 2K、Ultra 升 4K；API 1K–4K `[项目实测][官方确认]` | Flow 默认 **1376×768**；API 原生最高 4K `[项目实测][社区实测]` | 仅 **1K** 优化 `[官方确认]` | 最高 2K |
| **透明背景（RGBA）** | **原生支持**（独立主体抠图/生成无杂边）`[官方确认]` | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 |
| **图层分解（3–6 层）** | **原生支持**（背景+隐藏补全 + 多个像素对齐透明前景/文字层）`[官方确认]` | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 |
| **矢量 / SVG 分层输出** | **原生支持**（带可编辑实时文本 + 场景感知阴影/倒影）`[官方确认]` | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 | ❌ 不支持 |
| **Thinking Level 推理** | 支持 `minimal` / `medium`(默认) / `high`（传 `low` API 会报 400）`[官方确认][社区实测]` | 支持 `minimal` / `medium` / `high` `[官方确认]` | 固定高推理开销 | 极简/关闭推理 | 无 |
| **文字渲染 & 精确控制** | **顶级**：支持精确 HEX 色值、指定字体名、实时可编辑 SVG 文本 `[官方确认]` | 强 | 强（多语种海报强，但构图服从度在 `ben_ep01` 劣于 nano3）`[项目实测]` | 中等 | 弱 |
| **局部编辑能力** | **极强**：点选/涂鸦分割、硬二值 Mask、不破坏周围像素 `[官方确认]` | 强（支持 Mask 编辑）`[官方确认]` | 中（多轮编辑偶发泛白褪色）`[项目实测]` | 基础编辑 | 无 |
| **角色 & 风格一致性** | **最高**（`ben_ep01` 实测 5/5，无风格断裂与发白）`[项目实测]` | 中上（偶发白底/天空洗白断裂）`[项目实测]` | 中（偶发发白褪色、构图偏离）`[项目实测]` | 中（草稿级） | 弱 |
| **Flow 内速度 / 路由** | **慢**：16:9+refs 走有头 Chrome，**90–400s**；仅 9:16 无 ref 单张走直连 `[项目实测]` | **快**：60–85s；t2i 与部分 i2i 走无头直连 `[项目实测]` | 60–188s `[项目实测]` | **极快**（API ~4s）`[官方确认]` | 不可用 |
| **API 参考价格（标准 / Batch）** | 1K `$0.0336` / 2K `$0.0504` / 4K `$0.113` / 8K `$0.3402`（Batch 50% off；**分层按返回图层数计费**）`[官方确认][社区实测]` | 约 `$0.0336` 起（与 NB3 1K 同价位）`[社区实测]` | `$0.134–$0.24`/张（比 NB3 贵 2–4 倍！）`[社区实测]` | 极低（轻量档） | `$0.02–$0.06`（已下线） |

> **选型定论**：`nano-pro` 在价格（贵 2–4 倍）、能力（无透明/无分层）、实测构图服从度（`ben_ep01` s10/s20 垫底）上已**全面被 `nano3` 淘汰**；`imagen4` 已退市。日常生产采用 **`nano3` 主力 + `nano2` 快速草稿/无头批量 + `nano2-lite` 极速分镜草图** 即可 `[项目实测][官方确认]`。

### 2.2 Nano Banana 3 在三大入口的可用性与费用对比

| 入口 | 费用与配额 | 核心特性可用性 | 自动化程度（对 `gflow-cli-next`） | 推荐用途 |
|---|---|---|---|---|
| **Google Flow（Web / `gflow`）** | **0 积分**（不扣 Veo 积分，走账号每日图像配额；Ultra 享高配额 + 4K 免费/高限超分）`[官方确认][项目实测]` | ✅ 14 参考图、默认 2K (2720×1530)、`@Character` 绑定、Flow UI 侧交互式分割/图层工具 `[官方确认][项目实测]`<br>⚠️ **`gflow` 0.116.0 局限**：仅支持传统出图（5 种比例），**未暴露透明背景 PNG / 图层分解 / SVG 导出**，且 16:9+refs 强制弹有头 Chrome（90–400s）`[项目实测]` | 半自动（有头弹窗抢焦点，不适合纯后台无人值守）`[项目实测]` | 常规单帧关键帧批量出图（充分利用 0 积分优势），或网页端手工微调 |
| **Gemini App（Web / Mobile）** | 包含在 Google AI Ultra 订阅内（按订阅档位给高每日限额）`[官方确认]` | ✅ 透明抠图、对象隔离、HEX 改色、对话式多轮编辑 `[官方确认]` | 无官方 CLI/API（纯手工交互） | 导演前期人设摸索、单张精细对话修图 |
| **Gemini API / AI Studio（`gemini-nano-banana-3`）** | 按张/按层付费（**可用用户的 Gemini API 赠金抵扣**）：<br>• 1K `$0.0336`（Batch `$0.0168`）<br>• 2K `$0.0504`（Batch `$0.0252`）<br>• 4K `$0.113`（Batch `$0.0567`）<br>• 8K `$0.3402`（Batch `$0.1701`）<br>⚠️ **分层分解按输出的每一层单独计费**（如拆 4 层 ≈ 4×单张价），且 `thinking_level=high` 另计少量推理 token `[官方确认][社区实测]` | ✅ **全功能满血**：`background="transparent"` 原生 RGBA PNG、3–6 层自动分解（Layer 0 补全底图 + Layer 1..N 像素对齐透明前景）、分层可编辑 SVG、硬二值 Mask 局部重绘、14 参考图、`thinking_level` (`minimal`/`medium`/`high`)、全画幅比例（21:9 等）`[官方确认]` | **100% 纯 API 无头自动化**（无浏览器、无 reCAPTCHA、无风控封号风险；注意 `high`+4K 超时需设 ≥300s）`[官方确认]` | **分层合成资产库建设（角色透明层/道具层/干净背景板）**、无人值守 CI 批处理、高难多角色/精确排版关键帧 |

> **成本账本（用 Gemini API 赠金跑一集 28 镜分层管线）**：若每集仅需生成 6–10 张新背景板 + 15–20 个独立透明角色/道具层（2K 标准 `$0.0504`/张），整集 API 费用仅约 **$1.3–$1.8（Batch 模式下 <$1）**，耗时从 Flow 有头 Chrome 的数小时压缩至几分钟，且完全不消耗 Flow 账号风控额度 `[推测]`。

### 2.3 如何用 Nano Banana 3 构建「分层合成」儿童动画流水线

传统 AI 动画一镜一画（单图端到端生成）的三大顽疾是：**背景机位漂移、多角色比例/数量错乱、道具凭空增删或变形**（如 `ben_ep01` 中红桶被画成大礼物盒、s22 六车两鼠圆圈站位难控）。利用 Nano Banana 3 的 **RGBA 透明层 + 场景图层分解 + 14 图参考 + 局部 Mask 重绘**，可在 `gflow-cli-next` 中升级为「分层生成 → 程序/人工合成 → 融合打光 → 图生视频」工业化管线：

```mermaid
flowchart LR
    A["1. 空镜背景板层 (Opaque 2K)<br/>锁定固定机位/光源/透视"] --> D["4. 程序化合成 Rough Comp<br/>(Python PIL/OpenCV 按分镜脚本摆位缩放)"]
    B["2. 角色透明层 (RGBA PNG)<br/>喂角色三视图 + 姿势/表情 prompt<br/>background='transparent'"] --> D
    C["3. 道具/前景透明层 (RGBA PNG)<br/>蛋糕/铃铛/藏宝图/前景树叶<br/>或拆解复用既有场景层"] --> D
    D --> E["5. 风格与光影融合 (Nano Banana 3 i2i / light pass)<br/>low/minimal 改动：仅加接触阴影、环境光反射、统一笔触"]
    E --> F["6. 缩放至 1920x1080 JPEG (<1MB)<br/>防 Flow 2K 上传拒绝 #719"]
    F --> G["7. Omni 1.2 Flash / Veo 3.1 Lite i2v<br/>→ 免费 1080p 超分"]
```

**四个关键落地技巧：**

1. **反向拆解复用旧资产（Layer Decomposition）**：对于已有完美全员图（如 `scene_21.jpg`、`scene_11.jpg`），直接通过 Gemini API 调用 `gemini-nano-banana-3`（`background="transparent"`, `thinking_level="high"`）请求回传 back-to-front 分层：Layer 0 自动获得**移除所有角色并补全背景的干净场景板**，Layer 1..N 自动获得**像素对齐、风格 100% 统一的独立角色/红桶透明 PNG** `[官方确认]`。以后任何同机位镜头直接复用 Layer 0，彻底消除机位漂移和「红桶变大成礼物盒」问题。
2. **角色与道具按姿势/表情预制透明贴纸库**：对主角本（开心/失落/惊讶/仰头/低头挖土）与两只田鼠，调用 `gemini-nano-banana-3` + `background="transparent"` + 角色参考图批量生成 RGBA 透明层。由于每张只画 1 个主体，**彻底杜绝多角色串色（如琪琪翻斗车长出菲利克斯的梯子）与重复道具** `[推测]`。
3. **合成后必做一次「轻度光影融合（Relight / Harmonize Pass）」**：直接把 PIL 拼贴图喂给视频模型，容易在动画开头出现「贴纸感」或边缘割裂。把拼贴图 + 风格参考喂给 Nano Banana 3（`thinking_level="medium"`），使用严格的 **Keep Clause**（`"Keep exact layout, character positions, proportions and designs from the composite image; only harmonize lighting from top-right, add soft ground contact shadows, and unify colored-pencil/3D shading across layers"`），即可既 100% 锁死站位/数量/比例，又获得浑然一体的电影级关键帧 `[社区实测][推测]`。
4. **3D 动画中的视差空镜与 2.5D 省钱招**：对于极慢推镜/摇镜的静态场景（如 s01、s25、s28），甚至可以直接把 Nano Banana 3 拆出的前景树叶层 + 中景车棚层 + 背景月亮天空层，在本地用 FFmpeg/Blender/Remotion 做 **2.5D 视差微推（0 积分、0 畸变、真 1080p/4K）**，把 Flow 视频积分全部省给有角色表演的核心镜头 `[推测]`。

---

## 3. 外部补充：OpenAI GPT Image 2.6 vs Nano Banana 3

OpenAI 于 **2026 年 11 月 4 日** 正式发布 **GPT Image 2.6**（官方公告：`https://openai.com/index/introducing-images-2-6/`），同步覆盖 ChatGPT、Codex 与 API，分为 **Flare**（极速迭代，低质量档最快 ~6s）与 **Sunburst**（高精细节、复杂构图与多轮一致性）两个变体 `[官方确认]`。

### 3.1 核心能力横向对比

| 维度 | Nano Banana 3 (`gemini-nano-banana-3`) | OpenAI GPT Image 2.6 (`sunburst` / `flare`) | 胜出 / 差异点评 |
|---|---|---|---|
| **透明背景（RGBA）** | 原生支持透明背景 PNG；且支持**从完整图反向拆出 3–6 个像素对齐透明层** `[官方确认]` | 原生支持 `background="transparent"`（PNG/WebP），**无透明附加费**（注：旧版基础 `gpt-image-2` 已下线透明参数并报 400，需用 2.5/2.6）`[官方确认][社区实测]` | **NB3 胜在「图层拆解」**；单主体透明生成二者打平 |
| **局部编辑与精准控制** | 点选/涂鸦分割、硬二值 Mask、不改周围像素、HEX 色值与字体名精准映射 `[官方确认]` | 支持 **Markup-Guided Edits**（直接在原图上画红圈/箭头/文字标注让模型按标注局部修改）、Mask 编辑、`complexity` 参数（`low`/`medium`/`high`）`[官方确认]` | **各有所长**：代码自动化选 NB3（硬 Mask + 图层）；人工快速返修选 GPT-2.6（圈选涂鸦最直观） |
| **多参考与风格一致性** | 上限 **14 张**（10 物体 + 4 角色）；字面遵循度极高，2D 绘本/固定 IP 风格锁定极稳 `[官方确认][项目实测]` | 上限 **16 张**；`sunburst` 多轮编辑角色/品牌一致性强，偏重电影氛围与商业质感（偶会“主动美化”细节）`[官方确认][社区实测]` | **固定儿童 IP 连续分镜首选 NB3**；概念氛围探索选 GPT-2.6 |
| **文字渲染与排版** | 强，且支持**分层 SVG 实时可编辑文字**（错字/多语言本地化无需重绘）`[官方确认]` | **单遍海报/片头排版审美极强**，中英文标题自然融合画面光影，亦支持 SVG 导出 `[官方确认][社区实测]` | **片头标题卡/封面排版 GPT-2.6 审美更省心**；需程序改字选 NB3 分层 SVG |
| **独有格式与分辨率** | 最高 **8K**（1K/2K/4K/8K），分层 PNG + 分层 SVG `[官方确认]` | 最高 **4K**，原生支持 **循环动态 GIF** 输出（直接出短动效）`[官方确认]` | NB3 赢分辨率与图层；GPT-2.6 赢原生循环 GIF |
| **计费与用户现有权益** | • **Flow 内**：0 积分（走 Ultra 每日图像配额）<br>• **Gemini API（可用赠金）**：1K `$0.0336`、2K `$0.0504`、4K `$0.113`（Batch 半价）`[官方确认]` | • **ChatGPT / Codex 会员**：包含在订阅额度内（受 5 小时滚动限额约束，适合人工/交互调用）<br>• **API 按 Token 计费**：文本输入 `$5/1M`、图输入 `$8/1M`、图输出 `$30/1M`（Batch 半价），1024×1024 实测约 `$0.025–$0.07`（低至中/高档），4K Max 最高约 `$0.21` `[官方确认][社区实测]` | 批量关键帧 **Flow(0 元) / NB3 API(赠金)** 最省；GPT-2.6 宜作定向补位 |

### 3.2 什么时候用 GPT Image 2.6 补位？（决策规则）

不要把 GPT Image 2.6 与 Nano Banana 3 混在同一集的普通连续镜头里（否则容易产生微妙的材质/笔触色偏）；仅在以下 **5 种明确场景** 切入补位 `[社区实测][推测]`：

1. **片头标题卡、片尾字幕卡、小红书 3:4 封面海报**：GPT Image 2.6 `sunburst` 的整体平面构成、氛围打光与标题融合度往往一步到位，适合做独立于正片镜头的包装视觉。
2. **前期人设 / 3D 风格探索与氛围概念图（Look-Dev）**：当从 2D 绘本拓展到 3D 材质测试时，`gpt-image-2.6-flare` ~6 秒极速出大量光影/材质变体，定稿后再交给 Nano Banana 3 做全集一致性锁图。
3. **直观“红笔批注”返修（Markup-Guided Edit）**：导演审片发现某张关键帧需要“把这里调小、把车头转 15 度、把红桶移到角落”，在原图上直接画红圈+箭头喂给 GPT Image 2.6 `sunburst` 做局部修图，比反复调文字 prompt 更快。
4. **Google 安全过滤误伤时的异构兜底**：若某张儿童/动物互动关键帧在 Flow 或 Gemini API 连续触发安全误杀，用 GPT Image 2.6 生成透明角色/替代关键帧，再喂回 Flow 视频管线。
5. **轻量动态贴纸 / 宣发循环 GIF**：小红书/微信表情包或片尾小彩蛋需要 2–3 秒循环透明/卡通动图时，直接用 GPT Image 2.6 原生 GIF 输出，0 Flow 视频积分。

---

## 4. 已知短板、典型失败模式与规避方案

结合 `ben_birthday_ep01` 实拍审计 `[项目实测]`、Google 官方文档 `[官方确认]` 及社区 2026 下半年评测 `[社区实测]`，整理六大高频坑位及可执行规避策略：

### 4.1 失败模式与规避对照表

| 失败模式 | 高发模型 | 典型表现（含本项目实例） | 提示词规避写法 | 工程 / 流程规避方案 |
|---|---|---|---|---|
| **1. 道具重复 / 误认膨胀** | NB3 / NB2 / Omni 1.2 | • `ben_ep01` s20/s22 固定元素「红桶+绿蝴蝶结」被放大画成礼物盒，甚至脚边多出一个红色礼物盒 `[项目实测]`<br>• `ben_ep01` s07b NB2 藏宝图画出两个红叉 `[项目实测]`<br>• 请求 "three oranges" 画出 4 个 `[社区实测]` | • 明确**空间锚定+数量唯一性**：`"exactly ONE red bucket, small and placed in the far-left background"`<br>• 叠加精准负向约束：`"no gift boxes, no presents, no duplicate props"` | • **分层合成治本**：用 NB3 API 拆出不含红桶的 Layer 0 背景板，或把道具作为独立透明层按像素坐标贴合<br>• 全员镜头优先复用已审定母版（如 `scene_21`） |
| **2. 角色漂移 / 特征串色** | Omni 1.2 (长镜) / Veo Lite / NB2 / NB-Pro | • `ben_ep01` s10 旧版图纸从灰色压路机漂成黄色拖拉机 `[项目实测]`<br>• NB2 出现白底/天空洗白、NB-Pro 发白褪色 `[项目实测]`<br>• 工程车特征互串（红翻斗车长出消防梯/警灯） | • **特征正反双锁**：`"Kiki the red dump truck (red dump bed ONLY, NO blue lights, NO silver ladder)"`<br>• **编辑必加 Keep Clause**：先声明锁死哪些元素，再说改动项<br>• 视频 motion 里重复锚定关键道具属性（如 `"the drawing always stays the same blue road roller, never turning into a tractor"`）`[项目实测]` | • 关键帧主力用 **NB3**（淘汰 `nano-pro`）<br>• 对复杂单镜（跨角度/易漂移）先跑 NB3 多参考出关键帧，或视频端用 Omni 1.2 **r2v + 角色三视图**（注意 r2v 不锁首帧构图）<br>• 视频局部漂移优先用 Omni 1.2 `video edit` 原地修 |
| **3. 手指 / 动物爪 / 轮子与履带结构错乱** | NB3 / NB-Pro / Omni 1.2 | • `ben_ep01` s07 原 prompt 下 NB3 画出**粉色类人手**，NB-Pro 画出熊掌比例 `[项目实测]`<br>• `ben_ep01` s09 旧 take1 小挖掘机**四个橡胶轮变履带** `[项目实测]`<br>• 3D 角色多指、怪异握持、机械臂变成双臂 | • **解剖级正反描述**：动物爪写 `"tiny furry field-mouse paws with small delicate claws, NOT human hands, NO human fingers"`；车辆写 `"four round black rubber tires (NO caterpillar tracks, NO treads), strictly ONE single yellow digger arm"` `[项目实测]`<br>• 简化手部/机械臂握持交互，避免复杂遮挡抓握 | • **先 360p 草稿验结构**（Omni 1.2 1 积分/s），确认四轮/单臂/爪子无畸变再升 720p 正式拍<br>• 3D 动画中给每个角色建标准正/侧/3/4 三视图固定喂 ref |
| **4. 镜头内凭空出现多余角色/物体** | Omni 1.2 (i2v/edit) / Veo Lite | • 空镜 s01/s03 中远处莫名开出路人车辆<br>• `video edit` 大改光照时背景元素忽隐忽现 `[社区实测]` | • 结尾必加防刷怪句：`"yard remains completely empty, no new vehicles or characters enter the frame"`<br>• `video edit` 一次只改 1 个小维度，禁止单轮大幅改环境光 | • 静态空镜优先用 **Veo 3.1 Lite**（运动保守，不易脑补新物体）或 **NB3 分层 + 2.5D 本地视差推镜** |
| **5. 画面文字 / 字幕乱码** | Omni 1.2 / Veo Lite / NB2 | • 藏宝图/木牌自动刷出乱码英文字母<br>• 视频中随镜头移动的标牌文字扭曲变形 `[社区实测]` | • **正片画面默认禁字**：`"absolutely no letters, no words, no numbers, no signage text, no subtitles"`（ep01 实测有效）<br>• 必须出字时用英文双引号锁死拼写+字号+基线，NB3 开 `thinking_level="high"` | • **字幕与包装全走后期叠加**（FFmpeg / Remotion / NB3 分层 SVG 独立文字层），绝不让视频模型直接生成中文台词字幕 |
| **6. 儿童内容安全过滤误伤** | Flow / Veo 3.1 / Omni 1.2 / Gemini API | • 含 `child / toddler / kid / boy / girl` 或叠加 `sad / crying / alone / lost / falling` 易触发未成年人保护误杀<br>• 图像能过但喂给视频 i2v 时被视频审核拒收（常见错误码 `17301594` / `58061214`）`[社区实测]` | • **用风格化/拟人化词替代人类幼童词**：用 `small stylized character / cute anthropomorphic vehicle / whimsical picture-book creature` 替代 `little boy/girl/toddler`<br>• **弱化负面情绪词**：用 `quietly looking down, gentle expression` 替代 `sad, lonely, crying`<br>• **i2v 文本脱敏**：图像已承载角色外观时，视频 prompt 仅写纯运镜与物理动作，删去所有年龄/性别描述 `[社区实测]` | • 遵循「先空景→再逐层加角色」渐进构建<br>• 多次误伤时用 **GPT Image 2.6** 生成中性化/更卡通化关键帧（强化非写实画风锚词如 `paper-cutout / claymation / picture-book illustration`）再入视频管线 |

### 4.2 `gflow-cli` 自动化工程实操坑位补充 `[项目实测]`

1. **Nano Banana 3 2K 图上传 i2v 易被拒（#719）**：`nano3` 在 Flow 默认输出 2720×1530（2K），直接作为 `video i2v --initial-frame` 上传曾触发 `MediaUploadRejectedError`（exit 27，未扣积分）。**标准前处理规则**：凡 `nano3` 关键帧喂视频前，统一本地缩放压缩至 **`1920×1080 JPEG`（~0.5–0.75 MB）** `[项目实测]`。
2. **有头 vs 无头路由陷阱**：`gflow` 0.116.0 下，`nano3` 带本地 refs + 16:9 强制走有头 Chrome（90–400s），`video i2v --end-frame` 强制走有头 Chrome，不可多进程并发抢窗口；两次调用间保持 **35–55s 随机冷却** 以避免 `PUBLIC_ERROR_UNUSUAL_ACTIVITY` `[项目实测]`。
3. **1080p 视频超分免费且显著提锐，但有轻微“描边化”**：`gflow video upscale --scale 1080p` 实测 0 积分、无头直连 60–75s、锐度较 ffmpeg lanczos 高 4–6 倍，但会使 2D 彩铅线条略偏重、虚化背景带轻微网点；3D 卡通画面通常收益更高，4K 超分（~50 积分/镜，Ultra 专属）性价比偏低，一般 1080p 交付无需开启 `[项目实测]`。
4. **已下线模型防呆**：2026-12-07 之后切勿在脚本或 Manifest 中硬编码 `omni-flash`、`veo-fast`、`veo-quality` 或 `imagen4`，统一由下方能力注册表动态校验 `status == "active"`。

---

## 5. 模型能力注册表说明（YAML 草稿）

可直接被 `gflow-cli-next` 代码读取的模型能力注册表已保存至：
[R3_model_registry.yaml](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R3_model_registry.yaml)

### 5.1 Schema 设计要点
- **`models` 列表**：按 `id` 唯一索引，覆盖全部 **Flow 视频模型**（含已下线标记，便于 CLI 兼容报错与自动迁移）、**Flow 图像模型**、**Gemini API 图像模型**（用于分层/透明管线）与 **OpenAI GPT Image 2.6**（外部补位）。
- **核心代码消费字段**：
  - `id` / `provider` / `surface`（`flow` | `gemini_api` | `openai_api`）/ `kind`（`video` | `image`）/ `status`（`active` | `retired`）
  - `gflow_aliases` / `flow_family_key` / `flow_wire_key` / `api_model_id`
  - `modalities`（`t2v`, `i2v`, `i2v_first_last`, `r2v`, `extend`, `v2v_edit`, `t2i`, `i2i`, `transparent_rgba`, `layer_decompose`, `layered_svg`, `mask_edit`, `markup_edit`, `gif`）
  - `durations_sec` / `max_duration_sec` / `resolutions` / `aspect_ratios` / `max_refs`
  - `pricing`（结构化区分 Flow 积分 `credits_per_sec` / `credits_per_clip_by_tier` 与 API 美元单价，支持 `cost_estimator` 直接预算）
  - `strengths` / `weaknesses` / `recommended_use_cases` / `limitations` / `gflow_transport_notes`
- **`routing_presets`**：内置面向《小挖掘机本》儿童动画的声明式路由规则（`establishing_static`、`dialogue_closeup`、`action_motion`、`multi_character`、`exact_first_last`、`keyframe_layered`、`title_card_fallback`），可直接被编排器按镜头标签自动选型。

---

## 6. 参考来源清单

### 官方来源 `[官方确认]`
1. Google Blog — Nano Banana 3 发布公告（2026-12-08）：https://blog.google/innovation-and-ai/models-and-research/gemini-models/nano-banana-3/
2. OpenAI Official — Introducing Images 2.6（2026-11-04）：https://openai.com/index/introducing-images-2-6/
3. Google Flow 官方帮助中心与积分说明：https://support.google.com/flow 与 https://support.google.com/flow/answer/15000000
4. Google Flow 地区支持说明：https://support.google.com/flow/answer/16353544
5. Google Flow 官方更新日志（2026-11-05 Omni 1.2 发布、2026-12-04 Tools 与多比例更新等）：`https://flow.google.com/changelogs`（本地缓存原文见 [2026-11-05-v0-119a1844-21e0-46dc-8495-b8.txt](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/research/flow_notes/2026-11-05-v0-119a1844-21e0-46dc-8495-b8.txt) 与 [flow_changelog_entries.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/research/flow_changelog_entries.json)）
6. Google DeepMind 模型总览（Nano Banana / Gemini Omni / Veo）：https://deepmind.google/models/
7. Gemini API 图像生成开发者文档：https://ai.google.dev/gemini-api/docs/image-generation

### 本项目实测与源码证据 `[项目实测]`
8. 《小挖掘机本》画面技术审计报告（2026-12-09）：[report.md](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/report.md)
9. 《小挖掘机本》第一集分镜与制作配置：[production.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/production.json)
10. `gflow-cli` 模型目录与积分抓包源码：[model_catalog.py](file:///Volumes/1TB/个人项目/gflow-cli-next/src/gflow_cli/api/model_catalog.py)、[flow_htrjv_model_families.json](file:///Volumes/1TB/个人项目/gflow-cli-next/tests/fixtures/flow_htrjv_model_families.json)、[flow_credit_quotes.json](file:///Volumes/1TB/个人项目/gflow-cli-next/tests/fixtures/flow_credit_quotes.json)
11. `gflow-cli` 能力矩阵、Flow 自动化实测与已知问题：[CAPABILITIES.md](file:///Volumes/1TB/个人项目/gflow-cli-next/docs/CAPABILITIES.md)、[FLOW_TIPS.md](file:///Volumes/1TB/个人项目/gflow-cli-next/docs/FLOW_TIPS.md)、[KNOWN_ISSUES.md](file:///Volumes/1TB/个人项目/gflow-cli-next/KNOWN_ISSUES.md)、[REFERENCE_STRATEGIES.md](file:///Volumes/1TB/个人项目/gflow-cli-next/docs/REFERENCE_STRATEGIES.md)、[IMAGE_UPSCALE_RECON.md](file:///Volumes/1TB/个人项目/gflow-cli-next/docs/IMAGE_UPSCALE_RECON.md)

### 社区与第三方评测参考 `[社区实测]`
12. Nano Banana 3 API 定价、图层分解与 `thinking_level` 实测汇总：BenchLM / OrcaRouter / FlavioCopes / Dev.to / VentureBeat / The Decoder（2026-12）
13. GPT Image 2.6（Sunburst / Flare）vs Nano Banana 3 盲测与 Token 计费解析：CellCog / CodexDesign / MindStudio / APIYi / OpenArt（2026-11 ~ 2026-12）
14. Veo 3.1 Lite vs Omni 1.2 Flash 音画同步、口型及儿童卡通安全过滤规避实战：Google AI Developer Forum / Picsart / DreamDrive / Prompt-Eval（2026-09 ~ 2026-12）
