# R7：Google AI Studio / Gemini API 在儿童动画制作工作流中的最优用法研究报告

> **研究日期**：2026-12-10 ｜ **数据基线**：2026-09 ~ 2026-12（以近 3 个月官方发布与文档为准）
> **预算与定位**：每月 **$100 Gemini API 额度**（“该用就用，追求最高质量”）+ **Google AI Ultra 会员（Flow 负责主关键帧与主视频生成）**
> **适用项目**：`paoma-dub`（配音/混音/成片管线）× `gflow-cli-next`（卡片库/分镜编译/Flow 调度）
> **可信度标注**：`[官方确认]` Google 官方文档 / 博客 / 价格页 ｜ `[项目实测]` 本地代码与 `ben-s01e03` / `ben_birthday_ep01` / R2 / A2 实测数据 ｜ `[社区实测]` 第三方基准与开发者实测 ｜ `[推测]` 基于官方单价与项目规模的估算

---

## 0. 执行摘要与核心结论

1. **先看两个迫在眉睫的时间节点** `[官方确认]`：
   - **2026-12-15（5 天后）**：`lyria-realtime-exp`（Live Music API）将正式关停且无自动重路由，音乐管线必须使用 **`lyria-3.5`**（完整曲，$0.08/首）或 **`lyria-3-clip-preview`**（30s，$0.04/首）。
   - **2027-01-01（22 天后）**：`gemini-3.8-flash-tts` / `flash-lite-tts` 促销半价期结束，价格将翻倍（Flash 输出从 `$9/1M` 升至 `$18/1M`，即从 `~$0.014/分` 升至 `~$0.028/分`）。但即便翻倍后，**$100/月仍可买 ~3,570 分钟最高质量 Flash TTS**，单集 5 分钟正片配音不到 `$0.15`——**绝不必为省几分钱降级音质**。
2. **模型核实结果（2026-12-10 最新在役阵容）** `[官方确认][项目实测]`：
   - **TTS**：官方主力确为 **`gemini-3.8-flash-tts`**（旗舰创意配音）与 **`gemini-3.8-flash-lite-tts`**（高速高吞吐）；`ai.google.dev` 官方主力列表中**并无公开的 `gemini-3.8-pro-tts`**（仅个别第三方工具集成提及），`paoma-dub` 已率先接入 3.8 系列，但存在若干高价值能力未启用（见 §2.3）。
   - **多模态推理/导演/审片**：最新旗舰为 **Gemini 4 家族**——**`gemini-4-carbon`**（最强推理，`$4/$20`）、**`gemini-4-neon`**（平衡前沿推理，`$3/$15`，隐式缓存读仅 `$0.15` 享 95% 折扣）、**`gemini-4-hydrogen`**（高性价比，`$1.50/$7.50`）；支持 **Flex / Batch 50% 折扣**。
   - **图像/视频 API**：**`gemini-nano-banana-3`**（2026-12-08 发布，支持原生透明 RGBA、3–6 层分解、可编辑 SVG、4K/8K、seed、Batch 半价）与 **`gemini-omni-1.2-flash`**（`$12/1M` 视频输出 token，720p `~$0.07/s`、4K `~$0.21/s`）；独立 Veo 3.1 预览接口与 Imagen 4 已从 Gemini API 退市。
3. **$100/月“追求最高质量”的花钱哲学** `[推测]`：
   - **必花（P0，极低单价、极高质量回报）**：① 全量 `gemini-3.8-flash-tts` + `voices.create` 固化角色音色；② `gemini-4-carbon`/`neon` 生成与打磨 `production.json`；③ `gemini-4-neon` 多模态逐镜自动视觉 QA（配合 95% 隐式前缀缓存，5 分钟正片全套审片仅 `~$3.2`）；④ `lyria-3.5` 替代手写 MIDI 合成。
   - **定向花（P1，解 Flow 痛点）**：用 **`gemini-nano-banana-3` API** 专门跑 **图层分解（Layer Decomposition）**、**4K 关键空景底板/绘本封面**、**可编辑 SVG 标题卡**，以及把 `paoma-dub/series_assets.py` 从 NB2.1 白底抠图升级为 NB3 原生透明。
   - **坚决不花（P3，留在 Flow Ultra 积分）**：常规 720p/1080p 视频生成绝不走 `gemini-omni-1.2-flash` API（1 集 5 分钟正片走 API 需 ~$28，而在 Flow Ultra 仅耗 ~600–750 积分 + 0 积分 1080p 超分）。
   - 按此配比：**1 集 60 秒短集总 API 成本约 `$1.8–$2.8`**，**1 集 5 分钟正片总 API 成本约 `$5.8–$8.6`**；$100/月可高质量支撑 **10–14 集 5 分钟正片** 或 **30–40 集 60 秒短集**，且仍有余量用于前期 IP 人设/4K 底板/实验性重抽。

---

## 1. `paoma-dub` 现有 Gemini API 调用盘点（基线审计）

基于本地仓库 `/Volumes/1TB/个人项目/paoma-dub` 静态扫描 `[项目实测]`，当前项目已采用新版 `google-genai` SDK 的 **Interactions API**（`client.interactions.create`, `api_version="v1beta"`），涉及模块与模型如下：

| 业务环节 | 本地源码位置 | 当前硬编码模型 | 调用方式 | 现状与主要短板 |
|---|---|---|---|---|
| **剧情配音（原创故事）** | [story_voices.py:65-218](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_voices.py#L65-L218) | `gemini-3.8-flash-tts`（满额切 `lite`） | 逐句调 `synthesize_single_tts_line`（`interactions.create` + `speech_metadata`） | 1. **未启用 `voices.create` 固化音色**，直接用预置名（`Kore`/`Puck`/`Leda`/`Zephyr`）；<br>2. **逐句单发**，未利用多说话人一次合成或对话上下文；<br>3. 仅依赖 `QuotaLedger` 硬限 100 RPD（Tier 1 遗留上限）。 |
| **译制配音（宏打包引擎）** | [macro_tts.py:166-517](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/macro_tts.py#L166-L517)、[schema.py:11](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/schema.py#L11) | `gemini-3.8-flash-tts` + `gemini-3.8-flash-lite-tts` | L1 缓存 + L2 `<long pause>` 宏包精切 + L3 双池 + L4 Batch + L5 限流 | 架构极完善，但 Batch JSONL 仍按旧 `generateContent` 字段 `speechMetadata`/`voiceConfig.voice` 拼装（需随 3.8 正式 schema 复核），且为省 RPD 会把非高亮句下放 `lite`。 |
| **声优工厂（Voice Design）** | [direct_script.py:71-86](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/direct_script.py#L71-L86)、[paoma_kids_cast.json](file:///Volumes/1TB/个人项目/paoma-dub/config/paoma_kids_cast.json) | `client.voices.create` (`type="prompted"`) | 仅译制/系列声优库调用，持久化 `voice_...` ID | 1. 仅用在 `SeriesCast`，**尚未接入《小挖掘机本》`production.json` 的 `cast_voices`**；<br>2. `cast.json`（[assets/ip_ben/voices/cast.json](file:///Volumes/1TB/个人项目/paoma-dub/assets/ip_ben/voices/cast.json)）保留了从 ep01 切出的参考音 WAV 给开源 `qwen3tts`，未同步做 Gemini Voice Design / Replication 锁定。 |
| **编剧 / 转写 / 分集** | [direct_script.py:97-166](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/direct_script.py#L97-L166)、[schema.py:12](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/schema.py#L12) | `gemini-3.5-transcribe`、`gemini-4-hydrogen`、`gemini-4-neon` | `interactions.create` + `previous_interaction_id` + JSON Schema | 仅面向「外片译制」生成 `EpisodePlan`，**尚无面向原创动画「卡片库 → `production.json`」的 Gemini 4 生成/打磨管线**，也未引入 `gemini-4-carbon`。 |
| **系列绘本出图与配乐** | [series_assets.py:35-36,198-282](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/series_assets.py#L35-L36) | `gemini-nano-banana-2.1`、`lyria-3-clip-preview` | `interactions.create`（1K 出白底图 + OpenCV/SciPy 去白底；30s BGM 循环） | 1. 生图停留在 **NB2.1 + 手写白底抠图**，未升级到 NB3 原生透明；<br>2. 配乐停留在 **30 秒 `lyria-3-clip-preview` 交叉循环**，未升级到 `lyria-3.5` 完整分幕曲。 |
| **原创故事配乐** | [story_audio.py:34-110](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_audio.py#L34-L110) | 无（本地 Python 正弦波+谐波合成） | 手写 MIDI 音符合成长笛/钢片琴/八音盒 | 零成本、无版权风险，但音色机械感明显，情感起伏与听觉品质远不如 `lyria-3.5` 真实器乐编制。 |
| **视觉 QA** | 缺失（`paoma-dub` 无自动化审片模块） | 无 | 目前靠人工审 contact sheet（`gflow-next review`） | **最大提质增效空白**：关键帧与视频的道具数量、四轮/履带、爪子/人手、风格一致全靠肉眼排查。 |

> **参考集规模基线（来自本地真实 `production.json`）** `[项目实测]`：
> - **60 秒短集**（[ben-s01e03/production.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/production.json)）：7 镜头，总时长 **54s**，10 句台词（193 字），4 个说话人。
> - **5 分钟正片**（[ben_birthday_ep01/production.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/production.json)）：28 镜头，总时长 **268s（4 分 28 秒）**，47 句台词（648 字，含 1 句 6 人合唱），10 个说话人。

---

## 2. Gemini 3.8 TTS 深度研究与 `paoma-dub` 升级方案

### 2.1 型号核实与核心参数总览（2026-12-10）

| 维度 | `gemini-3.8-flash-tts`（旗舰首选） | `gemini-3.8-flash-lite-tts`（高吞吐备用） | 说明与信源级别 |
|---|---|---|---|
| **官方定位** | 旗舰创意 TTS：演播室级保真、细腻情绪表演、长篇稳定性、130+ 语言与方言 | 轻量低延迟高速生产：101+ 语言，适合大批量辅助轨/低优先级播报 | `[官方确认]`；注：旧版 2.5 / 3.1 预览 TTS 已逐步退市；`ai.google.dev` 无公开的 `gemini-3.8-pro-tts` |
| **音频计费计量** | **25 audio tokens / 秒**（1,500 tokens / 分钟） | **25 audio tokens / 秒**（1,500 tokens / 分钟） | `[官方确认]` 输出采样 24 kHz 单声道 WAV（亦支持电话 μ-law / a-law） |
| **促销价（≤ 2026-12-31）** | 输入 `$0.50/1M` ｜ 输出 **`$9.00/1M`**（**~$0.014 / 分钟**） | 输入 `$0.50/1M` ｜ 输出 **`$6.00/1M`**（**~$0.0095 / 分钟**） | `[官方确认]` 促销期仅剩 21 天！ |
| **标准价（2027-01-01 起）** | 输入 `$1.00/1M` ｜ 输出 **`$18.00/1M`**（**~$0.028 / 分钟**） | 输入 `$1.00/1M` ｜ 输出 **`$12.00/1M`**（**~$0.019 / 分钟**） | `[官方确认]` 翻倍后仍极便宜；Batch API 另享 **50% 折扣** |
| **多说话人能力** | **原生支持单次最多 2 个说话人**（对话交替、自然接话/气口） | 同左（最多 2 个说话人） | `[官方确认]` 每段必须显式通过 `speech_metadata.speaker` 绑定角色 |
| **情绪 / 语速 / 停顿控制** | 双层控制：`speech_metadata.style`（持续表演风格）+ 内联标签 `<short pause>` `<long pause>` `<laugh>` `<sigh>` `<gasp>` `<breath>` `<cough>` | 同左，但微表情/气声/童声演绎细腻度弱于 Flash | `[官方确认][社区实测]` 严禁把舞台说明混进纯台词文本，防误读 |
| **音色设计 & 克隆** | `client.voices.create` 支持 **Voice Design（文本捏音色）**、**Voice Replication（~30s 样本+口头授权录音克隆）**、Voice Remix、Extended Voice Library | 支持调用同一项目已存 `voice_...` ID | `[官方确认]` 每项目最多持久化 **200 个**自定义音色，最后使用后保留 **1 年** |
| **流式（Streaming）** | 原生支持低延迟音频流式输出（`streamGenerateContent` / Interactions 流式） | 同左，首包延迟更低 | `[官方确认]` 离线成片管线用非流式 WAV 即可，交互试听可用流式 |
| **配额与限流（RPD/RPM）** | Free Tier 极紧（历史约 ~10 RPD 且数据可能用于改进产品）；**Paid Tier 1 社区实测存在 ~100 RPD 后端隐形上限**；Tier 2+ 解锁高 RPD | 同左，与 Flash 独立计数（可双池互备） | `[官方确认][社区实测]` 需在 `aistudio.google.com/rate-limit` 查看账号实时配额；**月花 $100 易满足升级 Tier 2 条件** |
| **中文普通话质量** | **业界顶尖**：Artificial Analysis 发音鲁棒性榜前列；普通话变调（三声变调、“一/不”变调）、多音字与语气助词（呢/吧/啊/咯）极自然，中英混读衔接顺滑 | 清晰准确，但童声灵动感与绘本呼吸感略逊于 Flash | `[社区实测][项目实测]` 极长跨请求场景偶有轻微音色漂移，需配合固化 `voice_id` 与参考 style 锁定 |

### 2.2 $100 / 月可支持多少分钟 TTS？（精确测算）

按每分钟中文配音约 240 字（含 `speech_metadata.style` 合计输入约 800–1,000 tokens）+ 输出 **1,500 audio tokens/分**计算 `[官方确认][推测]`：

| 计费场景 | `gemini-3.8-flash-tts` 单价/分 | **$100 可买分钟数（Flash）** | `gemini-3.8-flash-lite-tts` 单价/分 | **$100 可买分钟数（Lite）** |
|---|---|---|---|---|
| **2026-12 促销期・同步实时** | `$0.0140 / 分` | **~7,140 分钟（119 小时）** | `$0.0095 / 分` | **~10,520 分钟（175 小时）** |
| **2026-12 促销期・Batch 半价** | `$0.0070 / 分` | **~14,280 分钟（238 小时）** | `$0.0048 / 分` | **~20,830 分钟（347 小时）** |
| **2027-01 标准期・同步实时** | `$0.0280 / 分` | **~3,570 分钟（59.5 小时）** | `$0.0190 / 分` | **~5,260 分钟（87.7 小时）** |
| **2027-01 标准期・Batch 半价** | `$0.0140 / 分` | **~7,140 分钟（119 小时）** | `$0.0095 / 分` | **~10,520 分钟（175 小时）** |

> **核心结论**：哪怕按 2027 年涨价后的**同步实时最高价**算，1 集 5 分钟正片（实际有效人声 ~3.2 分钟，叠加 1.5× 抽卡重录与 6 人合唱 ≈ 5 分钟合成量）也只花 **`$0.14`（约人民币 1 元）**！60 秒短集只花 **`$0.025`**。因此 **$100 预算下，所有角色一律锁死 `gemini-3.8-flash-tts`**，不再把旁白/配角降级到 `flash-lite-tts`。

### 2.3 中文儿童故事配音最佳实践

1. **声线防刺耳与护耳原则（2–6 岁幼童）**：
   - 在 `voices.create` 的 `design_prompt` 与每句 `speech_metadata.style` 中，始终显式约束 **柔和高频、无尖啸**（如 `"soft rounded upper register, warm velvety timbre, zero harshness, never shrill or piercing"`），避免小动物/儿童声线在手机外放时刺耳。
2. **双层指令分离（消除“把提示词念出来”与情绪漂移）** `[官方确认]`：
   - **`speech_metadata.style`**：写**持续性的情绪基调、语速、年龄感、吐字要求**（用简洁英文或中英混合指令，3.8 对英文声学形容词如 `breathy whisper`, `bouncy playful cadence`, `gentle smiling resonance` 响应极稳）。
   - **纯台词 `text` + 尖括号内联标签**：只放要念的台词和**瞬间发声事件**——如：
     - 吹蜡烛/惊喜气口：`“呼——<breath> 祝我生日快乐！”`
     - 发现线索时的偷笑：`“<laugh> 本！本！<short pause> 快看这里！”`
     - 睡前晚安停顿：`“晚安，<short pause> 本。”`
3. **跨集音色一致性（解决“同一角色今天甜明天哑”）**：
   - **最佳实践 A（推荐，最稳零授权风险）**：为每个常驻角色（泡妈旁白、本、金棕田鼠、灰棕田鼠、卡拉、威利、琪琪、鲁迪、菲利克斯）调用一次 `client.voices.create(type="prompted", store=True)`，将返回的 `voice_...` 写入 `assets/ip_ben/voices/cast.json` 作为**全系列唯一音色真源**（比每次用预置 `Puck`/`Leda` + 自由描述更稳定，跨集微漂移显著降低）。
   - **最佳实践 B（已有完美样本时）**：若已对 `ben_birthday_ep01` 选出的参考音（如 [narrator.wav](file:///Volumes/1TB/个人项目/paoma-dub/assets/ip_ben/voices/narrator.wav)）极为满意，但需注意 Google 的 **Voice Replication 强制要求提交真人朗读的口头授权录音（`consent_audio`）** `[官方确认]`，AI 合成参考音不可直接走克隆接口，仍应采用 **Voice Design + `base_voice` 锚定**（正如 [direct_script.py:78](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/direct_script.py#L78) 的设计）。
4. **双人同镜对话一次合成（提升接话自然度）**：
   - 凡同一镜头内仅有 **≤2 个角色交互对话**（如 `ben` 与 `mouse_a` 一问一答），可用 3.8 的**原生双说话人一次合成**：角色情绪承接、呼吸节奏和问答呼应比单句独立拼贴自然得多，同时一次 API 调用减半 RPD 消耗！
   - 若镜头内超过 2 个说话人，或需要精确卡点独立对口型/独立声像（panning），仍按角色单轨输出。

### 2.4 与 `paoma-dub` 当前实现的 6 项具体升级清单

| 升级点 | `paoma-dub` 现状（代码位置） | 建议升级方案 | 预期收益 |
|---|---|---|---|
| **① 剧情管线接入 `voices.create` 持久化音色** | [story_voices.py:110,203](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_voices.py#L110) 直接读取 `performance["gemini_voice"]`（预置名 `Kore`/`Puck`），未走 `ensure_series_voices()` | 统一打通 `SeriesCast` 与 `production.json["cast_voices"]`：优先读取已固化的 `voice_...` ID，缺失时调 `client.voices.create(..., store=True)` 回写 `cast.json` | 彻底锁死全季 9 个角色声线，避免同一角色在不同镜头/不同集出现音色漂移 |
| **② 取消非必要降级到 `flash-lite-tts`** | [macro_tts.py:137](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/macro_tts.py#L137)、[paoma_kids_cast.json:9](file:///Volumes/1TB/个人项目/paoma-dub/config/paoma_kids_cast.json#L9) 将旁白/爸爸设为 `lite` 档 | 付费额度充足时（$100/月），全角色默认 `model_tier="flash"`（`gemini-3.8-flash-tts`），仅在遭遇 429/RPD 上限时自动回退 `lite` | 旁白与大块头角色情感与呼吸感全面升级，单集仅多花 <`$0.04` |
| **③ 启用内联表演标签 + 精简 `style` 提示** | [story_voices.py:88](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_voices.py#L88) 把中文化指导直接拼长句，未在台词内利用 `<short pause>`/`<breath>`/`<laugh>` | 允许 `production.json` 台词带 `tts_text`（含 `<short pause>`/`<breath>`/`<laugh>`）与字幕纯文本 `text` 分离；`style` 改为结构化英文声学模板 + 中文微调 | 解决“吹气/喊两声名字/晚安停顿”等高难句的演绎自然度，且不污染屏幕字幕 |
| **④ 双人对话镜支持 Multi-Speaker 一次合成** | `story_voices.py` 严格 1 句 1 次请求（`ben_birthday_ep01` 47 句 + 6 人合唱 = 52 次请求） | 新增“同镜 ≤2 角色连续对话”合并开关：按 3.8 `speech_metadata.speaker` 打包发送，返回后按静音谷精切或整镜对齐 | 角色问答呼应更真实，同时把单集请求数砍掉 30%–45%，远离 Tier 1 的 100 RPD 红线 |
| **⑤ 补齐 `story_voices.py` 的音频 QC 闭环** | `macro_tts.py` 有完整的静音谷/语速/削尾/Whisper CER 质检，但 `story_voices.py` 仅查了振幅 `>0.001` | 把 `macro_tts.qc_line_audio`（语速 1.5–8.5 字/s、尾音削波、可选本地 Whisper CER）复用到 `story_voices.py`，不通过自动换 seed/重试最多 2 次 | 杜绝吞字、尾音截断或英文词漏读混入成片 |
| **⑥ 大合唱改用“多候选抽卡 + 差异化 style”** | [story_voices.py:138-165](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_voices.py#L138-L165) 用 6 个角色同一句 style 拼合唱，靠 `pyrubberband` 强拉伸对齐 | 为合唱各声部加细微角色个性 `style`（如一个稍活泼、一个憨厚）并加 `<short pause>` 统一起拍锚点，减少 `time_stretch` 畸变 | 合唱听感更像真实小朋友齐声欢呼，无电子拉伸伪影 |

**双说话人 Interactions API 标准载荷示例（`gemini-3.8-flash-tts`）** `[官方确认]`：
```python
interaction = client.interactions.create(
    model="gemini-3.8-flash-tts",
    api_version="v1beta",
    input=[{
        "type": "user_input",
        "content": [
            {
                "type": "text",
                "text": "本！<short pause> 快看我们折的小风车！",
                "annotations": [{"type": "speech_metadata", "speaker": "mouse_a", "style": "playful, excited 4-year-old girl, bright soft voice, never shrill"}]
            },
            {
                "type": "text",
                "text": "<laugh> 哇，真好看！<short pause> 怎么不动呀？",
                "annotations": [{"type": "speech_metadata", "speaker": "ben", "style": "warm curious 5-year-old boy, cheerful and gentle Mandarin"}]
            }
        ]
    }],
    response_modalities=["audio"],
    response_format={"type": "audio", "mime_type": "audio/wav", "sample_rate": 24000},
    generation_config={
        "speech_config": [
            {"speaker": "mouse_a", "voice": "voice_mouse_a_xxx"},
            {"speaker": "ben", "voice": "voice_ben_xxx"}
        ]
    }
)
```

---

## 3. 音乐生成：Lyria API vs Flow Music vs 本地合成

### 3.1 Lyria 模型家族现状（含重大关停预警）

| 模型 / 入口 | 状态（2026-12-10） | 时长与音质 | 价格 / 额度 | 适用场景 |
|---|---|---|---|---|
| **`lyria-3.5`（Gemini API）** | **在役・旗舰** `[官方确认]` | **最长约 3 分钟**（自然语言控制如 `60-second`、`2-minute`），支持主歌/副歌/桥段结构；**44.1 kHz 立体声 MP3** + 歌词文本 | **`$0.08 / 首`**（Paid Tier） `[官方确认]` | **单集原创分幕 BGM、主题曲、儿童儿歌的自动化批量生成** |
| **`lyria-3-clip-preview`（Gemini API）** | **在役・片段版** `[官方确认]` | **固定 30 秒**；44.1 kHz 立体声 MP3 + 结构文本 | **`$0.04 / 首`**（Paid Tier） `[官方确认]` | 极短启蒙闪卡循环底乐、快速风格试音（当前 `series_assets.py` 已用） |
| **`lyria-realtime-exp`（Live Music API）** | **已弃用，2026-12-15 关停！** `[官方确认]` | 实时 WebSocket 流式 | 无活跃商用定价 | **严禁接入任何新管线** |
| **Google Flow Music**（Google Labs Web 端，源自 ProducerAI） | **在役・交互式创作台** `[官方确认]` | 底层同为 **Lyria 3.5**（最长 ~3 分钟）；独有 **AI Producer 对话局部改轨、Replace/Extend/Cover、人声/鼓/器乐分轨（Stems）** | Ultra 订阅含高额 Flow Music 积分（社区实测最高 30,000+ 点/月） `[社区实测]` | **系列常驻 OP/ED 主题曲、重点主打儿歌的人工精修与分轨混音** |
| **Flow 视频内原生音频（`flow.google.com`）** | **在役** `[官方确认][项目实测]` | Omni 1.2 Flash 随视频输出同步音轨（仅限单镜 3–15s 拟音/环境音/对白，**非独立 BGM 生成器**） | 含在视频积分内 | 仅可提取镜头自然拟音/环境音（Foley），**不可替代全片统一配乐** |

### 3.2 风格控制、商用条款与水印（SynthID / C2PA）

1. **儿童动画纯音乐 BGM 最佳实践提示结构** `[官方确认][推测]`：
   - 官方推荐 6 段式结构：`[体裁/风格] + [情绪氛围] + [核心器乐] + [速度 BPM] + [时长与段落结构] + [纯音乐约束]`。
   - **必须前置声明 `"Instrumental only, no vocals, no singing"`**，防止 Lyria 自动填词抢占中文旁白频段；并显式限制高频尖锐打击乐，保护幼儿听力与留出人声中频（300Hz–3kHz）空间：
   > **示例（《小挖掘机本》第 1 幕清晨暖场）**：
   > `"Instrumental only, no vocals. Warm preschool storybook soundtrack, gentle and cozy morning mood. Acoustic nylon-string guitar arpeggios, soft wooden marimba, light celesta sparkles and warm solo flute melody. Steady relaxed tempo at 84 BPM. 75-second piece with a soft 4-bar intro, playful main theme, and gentle resolving outro. Clean acoustic mix, no harsh percussion, plenty of midrange space for narration."`
   - **多模态以图生乐**：`lyria-3.5` 与 `lyria-3-clip-preview` 均支持**传入 1 张关键帧图片 + 文本提示** `[官方确认]`，可直接把该幕的主色调关键帧喂给 API，让音乐情绪与画面色彩高度契合。
2. **商用条款与版权边界** `[官方确认][社区实测]`：
   - **Gemini API 付费档**：受《Gemini API Additional Terms》约束，Google **不主张生成输出的所有权**，数据**不用于模型训练**，允许在遵守内容政策下用于商业视频配乐与分发；所有输出均嵌入不可听 **SynthID 音频水印** 与 **C2PA 溯源元数据**。
   - **Flow Music（Google Labs）**：同样不主张版权且允许创作分发，但属于 Google Labs 实验条款，**存在人工抽样审阅提示/音频以改进模型的条款**，且无官方 API 自动化。
   - **合规提醒**：无论 API 还是 Flow Music，均应避免提示词中出现特定在世作曲家/版权动画名（如“像宫崎骏/久石让风格”），改用纯器乐与情绪描写；若未来上架 YouTube/商业平台，SynthID 不会导致版权下架，但需按平台规则如实勾选“含 AI 辅助合成音频”。

### 3.3 针对 `paoma-dub` 的音乐选型取舍

| 音乐资产类型 | 推荐方案 | 理由与落地动作 |
|---|---|---|
| **系列片头曲 / 片尾曲 / 标志主题旋律**（全季复用） | **Flow Music（Web 交互精修）** | 动用 Ultra 会员权益，用 AI Producer 对话把旋律打磨到满意，直接导出 **分轨（Stems）**，混音时把主旋律轨在旁白说话时多压 3 dB，质感远超单轨压限。 |
| **每集分幕原创配乐**（如 3 幕或 5 幕不同情绪） | **Gemini API `lyria-3.5`**（替代 `story_audio.py` 正弦波合成 + 升级 `series_assets.py` 的 30s 循环） | 每首仅 **`$0.08`**，每幕抽 2–3 版择优（整集 5 幕抽 10 首仅 **`$0.80`**），全自动化写入管线；**用真实器乐编制彻底淘汰 `story_audio.py` 的正弦波 MIDI 声**，只保留原代码里极优秀的 `compute_ducking_gain` (-12 dB 闪避) 与 `-16 LUFS` 母带限幅！ |
| **单镜拟音 / 点缀音效**（铃铛/风声/喇叭） | 保留 `story_audio.py` / `series_audio.py` 本地拟音 + Flow 视频原生环境音抽取 / Colab Foley | 毫秒级卡点音效仍由本地 DSP 或视频同步拟音负责，Lyria 专注旋律与氛围层。 |

---

## 4. 视觉 QA：用 Gemini 4 多模态自动审片

### 4.1 为什么这是 $100 预算中“投入产出比最高”的环节？

在 `gflow-cli-next` 的真实制片流程中（见 [REVIEW2_paid_path.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/REVIEW2_paid_path.md) 与 [R3_models.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R3_models.md)），**Flow 付费视频一旦抽错一镜就要白扣 18–45 积分**（如轮子变履带、田鼠长出人手、红桶变礼物盒、多出路人角色）。用 Gemini 4 在 **关键帧出图后、提交付费视频前** 设一道自动化视觉质检闸门，并在 **视频出片后** 逐镜复核，每镜仅花 `$0.02–$0.04`，却能把 80%+ 的废片挡在人工肉眼审片和付费重试之前 `[推测]`。

### 4.2 模型选型与多模态 Token 经济学（Gemini 4）

| 模型 | 同步标准价（输入 / 输出含思考） | 隐式缓存读（95% off） | Flex / Batch（50% off） | 视觉 QA 推荐分工 |
|---|---|---|---|---|
| **`gemini-4-carbon`** | `$4.00 / $20.00` per 1M `[官方确认]` | `$0.50` per 1M（标准比例） | 半价 | 疑难多角色镜头终审、整片剪辑连贯性复核 |
| **`gemini-4-neon`**（**主力首选**） | `$3.00 / $15.00` per 1M `[官方确认]` | **`$0.15` per 1M** `[官方确认]` | `$1.50 / $7.50` `[官方确认]` | **逐镜关键帧 QA + 逐镜视频 QA 主力**（细节敏锐且缓存极省） |
| **`gemini-4-hydrogen`** | `$1.50 / $7.50` per 1M `[官方确认]` | **`$0.075` per 1M** `[官方确认]` | 半价 | 空镜/草稿 360p/Veo LP 批量初筛 |

> **关键降本机制（Gemini 4 两大官方特性）** `[官方确认]`：
> 1. **隐式前缀缓存（95% 折扣，阈值 ≥ 4,096 tokens）**：把整部动画的 **角色三视图/标准参考图 + 风格圣经 + `continuity_rules` + 道具卡** 固定放在请求最前面作为**不可变前缀**（约 10,200 tokens）。同集第 2 镜到第 28 镜自动命中缓存，前缀输入成本从 `$0.0306` 直降至 **`$0.0015 / 镜`**！
> 2. **逐项 `media_resolution` 精准控费**：
>    - **图像**：`low` = 258/280 tokens，`medium` = 560 tokens，**`high` = 1,120 tokens**（审关键帧推荐 `high`，保证看清车轮数、爪子指节、文字乱码）；
>    - **视频（静态默认 1 FPS）**：`low` = 66 tokens/帧（~100 tokens/s），**`medium`/`high` = 258 tokens/帧（~300 tokens/s 含音频）**；快速机械交互镜可手动抽帧 2 FPS（~550 tokens/s），普通慢节奏儿童动画 1 FPS `high` 即可。

### 4.3 自动审片系统提示词模板（可直接落地）

```text
你是资深 2D/3D 学龄前儿童动画视觉质检总监（QA Supervisor）。
你已收到【系列标准参考图与连续性铁律】（前文固定前缀）。现在请对照【本镜分镜规格 JSON】严格审查最后附带的【待检关键帧 / 待检视频】。

【审查铁律】
1. 绝不放水、绝不脑补：只依据画面真实像素作答；不确定时如实降分并标出具体画面位置/时间戳（如 t=3.2s）。
2. 逐项核查 6 大维度（各 1–5 分，5=完美可直接交付，4=轻微瑕疵可接受，3=明显问题需局部修补 fix，1–2=严重穿帮必须重抽 reject）：
   - character_consistency（角色一致性）：外形、配色、轮子数量/形态（绝不变履带）、动物爪子（绝不变人手）、安全帽/表情是否严格吻合参考图与 invariants。
   - prop_and_count（道具与数量精确度）：逐个清点画面中角色数与道具数（如恰好 2 只田鼠、恰好 1 只倒扣红沙桶、绝无多出背景车或重复道具），形态不得畸变（如红桶变礼物盒）。
   - style_and_palette（画风与光影）：媒介质感（彩铅水彩/3D 材质）、线条色、暖奶油纸底与光照方向是否与风格圣经一致，有无突兀白边/发白褪色/写实或 3D 串风。
   - composition_and_axis（构图与 180° 轴线）：站位、朝向、相对比例、镜头景别是否匹配分镜描述。
   - artifacts_and_text（伪影与杂字）：有无多肢体、画面撕裂、莫名文字/字母/数字/水印；若为合成图，检查是否有漂浮贴纸感（缺接地阴影）。
   - motion_and_lip_sync（仅视频填，关键帧置 null）：动作是否物理合理、有无跳切（jump cut）/瞬移/形变；若 `dialogue_policy=dub_later`，检查非说话状态或全程是否乱张嘴。
3. 任意一项硬不变量（hard invariant，如数量错、履带错、人手、乱码文字）触发即强制 `verdict = "reject"` 或 `"fix_in_place"`，不得给 `"approve"`。
4. 若可局部修补（如仅缺阴影、多出一个小杂物、单处颜色偏了），给出可直接喂给 NB3 / Omni edit 的英文 `fix_prompt_en`；若需整镜重抽，给出 `regen_prompt_patch_en`。
5. 严格按给定的 JSON Schema 输出，不要输出任何额外说明文字。
```

### 4.4 结构化 JSON 输出 Schema 草案（适配 `gflow-next` / `paoma-dub`）

```json
{
  "type": "object",
  "required": [
    "shot_id", "stage", "take_id", "overall_score", "verdict",
    "scores", "entity_counts", "defects", "action_plan"
  ],
  "properties": {
    "shot_id": { "type": "string", "description": "如 sh020" },
    "stage": { "type": "string", "enum": ["keyframe", "layer", "video_draft", "video_final", "full_cut"] },
    "take_id": { "type": "string", "description": "如 kf_t01 / vf_t01" },
    "overall_score": { "type": "number", "minimum": 1, "maximum": 5 },
    "verdict": {
      "type": "string",
      "enum": ["approve", "approve_with_minor_note", "fix_in_place", "reject_regen"]
    },
    "scores": {
      "type": "object",
      "required": ["character_consistency", "prop_and_count", "style_and_palette", "composition_and_axis", "artifacts_and_text"],
      "properties": {
        "character_consistency": { "type": "integer", "minimum": 1, "maximum": 5 },
        "prop_and_count": { "type": "integer", "minimum": 1, "maximum": 5 },
        "style_and_palette": { "type": "integer", "minimum": 1, "maximum": 5 },
        "composition_and_axis": { "type": "integer", "minimum": 1, "maximum": 5 },
        "artifacts_and_text": { "type": "integer", "minimum": 1, "maximum": 5 },
        "motion_and_lip_sync": { "type": ["integer", "null"], "minimum": 1, "maximum": 5 }
      }
    },
    "entity_counts": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["entity_id", "expected_count", "observed_count", "match"],
        "properties": {
          "entity_id": { "type": "string" },
          "expected_count": { "type": "integer" },
          "observed_count": { "type": "integer" },
          "match": { "type": "boolean" }
        }
      }
    },
    "defects": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["severity", "category", "location_or_time", "description_zh", "violated_rule"],
        "properties": {
          "severity": { "type": "string", "enum": ["blocker", "major", "minor"] },
          "category": { "type": "string", "enum": ["character", "count", "prop", "style", "axis", "artifact", "text", "motion", "lip_sync"] },
          "location_or_time": { "type": "string", "description": "如 'bottom-left wheel' 或 't=4.0s-5.5s'" },
          "description_zh": { "type": "string" },
          "violated_rule": { "type": "string", "description": "触发的 continuity_rule 或 invariant" }
        }
      }
    },
    "action_plan": {
      "type": "object",
      "required": ["recommended_tool", "fix_prompt_en", "regen_prompt_patch_en", "card_correction_candidate"],
      "properties": {
        "recommended_tool": { "type": "string", "enum": ["none", "flow_nb3_edit", "flow_omni_edit", "nb3_regen", "omni_regen", "manual_review"] },
        "fix_prompt_en": { "type": ["string", "null"] },
        "regen_prompt_patch_en": { "type": ["string", "null"] },
        "card_correction_candidate": {
          "type": ["string", "null"],
          "description": "若为复发性模型缺陷，建议沉淀进 R4 卡片 corrections 的英文正向修正句"
        }
      }
    }
  }
}
```

### 4.5 视觉 QA 单集成本估算（`gemini-4-neon` + 95% 隐式缓存）

假设标准共享前缀（6 张参考图 @ `high` + 卡片/规则 JSON）= **10,200 tokens**；单次审图输出（含 thinking）= **1,200 tokens**；单次审视频输出 = **1,500 tokens** `[官方确认单价][推测用量]`：

| 审片子项 | 单次 Token 构成 | 单次成本（Sync `neon`） | 60s 短集（7 镜，含抽卡） | 5 分钟正片（28 镜，含抽卡） |
|---|---|---|---|---|
| **1. 关键帧逐镜 QA**（每镜平均 2 take） | 前缀缓存 10.2k (`$0.0015`) + 待检图 1.12k + 镜头 JSON 0.4k + 输出 1.2k | **`$0.024 / 张`** | 14 张 = **`$0.34`** | 56 张 = **`$1.34`** |
| **2. 视频逐镜 QA**（每镜 8s @ 1 FPS `high`，1.5× 抽卡） | 前缀缓存 10.2k + 首帧锚点 1.12k + 视频 2.4k + 镜头 JSON 0.4k + 输出 1.5k | **`$0.036 / 条`** | 11 条 = **`$0.40`** | 42 条 = **`$1.51`** |
| **3. 整片成片终审**（拼装后含音频整看，查跨镜跳色/音画同步） | 前缀缓存 10.2k + 全片视频（60s=18k / 300s=90k）+ 输出 2k–3k | `$0.09` / `$0.32` | 1 次 = **`$0.09`** | 1 次 = **`$0.32`** |
| **视觉 QA 合计（同步 `gemini-4-neon`）** | — | — | **`~$0.83 / 集`** | **`~$3.17 / 集`** |
| **若切 Flex / Batch（50% off）** | 延迟 1–15 分钟，适合非紧急成批审片 | — | **`~$0.42 / 集`** | **`~$1.59 / 集`** |
| **若全升 `gemini-4-carbon`** | 极致深度审片 | — | **`~$1.15 / 集`** | **`~$4.30 / 集`** |

---

## 5. 脚本与分镜：用 Gemini 4 Pro 级模型生成和打磨 `production.json`

### 5.1 模型分工策略

- **初稿结构 + 复杂分镜编排 + 连续性硬校验**：用 **`gemini-4-carbon`**（`$4/$20`，推理最深，最擅长遵守 180° 轴线、道具数量守恒、每镜 3–10s 时长拆分、不把禁用词写进英文 prompt）。
- **多轮台词童趣润色 + JSON 字段局部修订**：用 **`gemini-4-neon`**（`$3/$15`，速度更快、隐式缓存读仅 `$0.15/1M`），通过 Interactions API 的 **`previous_interaction_id`** 承接上下文，避免每轮重复付费传整套卡片库 `[官方确认]`。

### 5.2 结合卡片库（`R4_cards.schema.json`）的四阶段最佳提示结构

切忌“一句话让模型直接吐出 800 行 `production.json`”——一次生成极易在后半集遗忘卡片约束、超 10s 视频翻倍计费线、或写出互相冲突的道具位置。推荐拆成 **4 阶段流水线（同一前缀共享 95% 隐式缓存）**：

```mermaid
flowchart LR
    P["共享只读前缀 (95% 缓存)<br/>style_bible + characters + sets + props + corrections"] --> S1["Stage 1: 导演分幕大纲<br/>(gemini-4-carbon, thinking=high)<br/>确定 3–5 幕节奏、时长分配、角色出场表"]
    S1 --> S2["Stage 2: 结构化分镜 JSON<br/>(gemini-4-carbon, response_format=Schema)<br/>逐镜输出 entities/setup/beats/motion/lines"]
    S2 --> S3["Stage 3: 规则与成本自检<br/>(本地 gflow-next lint + gemini-4-neon 修订)<br/>修禁用词/超 10s 镜头/轴线/语速字数"]
    S3 --> S4["Stage 4: 绘本台词与配音标注精修<br/>(gemini-4-neon)<br/>精雕 2–5 岁童趣语感 + tts_text 表演标签"]
```

**四个必须写死在 System Prompt 中的硬约束**：
1. **卡片引用即真源（Canonical Copy Rule）**：所有角色/场景/道具 ID 必须严格来自前缀卡片库的键名；严禁编造卡片外的路人角色；所有身体部位必须使用卡片 `part_lexicon`（如 Ben 的铲斗必须写 `grey digger scoop`，禁用 `bucket` 以免和红桶 `red pail` 冲突，对应 [R4_cards.schema.json:86-90](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R4_cards.schema.json#L86-L90)）。
2. **Flow 成本感知路由约束**：
   - 普通有角色动作镜控制在 **6–10 秒**（Omni 1.2 Flash 720p 超过 10s 后 11–15s 单价从 3 点/秒翻倍到 6 点/秒，见 [SYNTHESIS.md:6](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md#L6)）；
   - 静态/微动建立空镜控制在 **4/6/8 秒**，显式标记 `"model": "veo-lite"` 与 `"keyframe.mode": "reuse"`（复用既有空景底板）。
3. **台词时长与语速硬绑定**：中文台词按 **3.2–4.0 字/秒** 控制，且单镜所有台词总字数 `÷ 3.5 + 停顿(0.8–1.5s) ≤ shot.duration - 0.8s`，防止后期配音塞不进画面或被迫加速毁音质。同时为每句输出双字段：`text`（屏幕纯净字幕）与 `tts_text`（带 `<short pause>`/`<breath>`/`<laugh>` 的 3.8 TTS 表演稿）+ `delivery`（中文/英文情绪基调）。
4. **连续性与首尾帧衔接声明**：每个镜头显式给出 `beats`（2–3 秒一拍的精确动作节拍）与 `props_in_frame` / `props_offscreen`，并在跨镜衔接处标注是否需 `end_frame`（`i2v_fl` 首尾帧模式）。

### 5.3 单集脚本/分镜 API 成本估算

| 集型 | Token 消耗估算（含多轮修改与 thinking） | 成本（`carbon` 初稿 + `neon` 润色） |
|---|---|---|
| **60 秒短集（7 镜）** | 缓存卡库前缀 12k + 3 轮输出合计 ~18k tokens | **`~$0.45 – $0.60 / 集`** |
| **5 分钟正片（28 镜）** | 缓存卡库前缀 15k + 4 轮输出合计 ~50k tokens | **`~$1.30 – $1.80 / 集`** |

---

## 6. 图像 / 视频 API vs Google Flow：差异能力与花钱边界

结合 [SYNTHESIS.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md)（R2 在线实测）与 [A2_flow_features.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/A2_flow_features.md) 实测修正：**Flow 内 NB3 现已可直接出真透明 RGBA PNG（0 积分）**，因此透明单图不再是走 API 的唯一理由。下面精准对比 API 相对 Flow 的**真实增量能力**：

### 6.1 图像：`gemini-nano-banana-3` API vs Flow 内 NB3

| 维度 | Flow 内 Nano Banana 3（Ultra 账号） | Gemini API `gemini-nano-banana-3` | 差异价值与建议 |
|---|---|---|---|
| **费用** | **0 积分**（走账号每日配额） `[项目实测]` | 1K `$0.0336` / 2K `$0.0504` / **4K `$0.113`** / **8K `$0.3402`**；**Batch API 50% off** `[官方确认]` | 常规 1K/2K 关键帧优先留 Flow 白嫖；定向增强走 API 极便宜 |
| **原生透明 RGBA** | ✅ 已支持 0 积分（`SYNTHESIS.md` 实测） `[项目实测]` | ✅ `generationConfig.background="transparent"` `[官方确认]` | 单张常规角色/道具可留 Flow；**`paoma-dub/series_assets.py` 自动化车车绘本应切 NB3 API 扔掉 NB2.1 白底抠图** |
| **4K / 8K 分辨率** | ❌ 仅 1K / 2K `[项目实测]` | ✅ **原生/直出 4K 与 8K** `[官方确认]` | **值得花 API**：系列复用空景总底板（4K 可裁切多个中景/近景机位零失真）、绘本印刷/大屏海报（4K Batch 仅 `$0.0567`） |
| **3–6 层自动图层分解** | ⚠️ Flow Tools `Image Extract` 需手工点击、报价未知、无 CLI `[项目实测]` | ✅ **纯 API 自动化拆 3–6 层**（含隐藏背景补全 + 像素对齐前景层；按输出图层数计费） `[官方确认]` | **值得花 API**：把已有完美全员图反向拆成“干净空景板 + 独立透明角色/道具层”，供全季复用 |
| **可编辑分层 SVG** | ⚠️ Flow Tools `SVG Editor` 仅手工交互 | ✅ `task: "svg_layering"` 导出带实时 `<text>` 节点的 SVG `[官方确认]` | **值得花 API**：片头/片尾/双语闪卡标题模板，改集数/改中文标题直接改 SVG `<text>` 零重绘 |
| **确定性（`seed`）与批处理** | ❌ 无 `seed`；仅单提示 x1–x4；16:9+refs 弹有头 Chrome（90–400s）且有**“异常活动”风控冷却风险** `[项目实测]` | ✅ 支持 `seed`、全无头并行 + **Batch 50% off**、**零 Flow 风控** `[官方确认]` | **值得花 API**：CI 无人值守批产、Flow 触发风控退避时的热备通道 |

### 6.2 视频：`gemini-omni-1.2-flash` / Veo API vs Flow 内视频

| 维度 | Flow 内（Ultra 会员） | Gemini API（`gemini-omni-1.2-flash`） | 结论 |
|---|---|---|---|
| **可用型号** | Omni 1.2 Flash（3–15s）+ Veo 3.1 Lite（5 点/条）+ **Veo 3.1 Lite LP（0 点）** `[项目实测]` | `gemini-omni-1.2-flash`（3–15s，支持多轮 edit/extend/6 参考图）；**独立 Veo 3.1 预览接口已从 Gemini API 退市** `[官方确认]` | Flow 独有 0 积分 Veo Lite LP 草稿档 |
| **单价对比（8s 720p）** | Omni: 24 积分（Ultra 月配 10k–25k 积分，折算极低）；Veo Lite: 5 积分；**1080p 超分 0 积分** `[项目实测]` | **720p `~$0.070/s`**（8s = `$0.56`）；**1080p `~$0.104/s`**（8s = `$0.83`）；**4K `~$0.209/s`**（8s = **`$1.67`**） `[官方确认]` | **一集 5 分钟正片若走 API（含 1.5× 抽卡）要花 `$28–$42`，严重挤占月度 $100 额度** |
| **API 相对 Flow 额外能力** | Flow 4K 超分每镜 ~50 点，有风控冷却、无 Batch/seed | 支持 `seed` 控制、Batch 队列、直接 4K 输出、无浏览器风控 `[官方确认]` | **常规镜头坚决走 Flow**；仅在极窄场景偶发启用 API |

> **视频 API 仅有的 3 个允许动用场景（白名单）** `[推测]`：
> 1. **系列标志性 4K 主片头/片尾（每季仅做 1 次，复用全年）**：8s 4K 仅 `$1.67`（抽 2–3 次 ≈ `$5`），换来全季原生 4K 门面。
> 2. **Flow 账号触发风控冷却且急需当日交片时的少量救急镜**（如 1–3 镜 720p，花费 `$1.5–$2.5`）。
> 3. **全自动无人值守夜间批产的极短 3–6 秒模板镜**（如 360p/720p 动效小插片）。

---

## 7. API 用量预算表（月度 ≤ $100，追求最高质量）

> **计价基准**：为防止跨年预算失真，以下 TTS 单价**直接按 2027-01-01 涨价后的标准价**（`$0.028/分`，2026-12 期间实际再省一半），其余均按 **2026-12 官方最新同步标准价**（开启 Flex/Batch 50% 折扣后实际花费还能再降 30%–45%）`[官方确认单价][推测用量]`。

### 7.1 单集全链路成本明细（60 秒短集 vs 5 分钟正片）

| 优先级 | 环节 | 推荐模型与配置 | 60 秒短集（~7 镜）单集花费 | 5 分钟正片（~28 镜）单集花费 | 质量回报评级 |
|---|---|---|---|---|---|
| **P0（必配）** | **1. 全角色配音 + 音色固化** | `gemini-3.8-flash-tts` 全量（+ `voices.create` 固化音色；含 1.5× 抽卡与合唱） | **`$0.03`**（~1 min 合成量） | **`$0.14`**（~5 min 合成量） | ★★★★★（极低成本，决定 50% 观感） |
| **P0（必配）** | **2. 脚本与分镜生成/打磨** | `gemini-4-carbon`（大纲+分镜 JSON）+ `gemini-4-neon`（润色+Lint 修复，95% 缓存） | **`$0.50`** | **`$1.50`** | ★★★★★（源头消灭逻辑/轴线/超长镜） |
| **P0（必配）** | **3. 多模态自动视觉 QA** | `gemini-4-neon`（95% 前缀缓存；关键帧 2× + 视频 1.5× + 成片终审；Flex 可半价） | **`$0.83`**（Flex `$0.42`） | **`$3.17`**（Flex `$1.59`） | ★★★★★（替 Flow 省大量废片积分+保品质） |
| **P0（必配）** | **4. 分幕原创纯音乐 BGM** | `lyria-3.5`（`$0.08/首`，每幕抽 2–3 版择优；OP/ED 另用 Flow Music 精修） | **`$0.32`**（4 首择优） | **`$0.88`**（11 首择优） | ★★★★★（彻底取代机械感正弦波配乐） |
| **P1（定向高价值）** | **5. NB3 API 图像增强** | `gemini-nano-banana-3`（仅做 4K 主底板 / 3–6 层分解 / 分层 SVG 标题 / 闪卡透明车；常规关键帧留 Flow 0 点） | **`$0.40`**（~3–5 张 2K/4K/SVG） | **`$1.40`**（~12–16 张分层/4K/SVG） | ★★★★☆（解 Flow 4K/拆层/SVG/风控短板） |
| **P2（按需低频）** | **6. 音频转写与精校** | `gemini-3.5-transcribe`（仅外片译制或对齐校准用；原创故事已有精准文本） | `$0.00`（原创） | `$0.05`（译制/复核） | ★★★☆☆（已有本地 `mlx_whisper` 兜底） |
| **P3（严控/默认关闭）** | **7. 视频生成 API** | `gemini-omni-1.2-flash`（**默认走 Flow Ultra 积分**；仅用于单季 4K 片头或风控救急） | **`$0.00`** | **`$0.00`** | ★☆☆☆☆（性价比远逊 Flow Ultra） |
| — | **单集小计（同步高配）** | — | **`$2.08 / 集`** | **`$7.09 / 集`** | — |
| — | **含 20% 重抽/返工安全垫** | — | **`~$2.50 / 集`** | **`~$8.50 / 集`** | — |
| — | **若 QA/脚本/NB3 走 Flex/Batch** | 延迟几分钟换 50% 折扣 | **`~$1.50 / 集`** | **`~$4.80 / 集`** | — |

### 7.2 月度 $100 预算分配方案（按产能场景推荐）

| 月度产能档位 | 月度内容产出 | 固定制片花费 | 机动/提质预算池（总计凑齐 ≤$100） | 月总花费 |
|---|---|---|---|---|
| **方案 A：精品长片档（推荐主力）** | **10 集 5 分钟旗舰正片**（全同步最高质量，无等待） | `10 × $8.50 = $85.00` | **`$15.00`**：用于新角色 `voices.create` 调试、4K/8K 绘本印刷级主底板、全季 4K 片头（Omni 4K 3 次抽卡 ~$5）、重点镜 `gemini-4-carbon` 终审 | **`$100.00`** |
| **方案 B：长短结合矩阵档** | **4 集 5 分钟正片 + 20 集 60 秒小红书短集** | `4 × $8.50 ($34) + 20 × $2.50 ($50) = $84.00` | **`$16.00`**：用于 3:4 双语闪卡系列（升级 NB3 透明生图 ~150 张 1K Batch 仅 `$2.5`）+ 季度主题资产库升级 | **`$100.00`** |
| **方案 C：高产批处理档** | **18 集 5 分钟正片**（QA / 脚本 / NB3 启用 Flex/Batch 50% off，TTS/Lyria 实时） | `18 × $4.80 = $86.40` | **`$13.60`**：用于疑难镜头同步加审、突发返工与新 IP 实验 | **`$100.00`** |

### 7.3 立即执行的前 5 项落地动作（按收益排序）

1. **升级 `paoma-dub/story_voices.py`**：接入 `client.voices.create(type="prompted", store=True)` 固化《小挖掘机本》全员 9 角色 `voice_...` ID；全角色锁定 `gemini-3.8-flash-tts`；支持 `tts_text` 内联标签与双人对话合并；接入 `qc_line_audio` 质检。
2. **立即升级配乐引擎**：确保全代码库**绝不碰即将于 2026-12-15 关停的 `lyria-realtime-exp`**；将 [series_assets.py:36](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/series_assets.py#L36) 从 `lyria-3-clip-preview` 升级至 `lyria-3.5`，并为 `story_audio.py` 增加 `lyria-3.5` 分幕真实器乐轨入口（保留现有闪避与 `-16 LUFS` 母带链）。
3. **在 `gflow-cli-next` 新增 `qa` 审片命令**：按 §4.3–§4.4 接入 `gemini-4-neon`（强制前置不可变卡库+参考图以吃满 95% 隐式缓存），卡在 `draft` 关键帧完成与 `final` 视频完成两道关口。
4. **建立 `production.json` 生成/打磨脚本**：用 `gemini-4-carbon` + `gemini-4-neon`（`previous_interaction_id`）结合 `R4_cards.schema.json` 与 `gflow-next lint` 闭环自动迭代分镜。
5. **升级 `series_assets.py` 生图并开放 NB3 API 拆层/4K 通道**：将 [series_assets.py:35](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/series_assets.py#L35) 从 `gemini-nano-banana-2.1` + 白底抠图升级为 `gemini-nano-banana-3` + `background="transparent"`，并仅在 4K 底板/图层分解/SVG 标题场景启用 NB3 API。

---

## 8. 参考来源与核查索引

### 官方文档与公告 `[官方确认]`
1. **Gemini API 模型总览**：`https://ai.google.dev/gemini-api/docs/models`（核实 Gemini 4 Carbon/Neon/Hydrogen、Gemini 3.8 Flash / Flash-Lite TTS、Nano Banana 3、Omni 1.2 Flash 在役阵容）
2. **Gemini API 官方定价页**：`https://ai.google.dev/gemini-api/docs/pricing`（核实 Gemini 4 定价、Gemini 3.8 TTS 2026-12-31 促销期与 2027-01-01 调价、25 audio tokens/s、Lyria 3.5 `$0.08` / Clip `$0.04`、NB3 1K–8K 定价、Omni 1.2 `$12/1M` 视频输出、Batch & Flex 50% 折扣）
3. **Gemini API 语音生成（TTS / Voice Design / Replication）**：`https://ai.google.dev/gemini-api/docs/speech-generation`（核实 `speech_metadata`、双说话人上限、内联标签、`voices.create`、200 持久化音色/1 年留存）
4. **Gemini API Interactions 接口文档**：`https://ai.google.dev/gemini-api/docs/interactions`（核实 `client.interactions.create`、`previous_interaction_id`、Lyria / TTS / 多模态统一调用方式）
5. **Gemini API 媒体分辨率与上下文缓存**：`https://ai.google.dev/gemini-api/docs/caching` & `https://ai.google.dev/gemini-api/docs/video`（核实隐式缓存 95% 折扣/4,096 token 阈值、`media_resolution` 图像 258/560/1,120 tokens 与视频 1 FPS 66/258 tokens/帧）
6. **Nano Banana 3 官方发布博客（2026-12-08）**：`https://blog.google/innovation-and-ai/models-and-research/gemini-models/nano-banana-3/`（核实 RGBA 透明背景、3–6 层分解、可编辑 SVG、14 参考图、`thinking_level`、8K 输出）
7. **Gemini API 速率限制控制台与服务条款**：`https://aistudio.google.com/rate-limit` & `https://ai.google.dev/gemini-api/terms`（核实 Paid Tier 数据不用于训练、输出所有权与 SynthID/C2PA 要求）
8. **Lyria 3.5 & Google Flow Music（Google Labs）**：`https://labs.google` & `https://blog.google`（核实 `lyria-realtime-exp` 2026-12-15 关停、`lyria-3.5` 与 Flow Music AI Producer / 分轨 / SynthID）

### 本地项目实测与代码证据 `[项目实测]`
9. `paoma-dub` 源码：[schema.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/schema.py)、[story_voices.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_voices.py)、[macro_tts.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/macro_tts.py)、[direct_script.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/direct_script.py)、[series_assets.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/series_assets.py)、[story_audio.py](file:///Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_audio.py)、[paoma_kids_cast.json](file:///Volumes/1TB/个人项目/paoma-dub/config/paoma_kids_cast.json)、[ben-s01e03/production.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/production.json)、[ben_birthday_ep01/production.json](file:///Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/production.json)
10. `gflow-cli-next` 研究基线：[SYNTHESIS.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/SYNTHESIS.md)、[R3_models.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R3_models.md)、[A2_flow_features.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/A2_flow_features.md)、[R4_cards.schema.json](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/R4_cards.schema.json)、[REVIEW2_paid_path.md](file:///Volumes/1TB/个人项目/gflow-cli-next/next/research/REVIEW2_paid_path.md)
