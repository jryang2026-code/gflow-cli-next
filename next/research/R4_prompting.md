# R4 · 提示词工程：审计、最佳实践与「提示词编译器」规范

日期 2026-12-10 ｜ 作者：R4 研究子代理 ｜ 范围：只读审计 + 文献研究。没有打开 Flow、没有运行 gflow、没有改 `src/`，所以本文所有新提示词都**未经实测**，第 7 节列了上线前要跑的试验。

配套文件（同目录）：
- `R4_cards.schema.json`：角色卡、场景卡、道具卡、镜头卡的 JSON Schema 草案
- `R4_cards.example.json`：用本、田鼠、红桶、生日场地和 s18 填写的示例
- `R4_templates/`：10 个模板加 `lint_rules.yaml`，`README.md` 给出各模板的长度目标

> 先更正前提：《小挖掘机本》的风格圣经是 **2D 彩铅加水彩绘本**（`style_bible.look`，负面词里还写了 "strictly 2D … no 3D render"），不是 3D。只有 paoma-dub 的 `flow_clips.py` 预设是 3D 定格风（clay/felt）。另外 `brushing_car_wash_ep01` **没有 production.json**，目录里只有配音用的 `episode.json` 和一张 `work/refs/carwash_set_ref.png`，所以那一集没有提示词可审，只能从 `flow_clips.py` 的预设推断当时的拼法。

---

## 0. 结论速览

1. **当前问题主要出在拼装方式，模型本身不是主因。** 关键帧提示词的拼法是 `kf.prompt + ". " + look + ". " + negative`，视频提示词是 `motion + 固定后缀`。拼装过程中，以下信息都**没有**进入提示词：分镜里的景别和机位（`camera` 字段是中文，从未使用）、参考图各自的角色、道具数量、角色不变量、时间分段。
2. **红桶出两个、像礼物盒，可以追溯到三个具体原因：**
   - 词汇冲突。"bucket" 在 s08、s10、s12、s14、s27 里指本的铲斗，在 s17、s18、s21 里指场景里的大红桶。
   - 视频提示词把静止道具写成移动或注视的目标。s17 写了 "drives toward the big red bucket"，s18 写了 "looking at the big red bucket"，两条的 take1 都多出一个红桶。
   - 道具从来没有写数量、位置、尺寸锚和"它是桶不是盒子"的区分特征。另外，production.json 写的是"绿蝴蝶结"，定稿图里其实是**黄绿条纹丝带**。
3. **角色漂移**（s09 轮子变履带并出现跳切、s12 方向翻转）有两个原因：视频提示词里没有角色不变量；Omni 也没有被要求 "one continuous shot"（Omni 官方指南给出的防跳切写法）。
4. **方案是加一层「提示词编译器」。** 从结构化的卡片（角色、场景、道具、镜头）编译出各模型专用的提示词。核心规则有五条：固定描述短语逐字复用；参考图逐张写明用途；道具写清"数量、位置、尺寸、区分特征"；视频按 `[0-3s]` 时间分段并写明镜头运动；否定只用名词短语，放在末尾。规则配有 `lint_rules.yaml` 自动打分，有 error 级问题就不允许提交。
5. **Omni 和 Veo 要分开写。** Omni 官方说它"不需要像 Veo 那样事无巨细"，以结果描述为主，时间码格式是 `[0-5s]`，`<IMAGE_REF_0>` 这类标签已经弃用。Veo 要更直白：公式是 *Cinematography + Subject + Action + Context + Style*，时间码格式是 `[00:00-00:02]`，用 `SFX:` 和 `Ambient noise:` 标注声音，每个时间段都要重复连续性描述。

---

## 1. 审计：现有提示词拼装的问题（逐条举例）

### 1.1 paoma-dub 本集脚本（`work/keyframes/run_batch.py`、`work/clips/shoot.py`）

| # | 问题 | 证据 / 例子 | 后果 |
|---|---|---|---|
| A1 | **拼接产生 `..`** | `f"{kf['prompt']}. {sb['look']}. {sb['negative']}"`，而 22/22 条 kf.prompt 本身都以句号结尾，例如 s07 拼出了 "…words on the map.. Warm hand-drawn…"（见 `prompts_used.json`） | 小问题，但说明没有规范化这一步 |
| A2 | **参考图没有标注用途** | 22 条 i2i 提示词里，没有一条写 "Image 1 is…"。最多写一句 "exactly as in the character reference"（s02、s05）或 "Same scene as the reference"（s08、s21、s22），可当时同时传了 2–3 张图 | 模型不知道哪张图管角色、哪张管场景。Google 的 NB 指南明确要求 "Label reference images by role, and what not to copy" |
| A3 | **参考图顺序不固定** | s02 是 `[scene, ben]`，s04 是 `[ben, scene]`，s09 是 `[karla, ben, scene]`，s24 是 `[scene_21, ben]` | 没有标注，顺序又随意，结果更难复现 |
| A4 | **"bucket" 一词两义** | 本的铲斗：s08 "riding happily inside his digger bucket"、s10、s12、s16、s27。场景道具：s02 "red bucket with green bow on the left"、s17、s21 | 两个实体共用一个名词，容易合并或复制。s21 里卡拉吊起的是 "the big red bucket"，s27 里田鼠又睡在 "his lowered digger bucket" |
| A5 | **静止道具被写成运动或注视的目标** | s17 写 "turns and drives toward the big red bucket with the green bow"，s18 写 "looking at the big red bucket with the green bow"。`clips/report.json` 记录这两条的 take1 都 "duplicated the big red bucket" | 返工 2 次，60 积分。同一种写法在两个镜头里出了同样的错 |
| A6 | **道具没有数量、尺寸锚和区分特征** | 红桶只写了 "big red bucket with a green bow"。从 `refs/scene_25.jpg` 看，它是倒扣的大红沙桶，有银色提手，系着**黄绿条纹**丝带，放在木托盘上，高度大约和本加安全帽一样 | 近景里被画成礼物盒（s20），全景里 nano3 第 2 张也画得像礼物盒（s22）。"green bow" 这个说法本身就和定稿不一致 |
| A7 | **分镜的景别和机位没进提示词** | `shot.camera` 是中文，比如 "中景，本从右侧驶入"，两个脚本都没读这个字段。视频提示词里只有 10/28 条在 motion 中自带了镜头运动词 | 景别靠关键帧图隐含，视频的镜头运动全凭模型发挥 |
| A8 | **镜头运动指令前后矛盾** | 固定后缀里有 "smooth steady camera"，而 s09 的 motion 写的是 "camera tilts down slowly"，s01 和 s25 写的是 "push-in" | 指令冲突。s09 take1 出现了跳切 |
| A9 | **视频提示词没有角色不变量** | 固定后缀只管风格和负面词，没写"本永远四个橡胶轮、一条挖臂" | s09 take1 的轮子变成了履带 |
| A10 | **负面词过多，而且写成了动作** | 视频后缀里有 15 个 "no …"，其中包括 "no duplicated characters" 和 "no talking mouth flaps" | 依据：gflow 的 `failure-modes.md` 实测 "Negations that name an action do not suppress it"；Google 的 NB 和 Veo 指南也都建议先用正面描述 |
| A11 | **视频没有时间分段** | 9–10 s 的镜头只有一句 motion，例如 s20 "eyes widen…, then he breaks into a huge smile and bounces…" | failure-modes 指出：约 1 s 的动作被拉成 8 s 时，模型会在后半段自己编动作 |
| A12 | **motion 和首帧状态矛盾** | s18 的首帧 `scene_25.jpg` 里本已经站在场地中央，motion 却写 "Ben rolls slowly back into the birthday yard" | 模型只能编出一段离场再入场，或者凭空加一段位移 |
| A13 | **没有声音策略** | 配音是后期做的，但提示词里没写 "No dialogue"，只写了 "no talking mouth flaps"。Omni 默认会生成音频（Omni API 文档） | 生成的音轨不可控；嘴部动作也没有统一约定 |
| A14 | **画中画内容没有封闭描述** | s07 的地图、s10 的图纸只写了"画着什么"，没写"只画这些" | s07 地图里多出无关车辆和红桶，s10 的图纸从压路机漂成拖拉机。补一句 "only … , no other vehicles" 后修好了（audit 2.3） |
| A15 | **规则过时** | style_bible 写"同一镜头最多 3 个角色参考"，但 audit 2.4 实测 nano3 一次用 8 张参考图就出对了 7 个角色 | 这条规则不必要地限制了全员镜头 |

### 1.2 paoma-dub `src/paoma_dub/flow_clips.py`（通用 Flow 拍摄管线）

| # | 问题 | 例子 |
|---|---|---|
| B1 | **风格预设与本系列冲突** | `STYLE_PRESETS` 只有 clay、felt、hybrid 三种 3D 定格风，而 `FlowShotSpec.style` 默认是 `"clay"`。本系列如果走这条管线，没有显式设置 `custom` 就会被套上 "polymer clay miniature diorama" 前缀，和 "strictly 2D" 直接矛盾。lint 的 L44 专门查这个 |
| B2 | **拼接方式粗糙** | `apply_style_prompt` 的逻辑是 `". ".join([prefix, prompt, suffix])`：前缀约 330 字，加分镜，再加固定后缀。没有角色、道具、镜头、时间槽位 |
| B3 | **角色只用于 r2v** | i2v 没有身份通道（consistency.md 的 CONSTRAINT），所以角色身份只能先画进首帧，视频提示词里也没有补写文字锚点 |
| B4 | **设定图提示词固定为 cream 底的三分之四侧视** | `"Character turnaround reference sheet of {design_prompt}, centered on clean soft warm cream background…"` 只生成一张三分之四侧视图（名字叫 turnaround 却只有一个角度），背景是奶油色。它和彩铅风格的纸色太接近，后续也无法抠图 |

### 1.3 gflow-cli-next

| # | 问题 | 例子 |
|---|---|---|
| C1 | **`composition.compose_prompt` 的槽位顺序和自家技能文档不一致** | 代码顺序是 action → subject → setting → look → palette → lighting → framing+camera → mood → dialogue → Avoid → suffix；`skills/video-production/SKILL.md` 第 6 步规定的是 `style → setting → geometry → cast → setup → action → dialogue → avoid` |
| C2 | **compose_prompt 没有道具、参考图标注、时间分段和数量的概念** | 多角色时只拼接 `appearance`（"; " 连接），不写总数。`Avoid:` 合并了全局和镜头两份，但没有条数上限 |
| C3 | **`storyboard` 工具与 SKILL 的禁令冲突** | `tools/builtin/storyboard.toml` 要求每格保持 "identical … camera body, film stock"；SKILL 第 6 步却写着 "Never name a film format"（实测会画出胶片齿孔边） |
| C4 | **`creative-director` 会改写固定描述** | 它让 LLM 用 "5-component formula" 重写提示词，这样逐字复用的 canonical descriptor 就被改了措辞。编译器的输出**不能**再经过 tools 改写，或者必须锁住这些片段 |
| C5 | **项目指令卡（Instructions）不能用** | `docs/INSTRUCTIONS.md`：在 flow.google.com 上会以 exit 36 失败。所以风格圣经**必须内联**进每条提示词，不能指望项目级 brief |
| C6 | **参考图上限的数据不一致** | gflow 目录写的是 omni-1.2-flash 7 张；Omni 官方 API 文档写的是"每次最多 6 张，最多 2 个角色、每个角色最多 3 张"。在实测确认之前，编译器按 **6** 卡 |
| C7 | **`banned.py` 会误伤** | 它整词删掉 "photorealistic"。如果有人写 "no photorealistic look"，删完只剩一个悬空的 "no"。所以排除项要写成 "photographic look" |

### 1.4 已经验证有效、应当沉淀进卡片的写法（来自 audit_visual）

- 爪子：`small furry brown field-mouse paws with tiny dark claws, clearly animal paws and not human hands`。s07 的服从度从 2 提到 5。
- 画中画：`must clearly show a blue road roller with ONE very big, smooth, round silver steel roller drum … not a tractor`，s10 修好了。
- 背景礼物盒：`no gift boxes, no presents and no wrapped packages`，s20 修好了。不过 s22 的全景仍然失败，说明光靠否定不够，还要加区分特征和位置锚。

---

## 2. 最佳实践研究（附来源）

可信度：**[官方]** 指 Google 或 OpenAI 的一手文档；**[三方]** 指第三方指南或创作者文章；**[自测]** 指 gflow 仓库或本集 audit 的实测。Flow 帮助中心页面这次没能取到（support.google.com 上没有 Flow 条目，猜测的 URL 返回 404），所以 Flow 的信息来自本地保存的官方更新日志（`audit_visual/research/flow_notes/`）。

### 2.1 Nano Banana（Gemini 图像，含 NB3）

| 要点 | 原话或摘要 | 来源 |
|---|---|---|
| 写成叙事，不堆关键词 | "Write a narrative scene, not keywords: Follow [Subject] + [Action] + [Location/context] + [Composition] + [Style/specs]" | [官方] Cloud 博客 NB 指南（12/9 已更新为 NB3 版） |
| 参考图按角色标注 | "Label reference images by role, and what not to copy"；"Use Image A for the character's pose, Image B for the art style…" | [官方] Cloud 博客；blog.google NB Pro tips |
| 给角色起独立名字 | "assign a distinct name to each character or object in your prompt" | [官方] DeepMind prompt guide |
| 正面描述优先 | "Describe 'empty cobblestone street' rather than 'no cars,' saving negatives for clean exclusions" | [官方] Cloud 博客 |
| 结尾加保持句（keep clause） | "End every edit with a keep clause … Change nothing else."；"Make one change per turn." | [官方] Cloud 博客；AI Studio 文档 |
| 上限 | 14 张参考图；NB3 系列"最多 4 个角色、10 个物体"保持保真 | [官方] AI Studio 文档（这一段是摘要，不是原文） |
| 透明底 | API 设置 `response_format.background="transparent"`；不要写 white/solid background 或 checkerboard；"isolated on a transparent background. No cast shadow."；"Mentioning a floor or plinth competes with transparency." | [官方] AI Studio、Cloud 博客。gflow 和 Flow 有没有这个开关**未知**，见 §3.3 |
| 分步描述复杂场景 | "First, create a background… Then, in the foreground… Finally, place…" | [官方] AI Studio（摘要） |

### 2.2 Gemini Omni Flash 1.2（omni-1.2-flash）

| 要点 | 内容 | 来源 |
|---|---|---|
| 写法比 Veo 宽松 | "you don't have to be as prescriptive with your prompt"，描述想要的结果，细节交给模型 | [官方] DeepMind Omni prompt guide |
| 防跳切 | 要求 "one continuous shot" 或 "oner"；首尾帧示例的结尾是 "One continuous shot, no jump cuts." | [官方] 同上 |
| 时间码 | 示例用 `[0-5s]` 这类时间码块，也可以写 "After 3 seconds, …" | [官方] 同上；AI Studio Omni 文档（摘要） |
| 参考图标签已弃用 | `<FIRST_FRAME>`、`<IMAGE_REF_0>` 等 "deprecated and unsupported in future models"，改用自然语言说明每张输入的作用 | [官方] AI Studio Omni 文档（摘要） |
| 参考图上限 | 每次最多 6 张；最多 2 个角色，每个角色最多 3 张 | [官方] AI Studio Omni 文档 |
| i2v 首帧 | "Depending on your prompt, the model will decide how to use the image." 所以要明说 "use … as the first frame"。官方还建议用高分辨率图并写具体的运动描述 | [官方] 同上；[自测] audit 4.3 发现 i2v 能保住构图，r2v 不能 |
| 时长 | 3–15 s 任意整数；首尾帧只支持 3–10 s | [官方]；[自测] gflow 目录 |
| 负面 | 没有负面参数，排除项写进提示词（例如 "Don't add text"） | [官方] |
| 语言 | 只评估过英语 | [官方] AI Studio Omni 文档（摘要） |
| 音频 | 默认生成，用文字描述声音；不支持音频参考或改配音 | [官方] |
| 1.2 更新 | "better control over jump cuts"，参考遵从度提升 | [官方] Flow 更新日志 2026-11-05 |
| 镜头结构 | "Left alone, the model tells a small story across several shots"，每条只写一个明确时刻 | [三方] Morphic；SceneOS |
| 多参考 | 参考之间冲突时会跳场景、道具形状漂移；一句精确的角色说明比一长串否定更好用 | [三方] Atlas Cloud |

### 2.3 Veo 3.1（Flow 里现在只剩 Veo Lite 和 Lite LP）

| 要点 | 内容 | 来源 |
|---|---|---|
| 公式 | `[Cinematography] + [Subject] + [Action] + [Context] + [Style & Ambiance]` | [官方] Cloud 博客 Veo 3.1 指南 |
| 时间码 | `[00:00-00:02] Medium shot … [00:02-00:04] Reverse shot … SFX: …` | [官方] 同上 |
| 对白和音效 | 台词加引号，例如 `A woman says, "We have to leave now."`；`SFX:`、`Ambient noise:`；声音另起一句写 | [官方] 同上；Vertex 指南 |
| 负面 | Vertex 指南不建议写 "no"/"don't"，建议直接列出不想要的东西（"wall, frame"）。Cloud 博客的例子用的是 "with no buildings"，两者有冲突。我的取舍是：正文写正面描述，`Avoid:` 后面只列名词 | [官方] 两处文档 |
| 运镜词表 | dolly, tracking, crane, aerial, slow pan, POV；也有 "static" 和 "pedestal" | [官方] Vertex 指南 |
| 动画风格 | Vertex 列出了 "watercolor painting coming to life" 等风格词；有第三方认为 Veo 对强风格化 2D 偏弱 | [官方] / [三方] |
| 连续性 | "Be redundant about scene continuity details across segments"；参考图最多 3 张 | [三方] dev.to；[自测] gflow 目录 veo-lite 上限 3 |

### 2.4 OpenAI gpt-image（只作补位）

| 要点 | 内容 | 来源 |
|---|---|---|
| 改动和约束分开写 | "change only X" 并列出要保留的项；每轮重复保留清单以减少漂移 | [官方] OpenAI image-prompting 指南、gpt-image-1.5 cookbook（**这两页直接抓取被拒**，内容来自搜索摘要） |
| 分节写法 | 短小的分节，顺序是用途、场景、主体、文字、风格、约束；多图写成 "Image 1: …" | [三方] fuser.studio 等，与官方的方向一致 |
| 透明底 | 设 `background="transparent"`、`output_format="png"`、`quality="high"`；**"Prompt instructions take priority over background="transparent""**，所以提示词里不能写任何背景；可以写 "no backdrop, no plinth, no cast shadow" | [官方] OpenAI 透明素材 cookbook（2.5 系列） |
| 像素级保留 | 要求像素完全不变的区域，应把编辑结果合成回原图，不要只靠提示词 | [官方]（搜索摘要） |
| 型号 | 截至 2026-12 是 2.5 和 2.6 系列，gpt-image-1 已于 10/23 下线；各页面对透明底支持哪些型号说法不一，**以 R5 结论为准** | [官方] API reference，[三方] 论坛 |

### 2.5 gflow 仓库自身的实测经验（`skills/video-production/`）

- Flow 只有 CHARACTER 一种可复用实体。场景和道具每个镜头都得重新附图，加上一段**逐字重复的几何描述**。连续 10 个镜头用"命名机位 + 几何段"之后，房间不再漂移。[自测]
- 多角度场景必须走锚点链：第一张用 t2i 出锚点，其余每个角度都用 `i2i --ref <锚点>`，不能各自独立 t2i。
- 道具规则：每个道具一张设定图，必须有尺寸锚，状态不同就分开画。不要让道具贴着它稍后要离开的表面。结束一个道具时写成"放回抽屉"，不要写"消失"（"disappears" 会被理解成复制一个）。
- 长度：约 1,100–1,400 字符是实测过的范围，更长的提示词出现过 HTTP 400。
- 否定写动作没有用，应该改写成正面描述。
- 不写胶片规格和 "cinematic"，它们会招来黑边和齿孔边。

### 2.6 创作者实践（可信度有限）

Curious Refuge（2026-10，测试对象是 Seedance 和 Magnific，不是 Flow）：
- 多角度的脸部参考比单张正面参考效果好。
- 即使这样，小配件仍会在镜头之间变化。
- 参考图要用中性光、纯灰底、少道具、无小字。
- 在提示词里给参考图编号（"Image 1 for the environment, Image 2 for …"），并逐段写清时间。

这些结论和官方建议方向一致，但不能当作 Flow 上的实测证据。Henry Daubrez 的站点连不上，PJ Accetturo 没找到原文。

### 2.7 跨模型的共识（编译器的设计依据）

1. **每个实体只用一个名字，描述逐字复用。** 来源：DeepMind 的 "distinct name"、consistency.md 的 verbatim canon、Veo 的 "be redundant"。
2. **每张参考图都要写清用途，以及哪些不要照搬。** 来源：Google NB、OpenAI、Omni 的"用自然语言说明作用"。
3. **用正面描述加计数和位置；否定只用名词，放在末尾。**
4. **镜头运动必须写，包括"不动"（locked-off）；时长超过约 5 s 时按时间分段。**
5. **一次只改一处，并写保持句。** 这条适用于修图和重拍。
6. **英文提示词。** Omni 只评估过英语，官方指南的示例也都是英文。中文只留在 `name_zh` 和台词里。

---

## 3. 提示词编译器规范

### 3.1 流程

```
production.json（或卡片 JSON）
  → 解析：shot.cast / props_in_frame / setup → 卡片
  → 计划参考图：角色 → 场景板 → 道具（场景板永不裁掉；超上限就报错并拆镜头）
  → 选模板：nb3_keyframe | nb3_layer_* | video_omni | video_veo | gptimage_*
  → 填槽：只能逐字复制卡片字段 + 镜头字段
  → 规范化：去 '..'、合并空格、确认全英文
  → lint（R4_templates/lint_rules.yaml）：有 error 就不提交；score < 80 需要导演签字
  → 输出 {prompt, refs[有序], model, duration, lint_report, card_hashes}
```

- 编译结果和卡片哈希一起存档。卡片改动后，只有引用了它的镜头才算过期。这样避免了 failure-modes 里"改共享风格块导致整份清单重哈希"的问题。
- **编译后禁止再经过 LLM 改写**（creative-director 等）。如果要用 LLM 润色，只能润色 `beats[].action` 这类自由文本，而且改完要重新 lint。

### 3.2 NB3 关键帧（`nb3_keyframe.tmpl`）

| 顺序 | 槽位 | 必须有 | 说明 |
|---|---|---|---|
| 1 | 参考图用途 | refs>0 时必须 | 每张一句 `Image N is … — use it only for …`，顺序与 `--ref` 一致 |
| 2 | 镜头 | 是 | 景别、角度、可选的镜头感、16:9，再加一句构图（谁在哪三分之一、朝向） |
| 3 | 角色 | 是 | 首次提及用 canonical_descriptor，接位置、动作、表情；≥2 个角色时加一句 `Exactly N characters: …` |
| 4 | 道具 | 有道具时 | 数量词 + canonical + 位置 + 尺寸锚；有易混物且景别 ≥ 中景时加区分特征；画外固定道具写成 `framed so that … is outside the frame`；画中画写 `only …` |
| 5 | 场景 | 是 | 中景及更宽的景别写完整几何段；近景只写一句模糊背景元素清单，再写光向 |
| 6 | 不变量锁 | 是 | 角色卡 `invariants` 和触发条件命中的 `corrections.positive`（已经写在 canonical 里的不重复） |
| 7 | 风格 | 是 | `style.medium_descriptor` 逐字照抄 |
| 8 | 保持句和 Avoid | 是 | 以场景板为底图时加 keep clause；Avoid ≤ 8 个名词 |

- **长度**：目标 700–1200 字符，硬上限 1400。nano3 实测成功过的最长一条约 1060；超过 1400 的效果**没有验证**。
- **禁止**：`exactly as in the reference` 却不说是哪一张；用 bucket 这类同时指两个实体的词；胶片规格、cinematic、8k 等关键词；中文；`..`；否定写成动作（如 "no duplicated characters"）。

### 3.3 NB3 分层素材（`nb3_layer_character / set / prop.tmpl`）

- **角色层**：Flow 和 gflow 目前没有暴露透明底开关（gflow 0.116 的 image 命令没有 background 参数，**未验证**），所以改用纯色抠像底，再在本地抠像。`chroma_key_hex` 不能和角色配色撞色：本是黄橙色，用洋红 `#FF00FF`；红桶的丝带是绿的，所以**绝不能用绿幕**（lint L28）。提示词里要写 "no shadow, no outline glow, paper texture only inside the character"，防止背景出现纸纹而抠不干净。gflow 的 FILM_IMAGE_RECIPE 用的也是纯绿底加分离部件的做法，原理一样。
- **场景层**：只画几何，不画角色，并留出空地以便后期放角色。第一张作为锚点，其他机位用 `i2i --ref 锚点` 链出来。光线变了就单独出一张板。
- **道具层**：一个道具一张，占满画面，带尺寸锚（例如画面边缘露出本的一只轮子），每种状态一张（红桶的 closed 和 lifted）。

### 3.4 视频：Omni 与 Veo 的差异化模板

| 维度 | Omni 1.2 Flash（`video_omni.tmpl`） | Veo 3.1 Lite（`video_veo.tmpl`） |
|---|---|---|
| 开头 | 输入用途：`Use the provided image as the first frame and keep its composition.` 加 `One continuous shot, no cuts.` | `Starting from the provided image as the first frame.`，或 ingredients 用途清单 |
| 结构 | `Camera:` 一行，加时间段 `[0-3s] …`（每段 2.5–4 s），加 `Continuity:`、`Style:`、`Sound:`、`Avoid:` | ≤4 s 时写一段 Cinematography→Subject→Action→Context→Style；更长时用 `[00:00-00:02]` 分段，**每段都重复连续性** |
| 风格 | 短锚句，"keep the look of the first frame"（风格由首帧承载） | 风格完整写一遍。Veo 更依赖文字，2D 风格偏弱 |
| 角色 | `short_descriptor` + 不变量，在 Continuity 里写一次 | 每段都写 |
| 道具 | 只在 Continuity 写一次：数量 + 位置 + "stays exactly where it is"；**不要**在动作里把它写成目标 | 同左 |
| 声音 | 后期配音时写 `Sound: … only. No dialogue, no singing, no music.` | 用 `Ambient noise:` / `SFX:` 分行 |
| 参考图上限 | 按 6 张算（官方值），r2v 时每个角色 ≤3 张 | 3 张 |
| 时长 | 3–15 s 整数，首尾帧 ≤10 s | 以 gflow 目录为准 |
| 长度 | 500–1100，硬上限 1400 | 500–1200，硬上限 1400 |

**时间分段的写法规则**：
- 每段只写**一个可见动作**，用现在时。
- 最后一段的结束时间等于镜头时长。
- 镜头运动写在 `Camera:` 行；只有运动方式中途改变时才写进时间段（s09）。
- 方向用画面方位描述，比如 "toward the far left of the yard"，不要写 "toward the pail"（lint L36）。

**嘴型**：本系列靠后期配音。我的建议是"说话角色只做轻微开合，其余角色闭嘴或微笑"，这是导演层面的决定。模板默认写 "Mouths stay softly closed or smiling"。如果想要说话动作，可以把 `speaking: true` 的角色改成 "talks softly with small mouth movements, no sound"。**未验证**。

### 3.5 gpt-image 补位（`gptimage_*.tmpl`）

- **用途**：(1) 需要真透明通道的分层素材；(2) NB3 某处修不好时做局部修正，例如去掉多出来的红桶、修爪子，带遮罩修改后合成回原图；(3) nano3 抽风时出关键帧备选。
- **写法**：分节写，顺序是 `Inputs / Purpose / Scene / Shot / Characters / Props / Style / Constraints`。透明底时提示词里**完全不出现**背景、地面或托盘。修正时写 "Change only … / Preserve exactly …"，每轮都重复保留清单。
- **风险**：gpt-image 的画风未必能对上 nano3 的彩铅效果。必须把一张已定稿关键帧作为 `Image N` 的风格参考，并且只用于补位，不作为主力。（参见 R5 的风格验收结论。）

---

## 4. 卡片 Schema 草案

完整定义见 `R4_cards.schema.json`，示例见 `R4_cards.example.json`。要点如下：

| 卡 | 关键字段 | 作用 |
|---|---|---|
| style_bible | `medium_descriptor`（逐字）、`video_style_anchor`、`global_exclusions`（只放名词，≤8）、`dialogue_policy`、`chroma_key_hex` | 唯一的风格来源，内联进每条提示词（指令卡在 flow.google.com 上不可用） |
| character | `canonical_descriptor`、`short_descriptor`、`invariants[]{phrase,count,inject_when}`、`part_lexicon`、`must_not_change`、`corrections[]{failure,positive,exclusion,evidence,verified}`、`refs[]{role,use_only_for}` | 一致性锚点、纠错短语、参考图清单 |
| set | `geometry_paragraph`（从左到右描述 + 光向）、`fixed_props[]{position,size_anchor}`、`setups{A_WIDE…: plate}`、`axis` | 命名机位，每个机位对应固定的场景板；180° 轴线 |
| prop | `name`（唯一中心词）、`count_policy`、`size_anchor`、`states`、`confusables[]{looks_like,disambiguator}`、`inset_content`、`behaviour_in_video` | 防重复、防误认、防画中画乱画 |
| shot | `setup`、`shot_size`/`angle`/`camera_move`（枚举）、`cast[]{position,facing}`、`props_in_frame[]`、`props_offscreen[]`、`beats[]{t0,t1,action}`、`video{model,mode,continuous}` | 编译输入，取代中文的 camera 字段和一句话的 motion |

示例节选（本和红桶）：

```json
"ben": {
  "canonical_descriptor": "Ben, a small golden-yellow wheeled excavator with exactly four round black rubber wheels, one single yellow digger arm with a grey digger scoop, a yellow hard hat, and a smiling face drawn on his pale-blue windshield",
  "short_descriptor": "Ben, the small golden-yellow wheeled excavator with one digger arm and a yellow hard hat",
  "invariants": [{"feature":"wheels","phrase":"exactly four round black rubber wheels (never crawler tracks)","count":4}, {"feature":"arm","phrase":"one single digger arm","count":1}],
  "part_lexicon": {"bucket": "grey digger scoop"},
  "corrections": [{"failure":"wheels morph into crawler tracks mid-clip","positive":"Ben keeps exactly four round black rubber wheels for the whole shot.","exclusion":"crawler tracks","evidence":"s09 take1"}]
},
"red_pail": {
  "name": "giant red pail",
  "canonical_descriptor": "one giant red sand pail turned upside down, its rim resting on a low wooden pallet, a thin silver wire handle hanging at its side, wrapped with a single yellow-and-green striped ribbon tied in a big bow on its front",
  "count_policy": "exactly_one",
  "size_anchor": "about as tall as Ben including his hard hat",
  "confusables": [{"looks_like":"a wrapped gift box / present","disambiguator":"a round, tapered sand-pail shape with a rolled rim and a thin silver wire handle, clearly a pail and not a square box","exclusion":"gift boxes, wrapped presents"}],
  "behaviour_in_video": "static"
}
```

改名说明：
- 场景道具从 bucket 改叫 **pail**，本的铲斗统一叫 **digger scoop**，从根上消除 A4 的一词两义。
- 丝带按定稿图改成 **yellow-and-green striped ribbon**。
- 中文名保留在 `name_zh`，不进提示词。

---

## 5. 三个问题最多的镜头：旧提示词 → 新提示词

选择标准：`clips/report.json` 和 audit 报告里瑕疵最多或返工最多的镜头。
- **s18**：take1 多出一个红桶，返工一次。motion 和首帧矛盾。
- **s20**：近景出现礼物盒和红桶，脚边多一个礼物盒。
- **s09**：take1 轮子变履带并出现跳切，返工一次。镜头指令冲突。

s17 和 s18 是同一种病，s07 和 s10 已经在 audit 中修好，所以不选。

旧视频提示词由 `shoot.py: build_prompt` 生成，统一形式是 `{motion}. Keep the exact hand-drawn colored-pencil and watercolor picture-book look of the first frame, gentle slow storybook animation, smooth steady camera, soft natural motion, no flicker, strictly 2D illustration, no 3D render, no CGI plastic look, no photorealism, no text, no letters, no numbers, no watermark, no extra characters, no duplicated characters, no talking mouth flaps, no new characters appearing`，下面简写为 `{motion}. ＜固定后缀＞`。旧关键帧提示词的统一形式是 `{kf.prompt}. ＜look＞. ＜negative＞`。

### 5.1 s18（10 s，全景，回到生日场地，i2v，首帧复用 `refs/scene_25.jpg`）

**旧视频提示词**（约 590 字符）：
```
Ben rolls slowly back into the birthday yard and stops, looking at the big red bucket with the green bow, the two little mice run ahead excitedly, bunting flutters. ＜固定后缀＞
```

**新视频提示词**（omni-1.2-flash i2v，1305 字符）：
```
Use the provided image as the first frame and keep its composition. One continuous shot, no cuts.
Camera: locked-off wide shot at the same position for the whole shot.
[0-3s] Ben rolls a short way forward on his four rubber wheels and stops in the middle of the yard.
[3-6s] He turns his windshield face toward the far left of the yard and lowers his digger arm a little, curious.
[6-10s] The two field mice scamper a few steps toward the left, waving their paws; Ben gives a small hopeful smile. The bunting flutters and a few orange leaves drift down.
Continuity: Ben, the small golden-yellow wheeled excavator with one digger arm and a yellow hard hat, keeps exactly four round black rubber wheels and one single digger arm. Exactly two field mice, one golden-brown and one grey-brown. The giant red pail is the only pail in the scene; it stays exactly where it is at the far left on its wooden pallet, same size, the whole time.
Style: Keep the hand-drawn colored-pencil and soft watercolor picture-book look of the first frame, flat 2D, unchanged from start to end. Gentle, slow storybook motion; smooth, steady camera.
Sound: light breeze, distant birds and a soft tyre roll on dirt only. No dialogue, no singing, no music.
Avoid: a second pail, gift boxes, extra vehicles, text, letters, watermark.
```

| 修改 | 依据 |
|---|---|
| "rolls back into the yard" 改成 "rolls a short way forward … and stops in the middle" | 首帧里本已经在场地中央，A12 / L38 |
| "looking at the big red bucket" 改成 "toward the far left of the yard" | s17 和 s18 的 take1 都在道具被写成目标时出现了复制，A5 / L36。方向改用画面方位描述 |
| 红桶只在 Continuity 里出现一次：唯一 + 位置 + 静止 + 尺寸不变 | 道具规则 A6；Atlas 的经验是精确的角色说明胜过否定 |
| 新增 `Camera: locked-off` | A7、A8；gflow failure-modes 写过 "lock the camera" 可以防止背景重排和物体缩放 |
| 三段时间码 | A11；Omni 官方支持 `[0-5s]` 写法；每段一个动作 |
| `One continuous shot, no cuts.` | Omni 官方的防跳切写法 |
| 15 个否定缩减到 4 个，Avoid 只留名词 | A10；Vertex 和 NB 指南 |
| 新增 Sound 策略 | A13；Omni 默认生成音频，本系列后期配音 |
| bucket 改为 pail | A4，词汇唯一 |

### 5.2 s20（9 s，近景，本惊喜感动，关键帧 i2i，refs = `[char_ben_34, scene_21]`）

**旧关键帧提示词**（第一版，约 880 字符）：
```
Close-up of Ben the golden-yellow excavator, eyes wide and sparkling with surprise and joy, a big happy smile, colorful bunting and his blurred vehicle friends in the background at the birthday construction site.. ＜look＞. ＜negative＞
```
audit 修复版只在后面加了 "…there are no gift boxes, no presents and no wrapped packages anywhere in the picture."，问题解决了。但 s22 的全景仍然失败。

**新关键帧提示词**（nano3，refs 按 `[scene_21, char_ben_34]` 传入，1317 字符）：
```
Image 1 is the birthday yard with all the friends: use it only for the background colours, bunting and friends. Image 2 is Ben's character sheet: use it only for Ben's design, not its pose or background.
A close-up at Ben's eye level, 16:9. Ben fills the right two-thirds of the frame, turned three-quarters to the left, his windshield face large and clear.
Ben, a small golden-yellow wheeled excavator with exactly four round black rubber wheels, one single yellow digger arm with a grey digger scoop, a yellow hard hat, and a smiling face drawn on his pale-blue windshield, eyes wide and sparkling with surprise, mouth open in a round happy smile, digger arm raised a little in delight.
Behind him, softly blurred: colourful triangle bunting, orange autumn trees, blue sky, and three small out-of-focus friends (the yellow tower crane, the blue road roller, the red dump truck). The giant upside-down red pail is outside the frame. Warm morning light from the upper right.
Ben is the only character in sharp focus.
Warm hand-drawn children's picture-book illustration in colored pencil and soft watercolor on cream textured paper, soft brown outlines, strictly flat 2D, cozy autumn palette of golden yellow, brick red, sky blue and warm ochre.
Avoid: gift boxes, wrapped presents, text, letters, numbers, watermark.
```

**新视频提示词**（omni i2v 9 s，1003 字符）：
```
Use the provided image as the first frame and keep its composition. One continuous shot, no cuts.
Camera: very slow, slight push-in toward Ben's face.
[0-3s] Ben's eyes widen with surprise and begin to sparkle.
[3-6s] He breaks into a huge happy smile and gives a little bounce on his wheels.
[6-9s] He waves his digger arm up happily while the blurred bunting flutters behind him.
Continuity: Ben, the small golden-yellow wheeled excavator with one digger arm and a yellow hard hat, keeps exactly four round black rubber wheels and one single digger arm. The softly blurred background of bunting, trees and friends stays the same.
Style: Keep the hand-drawn colored-pencil and soft watercolor picture-book look of the first frame, flat 2D, unchanged from start to end. Gentle, slow storybook motion; smooth, steady camera.
Sound: light breeze only. No dialogue, no singing, no music. Mouths stay softly closed or smiling.
Avoid: gift boxes, wrapped presents, extra characters, text, letters, watermark.
```

| 修改 | 依据 |
|---|---|
| 两张参考图逐张写明用途，并把场景图放第一 | A2、A3；Google 的 "Label reference images by role, and what not to copy"。scene_21 只借颜色和朋友，避免它的全景构图连同大红桶一起被照搬 |
| 背景改成**正面清单**（彩旗、树、天空、三位朋友），再加一句红桶在画外的构图句 | Google 的正面描述优先原则；道具规则 `props_offscreen`。只写"没有礼物盒"时模型不知道背景该放什么 |
| 保留 "Avoid: gift boxes, wrapped presents" | 已验证有效的纠错短语，从 [自测] 沉淀进道具卡的 `confusables.exclusion` |
| 构图写明"占右侧三分之二、三分之四侧向左" | 原来没有构图句，A7 |
| 本的描述换成 canonical（含"恰好四个轮子、一条挖臂"） | A9；不变量锁 |
| 视频三段 + 推近 + 背景不变句 | A11；旧 motion 一句话写了三个动作，没有时间分配 |
| `Ben is the only character in sharp focus` 替代 "no extra characters" | 正面描述优先 |

### 5.3 s09（10 s，仰拍卡拉塔吊，关键帧 i2i，refs = `[char_karla, char_ben, scene_11]`）

**旧关键帧提示词**（约 870 字符）：
```
Low-angle shot at the autumn construction site: Karla the tall yellow lattice tower crane (red-and-white traffic cone on top, smiling face in her cabin) stands tall against the blue sky, small Ben the golden-yellow excavator looks up at her from the bottom of the frame, a little red cloth bundle hangs from her single crane hook.. ＜look＞. ＜negative＞
```
**旧视频提示词**：
```
Karla the tower crane smiles and slowly swings her long arm around, lowering her hook with a small red cloth bundle gently down toward Ben, camera tilts down slowly following the hook. ＜固定后缀（含 "smooth steady camera"）＞
```

**新关键帧提示词**（nano3，refs 顺序不变，约 1380 字符）：
```
Image 1 is Karla's character sheet and Image 2 is Ben's character sheet: use them only for each character's design, not their poses or backgrounds. Image 3 is the birthday yard: use it only for colours, trees and light.
A low-angle wide shot looking up, 16:9. Karla rises from the bottom centre to the top of the frame against a clear blue sky; Ben is small in the bottom-left corner, looking up at her.
Karla, a tall yellow lattice tower crane with a smiling face on her small cabin, a red-and-white traffic cone on top and one single crane hook, smiling down warmly.
Ben, a small golden-yellow wheeled excavator with exactly four round black rubber wheels, one single yellow digger arm with a grey digger scoop, a yellow hard hat, and a smiling face drawn on his pale-blue windshield, looking up with a curious smile.
Exactly two characters: Karla and Ben. One small red cloth bundle, tied at the top and about the size of Ben's digger scoop, hangs from Karla's hook high above Ben.
Tops of orange autumn trees and soft white clouds around her mast; soft morning sun from the upper right.
Warm hand-drawn children's picture-book illustration in colored pencil and soft watercolor on cream textured paper, soft brown outlines, strictly flat 2D, cozy autumn palette of golden yellow, brick red, sky blue and warm ochre.
Avoid: crawler tracks, text, letters, numbers, watermark.
```

**新视频提示词**（omni i2v 10 s，1149 字符）：
```
Use the provided image as the first frame and keep its composition. One continuous shot, no cuts.
Camera: holds the low-angle view of Karla, then tilts down slowly with the hook, ending at Ben's height.
[0-3s] Karla smiles and slowly swings her long jib a little toward Ben.
[3-7s] Her single hook lowers smoothly on its cable, carrying the small red cloth bundle down toward Ben; the camera tilts down with it.
[7-10s] The bundle stops gently just above Ben's grey digger scoop; Ben looks up with wide, happy eyes.
Continuity: Karla, the tall yellow lattice tower crane with the red-and-white cone, keeps one single hook. Ben, the small golden-yellow wheeled excavator with one digger arm and a yellow hard hat, keeps exactly four round black rubber wheels for the whole shot and one single digger arm. Exactly one red cloth bundle.
Style: Keep the hand-drawn colored-pencil and soft watercolor picture-book look of the first frame, flat 2D, unchanged from start to end. Gentle, slow storybook motion.
Sound: light wind and a soft chain clink only. No dialogue, no singing, no music.
Avoid: crawler tracks, extra vehicles, text, letters, watermark.
```

| 修改 | 依据 |
|---|---|
| 删掉 "smooth steady camera"，只留一句明确的运镜（先停，再跟钩下摇） | A8 / L31，指令冲突 |
| `One continuous shot, no cuts.` | take1 出现跳切；Omni 官方写法；1.2 更新日志写了 "better control over jump cuts" |
| Continuity 里写 "keeps exactly four round black rubber wheels for the whole shot"，Avoid 里写 "crawler tracks" | take1 轮子变履带；不变量锁 + 已知失败的名词排除 |
| 布包写成"恰好一个"，并给尺寸锚（和本的铲斗一样大） | 道具规则：数量 + 尺寸锚 |
| 结尾停在 "just above Ben's grey digger scoop" | 与 s10 的开头（布包落进铲斗）衔接；audit 4.3 指出 r2v 版正是因为把布包放进铲斗才更贴合 s10 |
| 关键帧里参考图逐张标注用途，并写清构图（卡拉从底部中央升到顶部，本在左下角） | A2、A7 |
| 单词 "arm" 在卡拉身上改为 "jib" | 和本的 "digger arm" 区分开（词汇唯一） |

### 5.4 用 lint 估算旧提示词和新提示词的分数（人工逐条对照规则，未用程序跑）

| 镜头/类型 | 旧：触发的规则 | 旧分 | 新分 |
|---|---|---|---|
| s18 视频 | L30 −10，L33 −10，L35 −5，L36 −15，L38 −5，L40 −6，L45 −10，L23 −10，L24 −10 | ≈19 | ≈100 |
| s20 关键帧 | L04 −2，L10 −10，L23 −10（未声明总数），L24 −10，L26 −10（红桶既不在画外也没写区分特征），L40 −6 | ≈52 | ≈100 |
| s09 视频 | L31 −5，L33 −10，L35 −5，L24 −10，L40 −6，L45 −10，L23 −10 | ≈44 | ≈100 |

新提示词是对着规则写的，满分说明不了画面一定改善，**只能说明规则本身是自洽的**。真正的验收要靠第 7 节的 A/B 实拍。

---

## 6. 提示词 lint 规则清单

机器可读版本见 `R4_templates/lint_rules.yaml`，包含 id、适用模板、严重度、扣分、检查方法和依据。下面是汇总：

| ID | 规则 | 级别 | 检查方式 |
|---|---|---|---|
| L01/L02 | 长度：硬上限 1400（gpt 1800），软目标见模板 README | error/warn | len |
| L03 | 槽位顺序正确 | warn | 槽位标记顺序 |
| L04 | 无 `..`、`, ,`、多余空格 | warn | 正则 |
| L05 | 不含中文 | error | `[一-鿿]` |
| L10 | 参考图用途句的数量等于 `--ref` 数量，且顺序一致 | error | 计数 |
| L11 | 参考图数量不超过模型上限（nano3 14、nano2 10、omni 6/7、veo-lite 3、veo-quality 0） | error | 计数 |
| L12 | 不出现含糊的 "same as the reference" | warn | 正则 |
| L13 | Omni 不用已弃用的 `<IMAGE_REF_n>` 等标签 | warn | 正则 |
| L14 | 有场景板时，场景板必须在 refs 里，永不裁掉 | error | 卡片 |
| L20 | 图像提示词里，每个实体的 canonical 逐字出现且只出现一次 | error | 子串计数 |
| L21 | 视频提示词里出现 short_descriptor，且没有被改写（模糊匹配 < 0.9 判为改写） | warn | 模糊匹配 |
| L22 | **中心词冲突**：同一个名词（bucket）指向两个实体 | error | 词表 |
| L23 | **数量声明**：画面内每个道具前有 one / a single / exactly N；≥2 个角色时有总数句 | error | 正则 + 卡片 |
| L24 | 触发的角色不变量全部出现 | error | 子串 |
| L25 | 每个道具都有尺寸锚 | warn | 卡片 |
| L26 | **易混物防护**：画面内要有区分特征；画外要有构图句 | error | 卡片 |
| L27 | 带文字的载体（牌子、地图、纸）有 blank 或 only 句 | warn | 正则 |
| L28 | 抠像色不与实体配色撞色 | error | ΔE |
| L30 | 视频**写明了镜头运动**（含 static / locked-off） | error | 正则 |
| L31 | 运镜词与 "steady / static" 不冲突 | warn | 正则 |
| L32 | 图像写明了景别 | error | 正则 |
| L33 | 时间段覆盖整个时长，每段 1.5–5 s，≥6 s 的镜头必须分段 | error | 解析 |
| L34 | 时间码格式符合模型（Omni `[0-3s]`，Veo `[00:00-00:03]`） | warn | 正则 |
| L35 | Omni 连续镜头写了 "one continuous shot" | warn | 正则 |
| L36 | **静止道具不能作为移动或注视的目标** | error | 正则 + 卡片 |
| L37 | 不用 disappear / vanish / turns into | warn | 正则 |
| L38 | 第一段动作不与首帧矛盾（角色已在画面里却写"驶入"） | warn | 卡片 |
| L39 | 同一场景的连续镜头，屏幕方向与轴线一致 | warn | 卡片 |
| L40 | 否定词 ≤ 8，Avoid 列表 ≤ 8 项 | warn | 计数 |
| L41 | Avoid 里不放动作 | warn | 正则 |
| L42 | 不用 SD 时代关键词（沿用 gflow `banned.py`） | warn | 词表 |
| L43 | 不写胶片规格或 cinematic | error | 正则 |
| L44 | 风格不冲突（2D 系列里出现 clay、felt、3D 等词） | error | 词表 |
| L45 | 声音策略一致（后期配音要有 "No dialogue" 且没有引号台词；原生配音要有引号台词且 ≤ 2.5 词/秒） | error | 正则 |
| L46 | 风格锚逐字出现 | error | 子串 |

**打分**：100 减去各条扣分，最低为 0。有任何 error 就禁止提交；≥90 可直接拍；80–89 需要人工过目；<80 必须重写。

**建议的回归方式**：
- 用本集 28 个镜头的旧提示词作为负样本：预期大部分会触发 L10、L23、L24、L33、L45。
- 用 §5 的新提示词作为正样本。
- lint 本身也要加单元测试。

---

## 7. 尚未验证的事项与建议试验（按优先级排）

我没有运行任何生成，所以以下都是待验证的假设。每项写了最省钱的验证办法。

1. **s18 A/B**：同一首帧，旧提示词和新提示词各拍 1 条，omni 720p 10 s，约 30 积分 × 2。检查红桶是否只有一个、本是否在场内、有没有跳切。这一项直接检验 L36 和 L38。
2. **s09 A/B**：检查轮子会不会变履带、有没有跳切，约 30 积分 × 2。
3. **s20 关键帧**：nano3 出 `-n 2` 张，0 积分，检查礼物盒、构图和锐度。另外用 s22 全景测试"红桶 canonical + 区分特征"，看能否替代"缩小到远景"的办法。
4. **长度上限**：nano3 用 1400 和 1800 字符的同一提示词各测一次（0 积分），确认图像端是否同样受约 1400 字符的限制。
5. **Omni 参考图上限是 6 还是 7**：r2v 传 7 张，看是否报错或静默丢图。按秒计费，可以用 3 s 的镜头来测。
6. **分层素材**：洋红底的本、空场景板、红桶设定图各 1 张（0 积分），本地抠像，再用 i2i 合成，看能否得到和 nano3 直出同样质量的关键帧。若可以，就能拿它解决全员镜头的道具摆位问题。
7. **嘴型策略**：做一组 "Mouths stay softly closed" 和 "talks softly with small mouth movements" 的对比，交给导演决定。
8. **Flow Characters 用于车辆**：给本建一个实体（`--image` + `--body-image sheet_ben`），在 r2v 中测试身份保持能力。注意 i2v 不能用实体（CONSTRAINT）。

---

## 8. 来源

**官方**
- Google Cloud Blog, *The ultimate prompting guide for Veo 3.1*: https://cloud.google.com/blog/products/ai-machine-learning/ultimate-prompting-guide-for-veo-3-1
- Vertex AI, *Video generation prompt guide (Gemini Omni Flash and Veo)*: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/video/video-gen-prompt-guide
- Google Cloud Blog, *Ultimate prompting guide for Nano Banana*（12/9 已更新为 NB3）: https://cloud.google.com/blog/products/ai-machine-learning/ultimate-prompting-guide-for-nano-banana
- Google DeepMind, *Nano Banana prompt guide*: https://deepmind.google/models/gemini-image/prompt-guide/
- Google AI Studio, *Image generation docs*（由 ai.google.dev 重定向）: https://aistudio.google.com/docs/image-generation
- blog.google, *7 tips to get the most out of Nano Banana Pro*: https://blog.google/products/gemini/prompting-tips-nano-banana-pro/
- Google DeepMind, *Gemini Omni prompt guide*: https://deepmind.google/models/gemini-omni/prompt-guide/
- Google AI Studio, *Omni docs*: https://aistudio.google.com/docs/omni
- Flow 官方更新日志（本地保存在 `paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/research/flow_notes/`，原始出处 `flow.google.com/changelogs`）：2026-11-05 Omni 1.2、2026-08-26 首尾帧、2026-12-03 新增图像比例
- OpenAI, *Image prompting guide*: https://developers.openai.com/api/docs/guides/image-prompting（直接抓取被拒，内容来自搜索摘要）
- OpenAI Cookbook, *gpt-image-1.5 prompting guide*: https://developers.openai.com/cookbook/examples/multimodal/image-gen-1.5-prompting_guide（同上）
- OpenAI Cookbook, *Transparent image assets*: https://developers.openai.com/cookbook/examples/multimodal/transparent-image-assets-for-campaigns-and-presentations

**第三方**
- Morphic, *How to use Gemini Omni 1.2 Flash*: https://morphic.com/resources/how-to/gemini-omni-flash-1-2-guide
- SceneOS, *Gemini Omni Flash prompting guide*: https://www.sceneos.io/kb/gemini-omni-flash/（部分内容已过时：仍推荐 IMAGE_REF 标签和 1–10 张参考图）
- Atlas Cloud, *Gemini Omni 1.2 Flash multiple reference images*: https://www.atlascloud.ai/blog/tips/gemini-omni-1.2-flash-multiple-reference-images
- DEV Community, *Veo 3.1 developer guide: timestamp prompting*: https://dev.to/akaranjkar08/veo-31-developer-guide-timestamp-prompting-multi-shot-video-and-full-api-june-2026-3l5i
- Curious Refuge, *How to Create Consistent AI Characters*: https://curiousrefuge.com/blog/how-to-create-consistent-ai-characters-tutorial
- Curious Refuge, *Control AI video camera movements with Blender and Claude*: https://curiousrefuge.com/blog/how-to-control-ai-videos-with-blender-and-claude
- fuser.studio, *GPT Image 2.5 prompt guide*: https://fuser.studio/articles/gpt-image-prompt-guide

**本地（自测）**
- `gflow-cli-next/skills/video-production/{SKILL.md, consistency.md, failure-modes.md}`
- `gflow-cli-next/docs/{FLOW_TIPS, FILM_IMAGE_RECIPE, AVATAR_VIDEO_RECIPE, INSTRUCTIONS, CHARACTER}.md`
- `gflow-cli-next/src/gflow_cli/{composition.py, tools/banned.py, tools/builtin/*.toml, mcp/prompts.py}`
- `paoma-dub/src/paoma_dub/flow_clips.py`；`episodes/ben_birthday_ep01/{production.json, script.md, work/audit_visual/report.md, work/clips/report.json, work/clips/shoot.py, work/keyframes/run_batch.py}`
