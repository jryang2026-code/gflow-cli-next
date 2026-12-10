# Google Flow 质量上限侦察 R6

2026-12-10，Google AI Ultra，简体中文界面。项目为 [gflow-next-recon](https://flow.google.com/project/65e4c83f-d4ab-432c-b2c5-c53ea5408199)。起始余额 **23,858 点**，预算 **600 点**。浏览器使用 Ego Lite。本轮只对侦察项目提交生成和编辑。[起始余额](R6_shots/01-balance-before.png)

## 提交与报价

| 生成或处理 | 提交前报价 | 实际结果 |
|---|---:|---|
| Omni 双角色素材，720p／15 秒／x1 | 60 点 | 有对白原片。[报价](R6_shots/03-omni-15s-two-roles-quote.png) |
| 1080p / 4K 视频超分 | 5 / 75 点 | 各一份，1080p 首次无文件，重试生成一份。[报价](R6_shots/17-video-upscale-menu.png) |
| Omni 局部视频修改，720p／15 秒 | 60 点 | 获得新版本。[报价](R6_shots/28-omni-edit-preflight.png) |
| Omni Extend，720p／追加 10 秒 | 30 点 | 时间线从 15 增至 25 秒。[报价](R6_shots/35-omni-extend-10s-quote.png) |
| Omni 首尾帧，720p／6 秒／x1 | 18 点 | 输出 6 秒近静音样片。[报价](R6_shots/42-omni-frames-6s-quote.png) |
| Omni 显式语音参考，720p／6 秒／x1 | 18 点 | 获得 Achernar 和图片绑定的普通话样片。[报价](R6_shots/56-omni-explicit-voice-quote.png) |
| 4 个同词原图、智能体 2 张和图片超分 | 0 点 | 图像原图均取得，图像高清重塑返回失败或无文件。 |
| Sticker Maker、Image Brush、Collage、SVG Editor 的本地操作与导出 | 0 点实扣 | 三份 PNG，SVG 画布增加了可编辑文字。 |

最终余额 **23,592 点**，实际消耗 **266 点**，与六项成功付费操作的报价合计一致。全轮异常活动提示 **0 次**。[起始余额](R6_shots/01-balance-before.png) · [阶段余额](R6_shots/47-balance-after-main-tests.png) · [最终余额](R6_shots/59-balance-final.png)

## 视频

| 本账户模型 | 原始档 | 时长、数量及报价 |
|---|---|---|
| Omni 1.2 Flash | 360p、720p | 3–15 秒，x1–x4。720p 每条 3–10 秒按每秒 3 点，11–15 秒每增加一秒为 6 点，15 秒 x1 60 点、x4 240 点。360p 对应 1 点／秒和 2 点／额外秒。支持帧、素材、编辑、Extend。 |
| Veo 3.1 Lite | 720p | 4、6、8 秒，x1–x4，Ultra 5 点／条，素材模式时长 8 秒。 |
| Veo 3.1 Lite [Lower Priority] | 720p | 同上，当前 Ultra 账户 0 点／条。 |

主视频设置提供 16:9 和 9:16。超分分辨率见下一节。Veo 的参数表对照前轮账户 UI 与 Google 模型说明。Omni 的定价梯度也与官方帮助一致。[本轮设置](R6_shots/02-current-composer.png) · [模型功能](https://support.google.com/flow/answer/16352836?hl=en) · [费用](https://support.google.com/flow/answer/16526234?hl=en)

### Omni 720p 素材与音频实测

两张角色卡可以同时挂入 15 秒素材模式。源镜头为 1280×720 H.264、24 fps，含 48 kHz 双声道 AAC，容器 15.04 秒，确认扣 60 点。左侧橙色机器人与右侧小挖机成功同框，保持绘本质感和固定中景。左侧开口，右侧保持安静，画面无字幕。用本地 Whisper turbo 转写为「小本你看星星醒了」，字词完整。口部开闭与对白段大致对应，角色嘴型简化，未验证音素级对齐或 Charon 音色的跨镜一致性。后半段低音量且动作稀少，原片 15 秒大部分用于停留。演员身份和本句对白可以接受，逐镜节奏及声音仍要审片。[720p 原片](R6_samples/Omni-15s-zh-original-720p.mp4) · [扣点对账](R6_shots/18-balance-after-1080-request.png)

### 显式音色

Omni「素材 → 语音」列预设音色、性别、描述、试听、120 字示例台词和自定义演绎。单独选 Achernar 会提示「音频素材需要搭配其他素材才能正常运作」，再挂一张彩铅橘猫图后校验通过。720p、6 秒、x1 **18 点**，实得 6.037 秒带 AAC 样片，转写为「小本，你看，星星醒了。」对话可读，角色画面与素材一致。此次换了角色与首尾控制方式，无法由两条样片推断音色复刻准确度或跨镜一致性。官方说明语音引用走 Omni 素材模式，提供预设、演绎提示和自定义语音。[音色表](R6_shots/55-omni-voice-picker.png) · [报价](R6_shots/56-omni-explicit-voice-quote.png) · [样片](R6_samples/Omni-voice-Achernar-6s-720p.mp4) · [官方语音说明](https://support.google.com/flow/answer/16353334?hl=en)

### 帧模式、剪辑和续拍

- **首尾帧**。两张智能体分镜作为开始、结束，Omni 720p 6 秒 x1 报价 **18 点**。结果完整呈现橘猫从门前望向镜头，两侧纸边与背景一次较明显溶解，运动连续性适合过场，需更严格空间一致性时让首尾构图和笔触更接近。提示要求彻底静音，AAC 双声道依旧编码入 MP4，实测峰值 **−84.3 dBFS**，成片近静音。设置面板只见原生生成参数，时间线静音控制预览。[首尾帧报价](R6_shots/42-omni-frames-6s-quote.png) · [样片](R6_samples/Omni-frames-cat-6s-720p.mp4)
- **视频编辑**。视频详情输入「只把背景灯笼……调成暖琥珀色」并在生成按钮悬停读到 **60 点**。得到同为 15.04 秒的版本，构图、角色、星星和口部动作基本保留，灯笼变化很轻。转写完整保留台词。AAC 字节有变化，转换为 PCM 对齐后，最初 6 秒波形最高归一化互相关约 0.939、偏移约 43 ms。需要原轨和采样对齐时，保留原始对白并在剪辑中回贴。[报价](R6_shots/28-omni-edit-preflight.png) · [编辑样片](R6_samples/Omni-edit-amber-lanterns-720p.mp4)
- **Extend**。时间线加号 → 延续镜头，增加 3–10 秒，720p 为 **9–30 点**。实付 **30 点**取最长追加 10 秒。导出 25.024 秒，灯笼、角色构图接上，挖机降斗和机器人挥手落实。UI 对超过 15 秒的长片提示先剪至 15 秒才可编辑，25 秒结果的下载菜单只有原始 720p 和 GIF。[报价](R6_shots/35-omni-extend-10s-quote.png) · [25 秒结果](R6_samples/Omni-extend-25s-720p.mp4)
- **场景导出**。新建侦察场景，导入 25 秒续拍版本，点「下载场景」得到 **1280×720、25.024 秒 H.264/AAC MP4**。实际验证了场景 MP4 交付。本场景收入一条已续拍的长片，官方帮助还列出多片段排序、裁切和预览。延长片段在时间线里有重新延续动作，精编、混音和画质交付建议保留独立镜头素材。[时间线](R6_shots/54-scene-timeline-25s.png) · [场景文件](R6_samples/Flow-scene-export.mp4) · [场景编辑帮助](https://support.google.com/flow/answer/16935718?hl=en)

## 超分

视频详情 → 下载媒体内容。720p 原始尺寸直接下载。同一 15 秒素材视频的 **1080p＝5 点**、**4K＝75 点**，两档实测完成。1080p 约 **67 秒**（首次等待浏览器下载事件超时，未取得文件，随后单独重试，最终账单只计一次），4K 约 **240 秒**。两份均为 H.264 24 fps、48 kHz 双声道 AAC、14.93 秒。源片容器为 15.04 秒，交付前检查剪辑长度。相同位置对照，1080p 已改善轮廓，4K 对铲斗笔触和角色外沿进一步锐化，景深和轻微糊动仍随原片。官方价表 720p／1080p 超分对 ≤10 秒为 0 点，每超 1 秒加 1 点。4K 对 ≤10 秒为 50 点，每超 1 秒加 5 点。[报价](R6_shots/17-video-upscale-menu.png) · [1080p 1920×1080](R6_samples/Omni-15s-zh-upscale-1080p.mp4) · [4K 3840×2160](R6_samples/Omni-15s-zh-upscale-4K.mp4) · [官方价表](https://support.google.com/flow/answer/16526234?hl=en)

图像详情 → 下载媒体内容。NB3 2K 图提供 **2K 原始大小、4K、8K 高清重塑**。Pro 和 NB 2.1 原生 1K 图提供 **1K 原始尺寸、2K、4K 高清重塑**。官方帮助确认所有图像生成与高清重塑 **0 点**，另计每日配额。实测 NB3 高 4K（含一次重试）、Pro／2.1 2K、NB3 高 8K，已读到具体失败提示的有 4K 和 2.1 的 2K，其他尝试同样没有得到导出文件。4K 重试约 3 秒进入失败，2.1 的 2K 约 2.5 秒进入失败，当前可交付图像仍为 NB3 原生 2K。本次没有超分成图可比较。[NB3 菜单](R6_shots/43-image-nb3-4k-8k-menu.png) · [Pro 菜单](R6_shots/45-pro-2k-4k-menu.png) · [2K 失败](R6_shots/52-image-2k-nb21-status.png) · [官方图像说明](https://support.google.com/flow/answer/16729550?hl=en)

## 图像同提示词对照

四组设置均为 x1、16:9，各报价 **0 点**。测试同一条中文提示，约束暮色花园、两个角色的动作、红绿蓝各一盏灯笼、弯月、紫花和「晚安」木牌。NB3 原生菜单上限 **2K**，成品 2720×1530。NB 2.1 和 Pro 的样本原图为 1376×768。每组一张，各模型质量结论仅对应本组。

| 设置 | 结果 |
|---|---|
| NB3 2K 高 | 草地、暮色和纸纹层次完整，站立机器人和挖机的轮廓清楚。三色灯笼和「晚安」准确，紫花在木凳上。质感和镜头空间适合作为关键帧。[样本](R6_samples/NB3-high-2K.jpg) |
| NB3 2K 低 | 色彩与笔触同样丰富，三灯和木牌准确，机器人变为坐姿，头灯式发光眼比高档表情简化。高档在本例的角色表情和站位更适合接镜。[样本](R6_samples/NB3-low-2K.jpg) |
| NB 2.1 高 | 更深蓝的暮色、线条偏硬，给足全景空间。挖机斗与花束叠在一起，更接近“正在摆放”的动作。三灯和木牌准确。原始像素较低。[样本](R6_samples/NB21-high.jpg) |
| NB Pro | 字样、色序和道具关系准确，但暖米色空场替代暮色花园，机器人近大、下身被裁。模型菜单标注 12 月 22 日停用。[样本](R6_samples/NBPro.jpg) |

## 音乐、音频与 Lyria

- **Flow Music 入口**。侦察项目的视频详情 → 顶栏「更多选项」→ **Flow Music**，打开单独的 `flowmusic.app`。项目生成器本身显示图片、视频和视频语音素材。项目智能体只回答项目内没有纯音频出口，它没有列出独立的 Flow Music 菜单项。[入口](R6_shots/39-flow-music-entry.png) · [录音室主页](R6_shots/40-music-landing.png)
- **能力**。官方定价页确认 Lyria、全长歌曲、配乐创作、音乐视频、分轨及 **MP3／WAV／M4A** 下载。新 session 可以文字描述风格、编制、速度和结构，可加音频参考、录音及图片参考。已有歌曲可提示修改编曲与混音、Extend、Cover、Replace，也可以批量下载 ZIP。具体 Lyria 档位、精确 30–60 秒或单独音效的可控性，本轮没有在账户内验证。[歌曲说明](https://support.google.com/flow/answer/17084348?hl=en) · [定价与格式](https://www.flowmusic.app/pricing)
- **权益**。公开价表写明 Ultra 对应 Member、每月 30,000 Music 点（约 6,000 歌、16 并发）。折算每歌约 5 Music 点，具体设置的提交前报价未读到，不能套用视频 Flow 点数。本轮经 Google 账号登录，产品另要求勾选“查看 Google One 会员及福利状态、资格、存储空间用量建议”。未授予这项额外权限，流程回到未登录页，因此没有提交音乐生成或下载样本。授权后可先做 45 秒无歌词的木琴、拨弦、软钢琴版，再做 45 秒弱节奏的长笛与钟琴版，逐条读实际报价后比较。[Ultra 权益](https://support.google.com/flow/answer/17083870?hl=en) · [授权说明](https://support.google.com/flow/answer/17083868?hl=en)

## 智能体、项目记忆与批量

测试创建 `R6 Memory QA`，内容含深青色夜景、橙黄窗灯、奶油纸纹、红围巾橘猫、左下五瓣白花与无文字。关闭卡时智能体用通用人类角色拟两镜。开卡回读为 `aria-checked="true"` 后，智能体准确重述了全部设定，生成前给两份不同提示和每镜 **0 点**报价。一次确认后产出两个不同媒体，分别中景与近景，均 2720×1530。深青夜景、橙色窗灯、围巾和左侧白花均可辨，猫的面部细节仍需统一。明确要求思考等级「高」，两张资源详情回读实际都是「中」。智能体适合提案和批量初稿，要求锁定档位的镜头用固定参数提交。生成过程中保留了项目级「始终」确认选项。测试完停用了本轮记忆卡。[记忆状态](R6_shots/13-memory-confirmed-on.png) · [提案](R6_shots/16-agent-memory-quote.png) · [批量结果](R6_shots/20-agent-batch-generated.png) · [中景](R6_samples/Agent-cat-wide.jpg) · [近景](R6_samples/Agent-cat-close.jpg) · [实际思考等级](R6_shots/50-agent-shot-close-info.png)

当前记忆卡 DOM 为 `flow-memory-section > flow-project-brief-card`。标题仍为 `div.card-header > input.card-title[aria-label="记忆标题"]`，新增空卡与两张旧卡均匹配，说明展开后为 `textarea.card-description[aria-label="记忆描述"]`。长说明折叠时可见预览与 `button.card-footer[aria-expanded="false"]`。测试给空卡加 `data-gflow-target`，Ego 可聚焦完整选择器，输入标题后 Tab 触发保存，新标题保留；后续再次打开设置也能回读。现有类名可用，故本轮没有复现此前报错。下一定位点是失败时卡片下标、`data-gflow-target` 是否在服务端返回和重渲染之间丢失、空卡数量、Ego ID／项目路由与字段是否可见。新卡默认开关状态应读 `aria-checked`；第一次测试点按将它关掉，智能体如实回报没有启用的记忆。[新增空卡](R6_shots/10-memory-new-blank.png) · [设置](R6_shots/09-agent-settings.png)

## 工具模板

| 工具 | 操作与报价证据 | 儿童动画用途 |
|---|---|---|
| Sticker Maker | 选现有透明星星 PNG → Use whole photo → 白边 1 mm、Matte → 本地 PNG 导出。已得到 **745×709、真实 alpha** 样本。导出面板还提供打印 Sheet、视频和 GIF。模板 AI 生成、变体及涂画抠图没有显示提交前点数。 | 道具、星星、标签边线和揭贴动画。透明基材可走已验证的 NB3 直出再加边。[导出设置](R6_shots/27-sticker-export.png) · [样本](R6_samples/Sticker-Maker-star-matte.png) |
| Image Extract | 帮助写明上传、拖入或选择素材后立即层分离，入口只有笼统点数提示。实际待生成前无数字报价。 | 前后景拆分、景深预演、单层透明 PNG、压平合成图。[工具说明](R6_shots/22-image-extract-help.png) |
| Shot Explorer | 已以橘猫图挂载，俯、侧、后、平移、缩放、细节、随机角度和 Fast／Pro 可见，悬停生成按钮仍只有笼统点数提示。界面提示工具内旧 NB2 请求映射到 NB2.1，旧 Pro 请求映射到 NB3。 | 作构图分镜和角度草稿，精确转身需多视图角色参考。[待提交界面](R6_shots/24-shot-explorer-preflight.png) |
| SVG Editor | 在示例手工添加 live text 图层，从 8 层变 9 层，改写并读回画布。保留可编辑文字、形状及可包含栅格的图层。Create、AI Edit、Inpaint、Outpaint、Cutout 的提交前只有笼统点数提示。 | 片头字、道具标牌、标题和构图。先手工做文字，视觉风格与项目一起检查。[编辑结果](R6_shots/31-svg-live-text.png) |
| Image Brush | 以内置印章手绘一条花卉弧，选择 Transparent，保存到当前项目后下载 **1080×1350 RGBA PNG**。Generate、Cut、Make variant 的 AI 功能没有数字报价。 | 手动布置背景装饰、纸质边框、植物图案。[操作](R6_shots/33-image-brush-local-stamps.png) · [样本](R6_samples/Image-Brush-transparent-stamps.png) |
| Collage | 在示例画布上加入内置 Mustard Washi 和 Botanical，直接 Export PNG，实得 **800×800 RGBA PNG**。AI 抠图及 Animate 未取得提交前数字报价。 | 多元素拼贴、场景构图、标签和过场模板。[画布](R6_shots/37-collage-built-in-assembly.png) · [样本](R6_samples/Collage-built-in-assembly.png) |
| 其他目录模板 | 目录还列出 Parallax Poster、Blueprint Editor、Form Fill。 | 可用于景深草图、场景布置和平面视觉，未验证输出。 |

Google 的工具帮助单列模板内的媒体扣点，并说明可能消耗点数时只显示警告横幅。工具 AI 提交需要逐项金额依据，因此缺少数值报价的 AI 操作停在准备阶段。图像主编辑器和图像超分有单独的 0 点明确依据。已对 Sticker Maker、SVG Editor、Image Brush、Collage 运行手工路径并验证导出或画布结果。[工具帮助](https://support.google.com/flow/answer/17104535?hl=en)

## 最高质量的组合

用 NB3 原生 2K、高、x4，挂已定稿的角色和场景参考挑关键帧。锁首尾构图优先用 Omni 720p 帧模式，需要两个角色或专用音色时用素材。对白场景以逐镜可辨台词和口型为准，超分前先定剪，最终镜头按交付要求统一 4K。续拍用于确有后续动作的连续长镜，剪辑与重新配声时保留独立源片、对白和原生环境声。智能体适合出分镜提案，成片档位以资源信息面板回读为准。
