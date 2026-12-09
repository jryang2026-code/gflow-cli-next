# Google Flow R2 在线侦察

2026-12-10 · Google Flow 简体中文界面 · Ego Lite 已登录会话。所有项目内操作都在新建的 [gflow-next-recon](https://flow.google.com/project/65e4c83f-d4ab-432c-b2c5-c53ea5408199) 中完成。常驻项目未打开，未运行 `gflow`，仓库源码无改动。

**实测结论**。Nano Banana 3 主编辑器可凭提示词生成真正透明的 RGBA PNG。项目内已实测一张图创建角色、保存角色名称／性格／音色，以及把该角色与上传图片同时挂到视频草稿。场景已验证为空白剪辑时间线。视频提交次数为 0，图像提交次数为 1，余额 23,952 → 23,952 点。[试验前](R2_shots/17-alpha-balance-before.png) · [最终余额](R2_shots/53-final-balance.png)

## 1. 模型与报价

### 图像

入口为主提示框右侧设置 →「图片」→「选择模型系列」。以下是本账户菜单的全部型号。Imagen 和不带后缀的 Nano Banana 2 未出现在该菜单。四款均可选 x1–x4，且各自的宽高比菜单均显示 14 项。

| 型号 | 分辨率与思考等级 | 报价抽查 |
|---|---|---|
| Nano Banana 3 | 1K、2K。思考等级低／中／高 | x1 的 1K、2K 均 0 点。2K x4 为 0 点 |
| Nano Banana 2.1 | 低／中／高。面板无分辨率选择 | x1、x4 均 0 点 |
| Nano Banana 2 Lite | 面板无分辨率或思考等级选择 | x1、x4 均 0 点 |
| Nano Banana Pro | 面板无分辨率或思考等级选择。菜单标注「将于 12月22日停用」 | x1、x4 均 0 点 |

宽高比为 8:1、4:1、21:9、16:9、3:2、4:3、5:4、1:8、1:4、9:16、2:3、3:4、4:5、1:1。比率为菜单可选值，逐个提交后是否保留该宽高比未测。[图像设置](R2_shots/01-image-settings.png) · [模型菜单](R2_shots/02-image-models.png) · [宽高比菜单](R2_shots/03-image-aspects.png)

### 视频

入口为同一设置 →「视频」→「帧」或「素材」。两个模式的菜单均展示下表三项，均可选 16:9／9:16 与 x1–x4。计价以 16:9 逐档读取，两个模式结果一致。早期 Omni、Omni 1.2 非 Flash 型号及 Veo 的 Fast／Quality 等版本未出现在这两个菜单。[帧模式模型](R2_shots/04-video-models.png) · [素材模式模型](R2_shots/05-video-ingredients-models.png)

| 型号 | 时长与分辨率 | x1 点数报价 | x4 抽查 |
|---|---|---|---|
| Omni 1.2 Flash | 3–15 秒，步长 1 秒。360p／720p | 逐秒见下表 | 720p 15 秒为 240 点 |
| Veo 3.1 - Lite | 4／6／8 秒。摘要显示 720p，无分辨率切换 | 三档均 5 点 | 8 秒为 20 点 |
| Veo 3.1 - Lite [Lower Priority] | 4／6／8 秒。摘要显示 720p，无分辨率切换 | 三档均 0 点 | 8 秒为 0 点 |

| 时长（秒） | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Omni 360p（点／条） | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 12 | 14 | 16 | 18 | 20 |
| Omni 720p（点／条） | 9 | 12 | 15 | 18 | 21 | 24 | 27 | 30 | 36 | 42 | 48 | 54 | 60 |

对 Omni 可用 3–10 秒首段计价、11–15 秒第二段计价描述这次报价。360p 在 10 秒之后每多一秒加 2 点，720p 每多一秒加 6 点。切换设置时 CDP 窗口内没有报价 RPC。项目加载时观察到模型目录 `HTrJv` 和可用性读 `yBhWQ`。报价随账户、型号和设置变化，表中数据是此次账户会话的界面报价。

## 2. Nano Banana 3 透明背景、图层与局部编辑

### 主编辑器透明 PNG，已测文件

在主编辑器选择 Nano Banana 3、1K、1:1、x1，输入单个橙色五角星贴纸的提示词，明确要求真实 alpha 通道及无白底、无棋盘格图案。界面报价 **0 点**。提交后界面先显示「异常活动」与「本次生成不计费」，随后项目复查时出现同次生成结果。期间没有再次提交。下载菜单选择「1K 原始大小」，最终仍为 **23,952 点**。[0 点报价](R2_shots/16-alpha-quote-zero.png) · [初次状态](R2_shots/18-alpha-attempt-refused.png) · [成品预览](R2_shots/51-alpha-final-status.png) · [原图下载入口](R2_shots/52-alpha-download-options.png)

下载原文件为 **1024×1024、每通道 8 位 RGBA PNG**。四角 alpha 都是 0。像素计数为 883,273 个全透明、6,403 个半透明、158,900 个不透明。实际结果是一张平面 PNG。[实验原图](R2_shots/alpha-original.png)

### Flow Tools 图层提取

项目「工具 → 模板 → Nano Banana 3 tools」下可见 SVG Editor、Image Extract、Parallax Poster、Blueprint Editor、Image Brush、Collage、Sticker Maker、Form Fill。打开模板后会在侦察项目的工具栏出现一个工具实例。工具框架显示「此工具可能会消耗点数」。[模板目录](R2_shots/08-tools-templates.png)

- **Image Extract** 内置帮助确认，选择 Flow 图、拖图或上传后会自动分离成可编辑的 3D 深度图层。可重排、拆分、合并、替换图层媒体、用提示词改层、切换版本，调整不透明度、羽化、缩放、深度和 2D／3D 视图。帮助列出的输出是通过 Export 保存或下载压平图，或悬停单层下载透明 PNG。本轮停在导览，未取得工具生成文件、实际报价或分层工程文件。[Image Extract 帮助](R2_shots/12-image-extract-help.png)
- **SVG Editor** 的模板用途为把图片转成 SVG 图层。打开可见示例画布。**Sticker Maker** 的模板文案明确写了透明背景贴纸，本轮该工具实例出现加载错误。未提交转换或贴纸生成。[SVG Editor](R2_shots/14-svg-editor-loaded.png) · [模板目录](R2_shots/08-tools-templates.png)
- **局部编辑** 已在上传的机器人图里看到原生编辑器自动列出 Character、Shirt、Face、Left eye、Right eye 等可选对象。点击 Face 后出现对象级「编辑／提取／颜色／移除」和「请描述对face进行的更改」提示框。详情页另有裁剪、修改和添加动画效果。对象点选已实测，编辑／提取／动画效果停在入口，未发起处理。[原生编辑器](R2_shots/48-native-image-editor-loaded.png) · [对象选择与工具](R2_shots/49-native-object-selection.png)
- **多参考** 已在 Nano Banana 3 草稿看到角色与图片同时挂载。从视频「素材」切回图片，两个素材仍保留。本轮未逐一填满上限。仓库前次实测记录 Nano Banana 3 的图片引用上限为 14，15 个 UI 素材中提交只序列化首 14 个。Nano Banana 2.1／Pro 的既有上限为 10，2 Lite 的实际值在现有实现中仍标为未测。[双素材图片草稿](R2_shots/46-image-reference-state.png) · [既有图像上限记录](../../docs/USAGE.md#image-models) · [模型上限源码注释](../../src/gflow_cli/api/image.py#L423)

## 3. 角色、素材库与场景

### 角色

- 空项目的「角色」进入「新角色」。顶栏「添加媒体 → 创建角色」是另一入口。可以输入角色描述并从示例提示开始，也可选「上传」或「从项目中添加」。本轮任选一张原创人像即可创建实体，无须预填名字或描述。上传后进入有「人像」和「生成全身像」的编辑页。全身像入口有生成动作，本轮未触发，故只验证了最少 1 张人像。[新角色](R2_shots/20-characters.png) · [已有一张参考图的角色](R2_shots/40-character-editor.png)
- 实际保存了名称 `R2 Orange Bot`、可选性格说明及预设语音 Charon。语音对话框有声音检索、预览、最长 120 字的示例台词输入、自定义演绎风格和「添加到角色」。已提交预设音色绑定，未生成预览。性格字段提示供 Flow 智能体创作场景时参考。[语音选择器](R2_shots/41-character-voices.png) · [保存后的角色](R2_shots/42-character-saved-fields.png)
- **视频挂载已测**。主编辑器 → 视频 → 素材。在提示框输入 `@`，选择 `R2 Orange Bot`，编辑器插入不可直接编辑的内联提及节点，且在上方显示素材槽。通过「添加素材 → 上传的内容」追加一张 PNG，角色与图片同时挂载。运行时提示框 DOM 是 `ProseMirror`。旧文档记录的 Slate 选择器在本轮没有匹配，需要更新选择器假设。[角色选择器](R2_shots/43-character-at-picker.png) · [角色提及](R2_shots/44-video-character-chip.png) · [视频双素材](R2_shots/45-video-two-references.png)
- **跨项目入口**。角色、场景的可用素材选择框内有「选择项目」下拉，本轮在角色引用选择器看到 4 个项目选项。具体能否把其他项目的角色直接绑定进目标项目、是否复制实体及音色，本轮停在项目选择器。历史视频参考上限为 Omni 1.2 Flash 7 张、两种 Veo 3.1 Lite 3 张。该记录针对图片参考，角色是否共用限额本轮未测。[历史视频引用上限](../../src/gflow_cli/api/video.py#L163)

### 素材库、场景与风格

- 左侧有「库」及「创建集合」，可按图片、角色、场景、上传内容等类别查看项目素材。点击创建集合会出现一个未命名的集合及内联重命名框。风格在本轮见到两个入口，即以图像作为素材，或由智能体的项目记忆保存风格说明与参考图。另有独立的工具模板目录。[媒体添加菜单](R2_shots/24-project-add-menu.png) · [素材集合](R2_shots/54-library-collection-form.png)
- 「场景」侧栏筛出剪辑场景。顶栏「添加媒体 → 新建场景」无需名称、参考图或现成视频，即可创建并打开一个空白时间线。编辑器提供可编辑标题、宽高比、预览静音、播放、上下片段、缩放、历史和场景下载入口。时间线「添加片段」打开可切换项目的选择器，类别包括「视频」「上传的内容」。选片段后才能进入下方 Omni 1.2 Flash 的编辑提示框。[场景时间线](R2_shots/27-scene-timeline.png) · [添加片段](R2_shots/28-scene-add-clips.png)

## 4. 精细调度

| 能力 | 本轮观察 |
|---|---|
| 首尾帧 | 视频「帧」模式分别提供「开始」「结束」和「交换第一帧和最后一帧」。两侧均打开图片／上传内容选择器，可切换素材来源项目。[首尾帧控件](R2_shots/35-frame-attachment-empty.png) · [首帧素材选择](R2_shots/36-first-frame-picker.png) |
| 视频素材 | 「素材」模式的 + 面板分图片、视频、角色、上传内容。输入 `@` 可开同类素材选择器，已验证角色与图片一起挂上草稿。[素材面板](R2_shots/38-video-ingredients-picker.png) |
| Extend 与视频编辑 | 场景时间线接受现有片段，空白时编辑提示为「选择要编辑的片段」。本轮未放入视频及提交。已有协议记录为 Extend `fZytfe`、视频编辑 `jIps6`。[历史 RPC 索引](../../docs/FLOW_WIRE_RPCS.md) |
| 镜头控制 | 所测主视频设置包括模式、比例、模型、时长、分辨率和数量，未见独立的运镜控件。工具模板存在以改变视角为用途的 Shot Explorer。镜头指令的效果需要观察生成成品。 |
| 音频与台词 | 角色可保存预设音色，预览界面包含示例台词与演绎风格。主视频设置面板未见独立音轨、台词编辑开关。空白场景时间线显示预览静音。台词、配音继承及同步效果本轮未生成验证。[角色语音](R2_shots/41-character-voices.png) |
| 项目 brief | 「Flow 智能体 → 智能体设置 → 记忆 → 新增」。支持标题、说明、图片／角色参考和启用开关。实际创建、键盘编辑说明并停用 `R2 recon brief`。设置另有图片／视频默认值和「生成前先确认」选项。侦察后已恢复普通媒体模式。[智能体设置](R2_shots/30-agent-settings.png) · [参考选择器](R2_shots/33-memory-reference-picker.png) |
| 批量 | 已测单提示词 x1–x4 以及按数量合计的视频报价。在本轮设置和项目菜单里未看到多提示词批量导入。 |

## 5. 本轮网络证据

使用 Ego Lite `page.cdp("Network.enable")` 和缓冲事件被动记录。下列主机路径均为 `POST https://flow.google.com/_/AiSandboxAngularFrontend/data/batchexecute`。表中是解码后的单个 `f.req` 内层数组。脱敏记号 `S` 为字符串、`N` 为数值、`P` 为 `projects/<UUID>`、`U` 为 UUID。只保留操作相关骨架；未存原始 HAR、请求头、授权参数、文件字节和签名素材链接。UI 点击与 RPC 同窗口出现只说明时序，角色单字段写入等能单独触发的操作另有实际点按证据。

| 操作 | 本轮观察到的 RPC 及请求骨架 |
|---|---|
| 新建项目 | `jHPbke [S,[null,[S]],[null,N]]` |
| 在项目标题框回车重命名 | `o8DA4 [P,[S],[[S]],[null,N]]` |
| 项目加载 | `HTrJv []`、`yBhWQ []`、`Zzl0ze [P,null,null,null,[N]]`。同窗口还见 `UpteDb [S,N,null,N,null,null,[N]]`、`ngNC2 [S]`、`mrlkwd [U]` |
| 余额读取 | `nzlxg []`。项目导航／资源切换窗口均见读余额 |
| 进入工具模板 | `ZLaYcd [S]`。工具库加载期间见 `tRARke []`。实际工具运行的 RPC 本轮未产生 |
| 新角色收到上传的人像 | `C4BZMd [[U,null,null,[N,S,[]]]]`。打开「从项目中添加」期间见 `orwuxb []` |
| 分别保存角色姓名、性格和语音 | 姓名 `rzMKMb [[U,U,null,[null,S]],[[S]]]`。性格 `rzMKMb [[U,U,null,[null,null,[null,null,S]]],[[S]]]`。预设语音 `rzMKMb [[U,U,null,[null,null,[null,[[null,S]]]]],[[S]]]` |
| 通用上传 PNG | `maseQ [[null,N,null,null,null,U],S,S,N,null,null,null,null,S,null,U,U]` |
| 角色及上传图片选择器加载 | 可见 `as29s [U,null,[N]]`。打开上传类别期间另见 `UpteDb [S,N,null,N,null,null,[N]]`。点选提及、挂载角色或媒体时未观察到额外 RPC |
| 新建空白场景 | `rqZuUc [P,null,null,null,N]`。随后进入 `/project/<id>/scene/<id>`。打开空时间线的「添加片段」面板未观察到额外 RPC |
| 切换智能体 | `DA4VGb [[null,null,null,null,null,null,null,null,null,null,null,N],[[S]]]`。设置开启后的后台读写也见同 ID 的相邻槽位变体 |
| 写入并停用记忆卡 | `Kcr7Ub [P,[null,[N,[[U,S,S,N]]]],[[S]]]`。仅有标题时描述槽为 `null`。停用后观察到 `[P,[null,[null,[[U,S,S]]]],[[S]]]` |
| 复查透明图、下载原图 | 点击结果详情期间见 `CsdYNb [U]` 和 `nzlxg []`。点击原尺寸下载见 `as29s [U]`。唯一图像提交已获得成品，CDP 在点击窗口未捕到提交请求 |
| 设置、宽高比、首尾帧面板、@ 选择、本地图片对象选择 | 在对应操作窗口内未观察到额外报价或写入 RPC；因此这里没有为这些本地操作指定端点 |

历史文档已记录生成端点 `ogiZ0b`、`YhhmEf`、`eb1hJf`、`nprQif`、`MZZa6b`、`fZytfe`、`jIps6`，包含当时请求体指纹及其适用场景。本轮没有重新测量这些提交体。角色和素材的提及序列化可对照既有 `referenceEntities`／`referenceImages`，本轮直接验证到的是 ProseMirror 提及与素材槽，未记录视频生成载荷。[历史 RPC 表](../../docs/FLOW_WIRE_RPCS.md) · [历史角色协议](../../docs/CHARACTER_RECON.md) · [历史 @ 引用序列化](../../docs/ASSET_TAGGING_RECON.md#3-wire-serialization-verdict-verified--h1)

本次保留了侦察项目、空白场景、测试角色、原图、原创参考素材、工具实例、一个空集合和停用的记忆卡，以便复查。浏览器标签已关闭。
