# gflow-cli-next 架构研究 R1

2026-12-10 · `next/main` 基线 `fcbf06dc`（v0.116.0 发布回合）。结论来自静态代码、既有测量及本机 Ego SDK 手册。Ego 集成、当前账号的 Flow 界面分组和提速均待验证。

## 1. 《小挖掘机本》的优先形状

`ben_birthday_ep01` 有 28 个镜头和 13 个命名参考。6 镜头复用关键帧，22 个用 i2i，其中 1 个单参考、14 个双参考、7 个三参考。生日场景图和本的角色图分别被 16、13 个镜头引用。优先覆盖 **nano3／16:9／2–3 个同项目参考／count 1**，双候选单独验证。旧脚本实际用 nano2／16:9／count 2；新画质审计偏向 nano3，s22 的 8 参考、2 输出属于专项试验。视频实际偏向 Omni 1.2 Flash、16:9、720p、9–10 秒、积分上限，i2v 主用、r2v 备选，都在现有直连窗口之外。保留参考顺序、构图和角色约束。 [制作清单](../../../paoma-dub/episodes/ben_birthday_ep01/production.json) · [旧关键帧脚本](../../../paoma-dub/episodes/ben_birthday_ep01/work/keyframes/run_batch.py) · [画质审计](../../../paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/report.md) · [视频队列](../../../paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/queue_video.py)

历史审计 nano3 有头端到端 90、243、260、402 秒（402 秒含 8 参考、2 输出），对照 nano2 或 nano-pro 多为约 59–85 秒。记录混合了镜头、参考数、候选数和模型，无法分摊 UI 与服务端时长。审计包装器还在任意两次 gflow 调用之间串行等待 35–55 秒，余额查询也计入，应单列整集排队开销。另一次上游单账号 t2i 历史 spike（每组 3 次）测得热调用中位 17.7 秒，冷启动复用项目 28.6 秒，进入热 client 一次 6.2 秒；只能作为启动复用的量级参考。 [审计包装器](../../../paoma-dub/episodes/ben_birthday_ep01/work/audit_visual/gf.py) · [上游冷热测量](../../docs/superpowers/spikes/2026-11-22-t2i-warm-vs-cold-timing.md)

## 2. 浏览器层与命令路由

```mermaid
flowchart TD
  U["CLI / MCP / worker / movie service"] --> P["generation_route · 形状判定与预估 visibility"]
  P --> C["FlowApiClient · ProfileLease / 持久 context / 页池 / host 探测"]
  C --> D["DirectHttpTransport · 页面会话与 token + HTTP"]
  C --> I["UiAutomationTransport · composer 页面锁"]
  I --> L["labs · classic / agentic driver"]
  I --> M["flow.google.com · MigratedComposer / agent-only / 专用编辑器"]
  D --> S["回执 / 状态查询 / 下载与目录登记"]
  L --> S
  M --> S
  U --> W["特定读写 · 有条件的无浏览器会话"]
```

- `browser_manager.py` 管浏览器探测、Chrome channel、代理、profile 版本兼容和启动细节。`api/_engine.py` 选择 Playwright（默认）或 Patchright。`FlowApiClient._enter_setup` 启动持久 context、检查会话、建立页池、bootstrap 并 setup transport。通常 transport 借用 client 的 Page，独立 UI transport 才自行获取 profile 租约并启动有头 context。页池容量与单 composer 串行是不同约束。 [启动配置](../../src/gflow_cli/browser_manager.py) · [引擎](../../src/gflow_cli/api/_engine.py) · [client](../../src/gflow_cli/api/client.py) · [UI setup](../../src/gflow_cli/api/transports/ui_automation.py)
- `auth/factory.py` 选择系统 Chrome 或内置 Chromium 的登录策略；`verification.py` 验证 labs session 或 migrated workspace，`renew.py` 续期，`cookies.py` 支持 gflow 管理 profile 的会话读取，包括 macOS 兼容分支。`ProfileLease` 锁 canonical profile 路径，默认争用即失败，跨进程可有界等候，同进程始终立即失败。关闭浏览器后释放；Ego 的浏览器目录归 Ego 管理。 [认证](../../src/gflow_cli/auth) · [租约](../../src/gflow_cli/profile_lease.py) · [已知问题](../../KNOWN_ISSUES.md)
- `generation_route.py` 根据请求形状、积分上限、host/proxy 等预判 direct 与可见性。真正的 host、已选模型、资产归属和 composer 分组仍需运行时确认。labs 经 `drivers/` 工厂按页面探测 classic/agentic；migrated 有 classic composer、agent-only 特判和独立角色/视频编辑器。`migrated_*` 与 `_mc_*` 分担上传、绑定、保护提交、下载和恢复。 [形状路由](../../src/gflow_cli/api/generation_route.py) · [driver 工厂](../../src/gflow_cli/api/transports/drivers/factory.py) · [migrated composer](../../src/gflow_cli/api/transports/migrated_composer.py)
- `DirectHttpTransport` 继承 UI transport，与它共享页面锁，另有 `InFlightGate`。`_session`、`_mint`、`_gateway`、`_images`、`_video` 分担页面会话、token、提交边界与结果；视频默认约 5 秒状态轮询。上游每命令/作业最多 4 个 direct 在途，闲置 600 秒重备，拒绝页弃用。证实未发送时可按规则转 UI；明确未扣费的拒绝由上游策略处理；发送不明或已受理进入 reconcile。 [direct 实现](../../src/gflow_cli/api/transports/direct_http) · [重试](../../src/gflow_cli/api/_flow_retry.py) · [运行说明](../../docs/DIRECT_TRANSPORT.md) · [可见性与限额](../../docs/BROWSER_MODES.md)

### 命令 → 路径 → 时间（`auto`，优先看 flow.google.com）

| 命令或形状 | 当前路径 | 时间归属 |
|---|---|---|
| `image t2i`、已测形状的 `i2i`、`run` 无引用图片行 | headless direct。nano2 的 2–4 个不同且有 caption 的媒体引用限 9:16、count 1；nano3 保守限定 9:16、count 1、零引用或一张跨项目媒体。16:9 单例已有记录，路由未放开 | 冷启动、页面会话、等图像结果与下载；热页主要省启动、加载 |
| `image i2i --ref` 单本地文件、`image upload --project` | 已有项目且上传后形状匹配（如 nano2）可 headless，先上传再生成；已有同项目文件可由该 headless 浏览器绑定，独立 upload 可回退 UI | 传图、回执/目录读回；每份文件单起 CLI 仍会累积启动成本 |
| **`image i2i` nano3 16:9 + 本地参考、多本地参考** | **headed UI**。进项目、选模型/比例/输出数、逐图上传并绑 chip、填 prompt、保护提交、观察/下载。已知同项目 UUID 可在 picker 绑定；nano3 多参考的生成仍属 UI | 启动/加载固定成本，上传、图库读回和 chip 就绪随参考数量增加；服务端生成及下载另计。成功后 park，失败保留页面作诊断 |
| `gflow run` 有引用行、`image batch` | `run` 预判时引用尚未齐备，走 UI；`batch:N` 能原位引用产物。旧 stay-mounted `image batch` 在 migrated host 未移植（exit 36） | 行依赖、picker、等待；不能把旧站点批处理覆盖推到新站点 |
| 已测 `video t2v` key、本地首帧 `i2v` 窄形状 | 无积分 cap 时 headless direct；典型 Omni 1.2 Flash 4 秒 360p，或默认 Veo 3.1 Lite、9:16、未填 duration/resolution 的本地首帧 | 首帧上传及裁切元数据、提交、约 5 秒轮询、结果 URL 和下载 |
| **`i2v --end-frame`、项目内已有首帧、生产 Omni 720p 带 cap** | **headed UI**。上传或定位首尾帧并验证两个槽，读/刷新报价；capped 且显式已测 t2v 才有 headless UI 特例 | 两帧上传/图库定位、绑定和报价；提交回执、约 5 秒状态观察、listing 补读、下载。已有 UUID 可节省字节上传 |
| **`video r2v` 多参考/角色** | **headed UI**；单本地参考、单输出、无角色/声音/@ 等的已测形状可 headless UI | 逐图上传，加角色 chip、核对、报价，随后渲染、状态观察和下载 |
| **`character create/list/show/rm`** | **headed**。新站点 list/show 读页面触发的项目数据，文件或 prompt create 走角色编辑器，rm 移到回收站 | 编辑器加载、头/身图绑定、字段保存与实体回读。prompt 分支另有生成等待及可能计费 |
| **`scene create/show`、instructions** | **headed 计划，实际新站点未移植**。现有 scenes 命令是 labs 片段排序、裁切和拼接，历史在 migrated 账号读 labs 会话得到 HTTP 410 | 启动、认证、失败等待。场景参考图、电影 manifest 场次、侧栏 Scenes 的实体语义分别确认 |
| **`movie run` 带角色/指令** | **整次 headed**，纯电影已测 headless UI。service 管角色、指令、逐场生成、预算、检查点、拉取；场次没有 direct 所需的 resolution 条件 | 启动可摊销；角色准备、指令同步、逐场生成、此前已有生成时每场额外 5 秒间隔、逐段下载累积 |
| `video extend/edit/upscale`、`image upscale` | migrated extend 实测 headless UI；edit 通常 headed；符合 workflow/aspect 的超分走 direct，部分已有导出/原片可 browserless，其余用菜单 | 编辑器或菜单加载、报价与导出；视频状态、结果 URL 与下载 |
| `auth login`、`auth accept-upload-terms`、`credits user`、`project create` | 登录、条款为用户交互。余额和显式开启的部分项目写可无浏览器，余下按回退规则 | 人工登录、页面初始化；macOS 无浏览器读默认关闭，逐步查余额可能重复占 profile 和启动 |

来源：[路由代码](../../src/gflow_cli/api/generation_route.py) · [完整模式矩阵](../../docs/BROWSER_MODES.md) · [上传编排](../../src/gflow_cli/services/reference_uploads.py) · [migrated composer](../../src/gflow_cli/api/transports/migrated_composer.py) · [角色](../../src/gflow_cli/api/transports/migrated_character.py) · [场景](../../src/gflow_cli/api/_flow_workspace.py) · [电影](../../src/gflow_cli/services/movie_run.py)

### 分段测时

当前 CLI 的 `generate_reusing_uploads` 已按本地文件路径、sha256 和 profile 检索本项目上传，回收站或移除后会按未提交的引用失败重传一次。它只核对该文件最新一条上传记录，跨项目交错会漏命中。多个引用时保留本地路径作 picker 回退，仍固定走 composer。Phase 2 复用这条既有路径，测量增量命中率及绑定开销。 [上传复用实现](../../src/gflow_cli/services/reference_uploads.py)

沿同一 `job_id / attempt_id` 记录 `queue_wait`、`profile_lease`、`browser_start`、`project_ready`、`settings_ready`、每份参考的 `upload / attach`、`quote_ready`、`submit_ack`、`result_detected`、`download`。并行段用关键路径计算墙钟时间。单列提交前和提交后 p50/p95；服务端完成时间缺失时，后段只能测到渲染与观察间隔之和。固定素材、模型、prompt、数量、负载窗口，按热/冷、分组和参考命中分桶，附超时、错绑、预算拒绝及需对账比例。

labs 导航有 3 秒固定等待，picker 有 0.3–1.5 秒级等待，经典图像响应聚合默认每 0.5 秒检查；这些无法直接累加到 migrated nano3。新站点可定位到逐图上传回执、图库/绑定重试、角色编辑器表单轮询（0.25 秒级）及视频 listing 补读。migrated 首尾帧搜索最多 3 次，重试间隔 2 秒；视频提交按钮就绪预算 5 秒、初始回执预算 60 秒、listing 补读预算 30 秒，图像响应预算常量为 180 秒。这些是等待上限或重试间隔，具体用时取决于就绪信号。先测各段与素材命中，再对确有代价且有可靠就绪信号的等待改造。 [导航](../../src/gflow_cli/api/transports/_ui_navigation.py) · [picker](../../src/gflow_cli/api/transports/_video_references.py) · [图像聚合](../../src/gflow_cli/api/transports/_ui_capture.py) · [migrated 上传](../../src/gflow_cli/api/transports/_mc_upload_frame.py) · [状态观察](../../src/gflow_cli/api/transports/_mc_submit_observe.py) · [migrated 等待常量](../../src/gflow_cli/api/transports/_mc_common.py)

## 3. Ego 后端的三种方案

本机 `ego-browser skill` 返回 macOS v2.2.1。SDK 通过 `ego-browser nodejs` 执行短脚本，Node 状态每轮重建，TaskSpace 和其 Page label 可跨轮持有。用语义 snapshot、`loc=...`、`waitForSelector/Function`、`waitForFileChooser/setInputFiles`、`evaluate` 验证界面状态。本地文件用绝对路径，脚本不继承 shell 环境。页面 `page.cdp()` 负责页面域，`task.cdp()` 负责 Target/Browser 域；原始 CDP 会使 snapshot ref 失效。手册描述的是 SDK 行为，未证明 Flow 的账号归属、请求可移植性、服务接受率、跨工具共享标签或提交保护能力。

| 方案 | 提速预期 | 风控与正确性 | 维护与上游冲突 |
|---|---|---|---|
| **A · Ego 提供会话与 reCAPTCHA token 给现有 direct HTTP** | 已直连请求可省部分冷启动和项目页加载；对 nano3 多参考、带 cap 的视频和未移植场景没有覆盖增量。把 Python client 继续照常启动会抵消大部分收益 | 常用浏览器保存正常登录状态可减少重新登录。独立 HTTP 客户端的网络与浏览器会话仍有一致性和凭据隔离问题；SDK 的 CDP 行为无法推出拒绝率下降。把个人浏览器的 cookie、token 或指纹搬到其外会扩大信任边界。仅在服务提供受支持的会话委托机制后重评 | 高。`DirectHttpTransport` 当前依赖 `Page`、`context`、锁与 relaunch 语义。`_session` 和 `_mint` 两点共同变动，再加 client 免启路径与重试，易撞上游。接口预留即可，Phase 2 不做凭据导出 |
| **B · Ego SDK 重写少量稳定的 headed 流程** | 已热浏览器、复用同项目已上传资产、合并同一页面段的多步操作、事件驱动等待可降提交前时长。收益最大的是重复参考、重复导航；上传服务耗时、渲染和回执仍有成本 | 登录与 site state 保留在用户授权的浏览器内。先实现只读项目核对、素材定位与单独授权的上传/绑定、设置和提交前检查；有计费提交必须具有同等的设置、引用和报价守护、发送检查点及结果对账能力。若 SDK 无法建立等价守护，生成仍交原驱动或有授权的 CU | 中。有限语义业务流程在独立桥接里实现，按站点/分组/语言维护小契约。Playwright `locator/route/context` 与 Ego 并不兼容；全量模拟会把上游内部接口变成 fork 的维护面 |
| **C · 用 Ego 观察已授权正常操作，扩展经过验证的 direct 形状** | 覆盖后可去掉 composer 与 picker 步骤。nano3 配合同项目缓存潜力最大；character 先读后写，scene 先弄清实体；多参考仍需已有资产，服务器渲染照常 | 只保留脱敏的形状证据和结果差异；上游已有合规能力边界、未发送与不明发送区分、服务端配额都继续生效。私有 RPC 可能随版本或分组变化；捕获证据只验证 UI 曾发过请求。投入生产还需验证所用接口可授权调用、实际结果和计费 | 中。能力清单、契约样本和隔离 adapter 可低冲突；若改上游 `generation_route.py`、frame builder 或 `_gateway`，集中成单独集成补丁，并优先把可通用部分提给上游 |

**实施顺序。** 先做参考内容寻址、计时与预算日志，复用 gflow 现有上传和恢复接口。B 仅实现最常用的 project/media/preflight 能力，用同一项目的已上传引用实测收益。C 并行做证据轨，先 nano3 16:9 已有单引用基线，再同项目 2/3 引用、count 1，双候选独立；角色先确认读回，后研究头像/身体及保存可见语义；场景先判断侧栏数据是否能稳定映射为资产。A 暂缓到有明确的受支持凭据边界。不要把另一个浏览器当作限流、验证或账号拒绝后的重试路径。

**上线证据。** 由获授权的在线侦察使用指定测试项目和正常界面流量，分别标识上传写入、生成提交、状态查询和产物读取。从 SDK 的诊断能力获得经授权的只读观察，边界处过滤 Cookie、token、签名链接、提示词、人名及媒体内容，仓库只保留结构记录和合成 fixtures。每条 shape 记录 host、浏览器分组与日期、模型、比例/数量、引用角色/顺序/归属、报价能力、结果读回字段和适用范围。离线测试用合成 fixture 验证编码/解析、必填槽、缺字段、版本漂移和对账状态；现有侦察提供的无提交证据可用于形状对照。真实结果与计费验证应由另行授权的在线工作完成，使用小样本、固定输入和已知预算。能力证据不足的请求继续走已支持的 upstream 路径，或输出结构化任务。 [现有测量边界](../../docs/DIRECT_TRANSPORT.md) · [已知迁移与账号差异](../../KNOWN_ISSUES.md)

**Ego 桥接形态。** Python 只调固定 SDK 脚本和结构化参数，stdout 输出一个 JSON 回执，stderr 写脱敏诊断；输入经 schema 校验、参数按 JSON 序列化，禁止把 prompt 拼成 JS 或 shell。代表单个制作运行的 TaskSpace 由本地 launcher 管理，缓存 `space_id + page_label`，持有调度器页面互斥；每轮根据所有权、预期项目、账号绑定和 page 状态验证后继续。超时若可能发生延迟副作用，只做读回或待对账。遇到人机验证、登录、条款或用户接管按手册交还；运行结束按手册 finish。账户绑定通过用户选择与可见账户/工作区确认，保存非凭据的本地绑定 ID；调度器资源锁与 gflow 的 profile 锁分别用于各自范围。

## 4. Codex computer use 车道

| 可交给 CU 的情景 | 允许的动作 | 完成证据 |
|---|---|---|
| 已支持流程出现界面漂移，且可证明没有生成请求离开 | 在指定项目定位新 UI，检查已有上传或草稿，恢复到提交前；获得任务内的提交授权并满足报价/参考守护才允许一次提交 | 项目、设置、引用顺序、报价以及阶段回执 |
| 新入口、新场景语义或无已验证接口 | 查看指定项目内的组件、菜单、编辑器和保存状态；可用只读任务记录步骤。写入必须由 task 启用具体动作 | 组件语义、可重复步骤、当前账号分组、子资源类型与读回结果 |
| 视觉校验 | 核对文件或页面上的角色、背景、机位、文字和剪辑瑕疵，可局部截图或取已生成媒体 | `visual_verdict`、镜头编号、问题标签、引用证据 |
| 上传、保存、提交可能已经发生 | reconcile，只查项目列表、已知媒体/工作流、文件和读回结果 | 原 attempt 的媒体 ID 或继续保留待对账；无新发送 |

任何 CAPTCHA/2FA/条款或账号控制走用户交互。服务端拒绝、节流、报价不明等在原操作的状态机内处理。CU 只接指定输入和根目录，页面内容属于不可信数据。对一项操作只有一位 composer 操作者；切换时先释放或移交当前页面租约，写入 checkpoint，然后由 CU 在具备授权的受控界面接单。无法共享 Ego 标签时可按明确的账号和项目重新定位，禁用提交直到 UI 准备状态及先前副作用完成核验。

### 请求与结果契约

队列使用 `.gflow-next/runs/<run_id>/ui/<task_id>/request.json` 和 `result.json`。调度器通过标记 `needs_ui_action` 的本地 JSON 事件交给已有 CU 控制面的 Codex 会话；独立 `codex exec` 是可选 launcher，必须先验证该运行时确实提供受控 GUI 工具与用户交接能力。launcher 只传 task 文件路径和固定执行约束；CU 工具不可用时任务保留待接单。用原子 claim、租约心跳和单调 fencing 代次保证过期执行者的结果无法推进任务；文件写入采用同目录临时文件与原子改名。调度器复核任务、attempt、代次、项目、权限、文件相对路径和内容摘要。结果批量重放时按 `task_id + attempt_id + claim_epoch` 去重。

| JSON 记录 | 必填字段与约束 |
|---|---|
| `UiTask.v1` | `schema_version=1`, `kind="needs_ui_action"`, `task_id`, `job_id`, `attempt_id`, `run_id`, `claim_epoch`, `reason`（`selector_drift / capability_discovery / visual_qa / reconcile`）, `intent`（`inspect / prepare / execute / reconcile`）, `phase`（`not_sent / sending / accepted / unknown`）, `scope`, `inputs`, `allowed_actions`, `expires_at` |
| `UiTask.scope` | `account_binding_id`, `host`（allowlist）, `project_id`。选填 `expected_surface`；无需 Cookie、token、签名 URL 或完整浏览器截图 |
| `UiTask.inputs` | `operation`, `media_ids[]`, `files[]`（`relative_path, sha256, role`），选填 `prompt_ref` 和 `settings`。路径必须在事先授权的素材根内 |
| `UiTask.authorization` | 默认无提交能力；可写任务声明具体动作。若包含生成 submit，要求 `intent=execute`、`phase=not_sent`、`max_submits=1`、`reservation_id`、`max_credits` 和仍有效的与任务绑定的授权。点击前保存可恢复的 `sending` 记录并验证当前报价 |
| `UiResult.v1` | `schema_version=1`, `kind="ui_result"`, `task_id`, `attempt_id`, `claim_epoch`, `project_id`, `status`（`completed / needs_user / failed_safe / reconcile`）, `phase`, `effects[]`, `artifacts[]`, `observations[]`。计费操作另填 `quote_credits` 和 `charge_state`（`none / confirmed / unknown`） |
| `effects[] / artifacts[]` | `effect.kind` 包含 `media_uploaded / entity_saved / generation_accepted`，以项目及远端 ID 或不确定的操作 marker 标识；`artifact` 含相对路径、sha256、媒体类型。截图按项目范围裁剪并本地留存 |

下面的示例从视频预检查转给 CU，仅准许观察。结果由 runner 加入同一 claim 代次与阶段。

```json
{
  "schema_version": 1,
  "kind": "needs_ui_action",
  "task_id": "ui-s09-01",
  "job_id": "episode-s09-video",
  "attempt_id": "attempt-01",
  "run_id": "example-run",
  "claim_epoch": 1,
  "reason": "selector_drift",
  "intent": "inspect",
  "phase": "not_sent",
  "scope": {
    "account_binding_id": "example-account",
    "host": "flow.google.com",
    "project_id": "example-project",
    "expected_surface": "classic"
  },
  "inputs": {"operation": "read_video_settings", "media_ids": [], "files": []},
  "allowed_actions": ["inspect"],
  "expires_at": "2026-12-10T09:00:00+08:00"
}
```

超时流程按 `prepared → sending → accepted → completed` 持久化；`sending` 后进程退出视为 `unknown`，先对账。仅经明确未发送且副作用已确认的 `failed_safe` 才能重新调度。quote 超限或缺失退出提交阶段。CLI 对人可打印状态和任务路径，JSON/将来 MCP 透出相同字段；取消未发送任务释放预留，从 `sending` 起继续保留对账责任。

### 将 CU 发现固化回代码

CU 提交脱敏的前置分组、语义角色和可见名称、动作序列、就绪条件、前后状态、项目级证据与失败信号。工程侧用离线 DOM fixture 和状态机测试重现同一分组，覆盖语义歧义、超时和迟到副作用，再把稳定路径录入 B 的分组适配器。若有可授权调用的服务契约，另提交 C 的能力记录和可审查的证据，经独立验证后开形状开关；截图和坐标保留给视觉任务及人工排查。

## 5. Fork 结构与接口

建议建独立包 `next/gflow-next/pyproject.toml` 和 `next/gflow-next/src/gflow_next/`，以 `gflow-next` 为入口。现有 Hatch 只打包 `src/gflow_cli`，transport 注册表也为内建策略。独立包允许先零上游改动验证；新命令的 CLI JSON、材料缓存和队列可独立演进，对上游 `gflow` 的调用集中在 adapter。需复用同一次 `FlowApiClient` 的地方，再用版本固定的服务适配器；现有策略注入仍经过 client 的 persistent context，因此它不是 Ego 无启动替换点。若以后需要 native CLI/MCP 同入口，仅提交一组小接缝，注册能力工厂、传递结果 envelope 与 checkpoint，负责统一接缝的工作包最后合入。 [当前打包](../../pyproject.toml) · [当前 transport 注册](../../src/gflow_cli/api/transports/__init__.py) · [client setup](../../src/gflow_cli/api/client.py) · [上游 worker](../../src/gflow_cli/worker/daemon.py)

```text
next/gflow-next/
  pyproject.toml
  src/gflow_next/
    contracts/           # JobSpec, RoutePlan, AssetRevision, SubmitReceipt, UiTask
    cli.py               # plan, run, resume, import-ui-result 等入口
    episode.py           # production.json 输入适配及素材路径解析
    prompts.py           # 风格、连续性、参考顺序及供应商 prompt
    routing.py           # capabilities + 任务约束 → 路线
    assets/              # 内容寻址、版本、本地元数据、同步计划与差异
    scheduler/           # DAG、预算、单写租约、对账和恢复
    adapters/
      upstream.py        # 现有 gflow capability、CLI JSON、必要时固定版本的 service
      ego/               # 本机 SDK 桥接、界面分组、项目和 asset 操作
      computer_use.py    # JSON inbox/outbox、launcher 和结果归档
      flow_shapes.py     # 已验证的能力/契约适配，统一透过提交生命周期
      external_image.py  # 获授权且配置好的 gpt-image provider
    schemas/             # v1 JSON Schema
  tests/                 # 本包离线 fixture、契约与集成测试
```

依赖方向由业务模块指向 `contracts`，由 adapters 实现业务端口，`cli.py` 组装。生产数据依旧来自 paoma-dub，运行态使用本地独立 SQLite 与素材/回执目录，上游数据通过公开入口读取或调用既有 recorder；避免直接写上游表。以 upstream 发布标签加 `upstream/develop` 更新后的兼容矩阵运行旧 CLI/MCP 契约与本包 fixtures，单列分组差异、后端版本和小接缝。每次合并在集成分支验证，发布只打开实测过的能力标志。

### 本地资产及双向同步

- `AssetRevision` 用稳定 UUID、单调 revision、kind（`character / scene / image / video`）、label、参考顺序、连续性条目和素材 sha256。角色可含 portrait/body 和生产所需外拍角度，场景可含镜头构图、背景和侧栏实体子类型。保留 2K 原图；如任务需要 1080p 上传副本，编码规格进入衍生版本键。实际审计有一次 2K 上传拒绝、压为 1080p 后成功，只能作为这一工作流的可选预设。
- 内容去重键为 `sha256 + provider/account_binding_id/host/project_id + media_role + rendition`。本地原图、上传媒体 UUID、角色实体 ID、scene 实体 ID 与视频 workflow ID 分类型保存。名字只用于显示与候选，使用绑定 ID 和读回证据确认。多进程用唯一键 claim；超时先查原上传的项目回执。发现素材被删除、转移或无权限时使绑定失效，并保持本地版本历史。
- **拉取**以项目作用域和远端稳定 ID 更新快照，保留原有映射；读不到全部数据时标明 `partial`，不产生删除结论。**推送**对本地 revision、上次已确认同步基线和新远端快照做三方比较，生成 create/update/import/conflict/skip 计划。只有一边变更可定向同步，双方变更交用户选定；保存和回读后的事务才能更新基线。删除/移入回收站需显式授权；远端只暴露有限字段时用可验证的字段投影和本地备注。Scenes 的 create/update 在在线证据明确之前保持 `unknown`，先支持本地场景图和人工/受限导入。
- 业务校验例如 Ben 仅一条挖臂、关键场景复用既定机位。图像质量不达标时，视觉证据关联到 asset revision 与实际 job，批准后的 prompt 修订才需再次生成。 [制作约束](../../../paoma-dub/episodes/ben_birthday_ep01/production.json) · [已有上传复用](../../src/gflow_cli/services/reference_uploads.py) · [角色读回](../../src/gflow_cli/api/transports/migrated_character.py)

### 提示词、路由和任务预算

`PromptCompiler` 读取风格、角色/场景 revision、镜头动作、台词和排除项，输出静态图像、视频运动或视觉 QA 对应的结构化 prompt，固定编译器版本、参考语义顺序和输入 digest。记录业务时长与模型时长的映射，供剪辑和续段规划；首帧、尾帧、场景参考与人物参考保留各自角色。路由先选择语义能力和供应商，再选执行 transport。nano3 为需角色一致性的关键帧默认；nano2 草稿属于显式质量档；Omni 优先生产既有 720p i2v/r2v，Veo Lite 用于能满足规格的低成本镜头。外部 gpt-image 是按项目配置授权的备选，明确向外传的参考范围、输出规格及独立额度。根据 capability 匹配分组、尺寸、时长、报价、参考数及读回能力，选择或给出理由；任何画质、参考、时长、供应商变化都用新 plan，代理不得静默替换。

调度 DAG 可为 `素材校验 → 素材绑定 → 关键帧生成或复用 → 视觉校验 → 视频提交 → 拉取/超分 → 本地剪辑`。scheduler 初期每个账号一个可变 composer lane，关键帧/视频可并行做本地准备、审核和受限读取；审核后的固定证据和上游约束允许时再增加生成并发。积分保留在数据库事务中，满足 `已确认消费 + 未决保留 + 待提交报价 ≤ run cap` 后分配保留额度；每个视频提交前重新绑定供应商报价及 cap，quotes 过期重读。未知扣费保留额度与对账任务，明确未发送或对账证实未扣款后释放。自上游 worker 导入状态时只认可靠 checkpoint；本地任务键对 plan+输入 digest 去重，避免把本地 key 当作服务端幂等键。记录已确认素材、输出校验和、原始媒体 ID 与已上调/输出规格，实现断点续跑。

### 关键函数签名（设计草案）

```python
def load_episode(path: Path) -> EpisodeSpec: ...
def compile_prompt(shot: ShotSpec, assets: Sequence[AssetRevision],
                   profile: PromptProfile) -> CompiledPrompt: ...
def choose_route(job: JobSpec, capabilities: Sequence[Capability],
                 policy: RoutingPolicy) -> RoutePlan: ...

class FlowProjectPort(Protocol):
    async def snapshot(self, scope: ProjectScope) -> ProjectSnapshot: ...
    async def ensure_media(self, scope: ProjectScope, blob: VerifiedBlob,
                           intent: WriteIntent) -> MediaBinding: ...
    async def apply_entity(self, change: EntityChange, intent: WriteIntent) -> EntityBinding: ...

class GenerationPort(Protocol):
    async def prepare(self, plan: RoutePlan) -> PreparedJob | UiTask: ...
    async def quote(self, job: PreparedJob) -> CreditQuote: ...
    async def submit(self, job: PreparedJob, reservation: Reservation,
                     checkpoint: SubmitCheckpoint) -> SubmitReceipt: ...
    async def reconcile(self, attempt: AttemptState) -> ReconcileResult: ...
    async def fetch(self, receipt: SubmitReceipt, output: OutputSpec) -> Artifact: ...

def plan_sync(local: AssetRevision, base: EntityBinding | None,
              remote: EntitySnapshot | None) -> SyncPlan: ...
def reserve_budget(quote: CreditQuote, attempt_id: str) -> Reservation: ...
def publish_ui_task(task: UiTask) -> Path: ...
def import_ui_result(path: Path, claim: UiClaim) -> UiResult: ...
```

`WriteIntent` 将任务、允许动作及远端范围绑定。持久化阶段由 `SubmitCheckpoint` 给 upstream、Ego 或 CU，保证各 adapter 都能报告 `not_sent / sending / accepted / unknown`。任务编译和路由预判可纯离线；价格与产物由所选 backend 提供证据。

### 关键 JSON Schema 草稿

同一 v1 契约可以用文件内 `$defs` 验证记录。下面覆盖本地资产、路由和任务核心；CU 请求/结果以 §4 字段表为契约。生产版补齐字段、未知属性策略、不同 `stage` 的条件及引用外键校验。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "oneOf": [
    {"$ref": "#/$defs/asset"},
    {"$ref": "#/$defs/job"},
    {"$ref": "#/$defs/route"}
  ],
  "$defs": {
    "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    "scope": {
      "type": "object",
      "required": ["account_binding_id", "host", "project_id"],
      "properties": {
        "account_binding_id": {"type": "string", "minLength": 1},
        "host": {"enum": ["flow.google.com", "labs.google"]},
        "project_id": {"type": "string", "minLength": 1}
      }
    },
    "reference": {
      "type": "object",
      "required": ["asset_id", "revision", "role"],
      "properties": {
        "asset_id": {"type": "string", "minLength": 1},
        "revision": {"type": "integer", "minimum": 1},
        "role": {"enum": ["portrait", "body", "scene", "image_ref", "start_frame", "end_frame"]}
      }
    },
    "asset": {
      "type": "object",
      "required": ["kind", "schema_version", "asset_id", "revision", "asset_kind", "blobs"],
      "properties": {
        "kind": {"const": "asset_revision"},
        "schema_version": {"const": 1},
        "asset_id": {"type": "string", "minLength": 1},
        "revision": {"type": "integer", "minimum": 1},
        "asset_kind": {"enum": ["character", "scene", "image", "video"]},
        "blobs": {
          "type": "array",
          "minItems": 1,
          "items": {
            "type": "object",
            "required": ["sha256", "relative_path", "role"],
            "properties": {
              "sha256": {"$ref": "#/$defs/sha256"},
              "relative_path": {"type": "string", "minLength": 1},
              "role": {"type": "string", "minLength": 1}
            }
          }
        }
      }
    },
    "job": {
      "type": "object",
      "required": ["kind", "schema_version", "job_id", "shot_id", "stage", "input_digest",
                   "depends_on", "references", "max_cost"],
      "properties": {
        "kind": {"const": "job_spec"},
        "schema_version": {"const": 1},
        "job_id": {"type": "string", "minLength": 1},
        "shot_id": {"type": "string", "minLength": 1},
        "stage": {"enum": ["keyframe", "visual_qa", "video", "upscale", "assemble"]},
        "input_digest": {"$ref": "#/$defs/sha256"},
        "depends_on": {"type": "array", "items": {"type": "string"}, "uniqueItems": true},
        "references": {"type": "array", "items": {"$ref": "#/$defs/reference"}},
        "max_cost": {
          "type": "object",
          "required": ["unit", "amount"],
          "properties": {
            "unit": {"enum": ["flow_credits", "usd_micros", "none"]},
            "amount": {"type": "integer", "minimum": 0}
          }
        }
      }
    },
    "route": {
      "type": "object",
      "required": ["kind", "schema_version", "job_id", "backend", "model_id",
                   "capability_revision", "settings"],
      "properties": {
        "kind": {"const": "route_plan"},
        "schema_version": {"const": 1},
        "job_id": {"type": "string", "minLength": 1},
        "backend": {"enum": ["upstream", "ego_ui", "verified_flow", "computer_use", "external_image", "local"]},
        "model_id": {"type": ["string", "null"]},
        "capability_revision": {"type": "string", "minLength": 1},
        "scope": {"$ref": "#/$defs/scope"},
        "settings": {
          "type": "object",
          "properties": {
            "aspect": {"type": "string"},
            "resolution": {"type": "string"},
            "duration_s": {"type": "number", "exclusiveMinimum": 0},
            "count": {"type": "integer", "minimum": 1}
          }
        }
      }
    }
  }
}
```

## 6. Phase 2 并行实施包

路径除明确标记外，相对于 `next/gflow-next/`。先冻结契约与 fixture 格式，P1–P6 可并行写各自目录，P7 负责最终接线。

| 包 | 目标、涉及文件 | 验收标准 | 离线能力 |
|---|---|---|---|
| **P0 契约和骨架** | `pyproject.toml`、`src/gflow_next/contracts/`、`schemas/`；固定 v1、状态机和错误 envelope | 本报告中的 job/asset/route 和 CU 样例可解析。未发送、发送不明、受理后、撤销的迁移都有明确类型；v1 不认识的版本报可诊断错误 | 全离线 |
| **P1 可观测性与 upstream adapter** | `adapters/upstream.py`、`observability.py`、`tests/upstream/`；以既有 CLI JSON 和录制的脱敏事件为边界 | 相同输入的既有上游行为可重放；阶段总计可复算，分出调度、上传、等待与下载；错误分类及实际计费证据透传；不存在凭据写入日志 | 契约和计时离线；真实基准另批 |
| **P2 素材库和同步** | `assets/`、`tests/assets/`；内容寻址、远端 scope、三方计划和上传去重 | 28 镜头 fixture 可生成素材清单；重复引用命中、项目隔离、并发 claim、同名不同 ID、双边冲突、缺失绑定恢复均有测试；Scenes 未证实能力以 unknown 保留 | 除真实远端读回外可离线 |
| **P3 Ego B 后端** | `adapters/ego/`、`tests/ego/`；浏览器桥接，先 project/media/preflight，角色编辑准备作独立能力 | 成功和超时均输出有效回执；本地表单 fixture 支持选择模型、绑定 2–3 张图并核对顺序，迟到副作用进对账。SDK 没有等价提交保护时生成能力保持关闭 | 用假 SDK/本地静态页走通；账号、分组和真实提速待测 |
| **P4 已验证请求形状 C** | `adapters/flow_shapes.py`、`tests/flow_shapes/`；能力清单、证据样本和受支持的适配 | nano3 16:9 单引用基线与多参考、双候选分别有记录；覆盖版本漂移、粒度错误、错误回执和计费状态。角色先读回，Scenes 先确认语义。服务接受与结果/计费未验证的能力保持关闭 | 契约与既有证据可离线；上线依赖另行批准的实际验证 |
| **P5 CU 协议与接单** | `adapters/computer_use.py`、`tests/cu/`；文件队列、授权、恢复与视觉证据 | 模拟执行者可完成只读任务。验证越权路径、重复回执、过期 claim、切换所有权和写后超时；已发送或不明请求只进入对账；运行时无 GUI 工具时保留可接任务 | 全离线 mock；真 GUI 接管另验 |
| **P6 业务编译和路由** | `episode.py`、`prompts.py`、`routing.py`、`adapters/external_image.py`、`tests/planning/`；消费 R4 卡片/模板契约 | 本集 dry-run 输出 28 镜头 DAG、6 个复用任务组以及 22 个新关键帧任务；固定输入的编译 digest 稳定。引用/画质/时长/报价缺失清晰报告，外部 provider 未授权时不可选 | 除真实 provider 验证外可离线 |
| **P7 调度与接线** | `scheduler/`、`cli.py`、`tests/integration/`；总预算、恢复、并发边界和集成开关 | 两 worker 争用预算测试不会超额；超时保留配额且不会双发；能从选帧结果恢复下游，所有 adapter 在 dry-run 都无网络。上游 CLI/MCP 回归门槛通过 | 本地 fake 端到端可验；现场出片另验 |

**文件冲突与依赖。** P0 独占 `contracts/`、`schemas/`、打包入口，其他包通过接口变更请求更新，避免多分支各自改同一 schema。P1/P3/P4/P5 的 adapter 各自拥有文件；P7 独占调度器与 `cli.py`。P2/P3/P4 的共用点是 project asset ID 和读回契约，P2 实现本地同步，P3 与 P4 提供远端端口。P5/P7 的共用点是任务状态和预算预留，P5 实现接单边界，P7 掌握队列状态和账本。P4 若需要扩展上游 `generation_route.py`、`direct_http/`、`transports/__init__.py` 或 worker codec，先交 P7 集中处理；P1 的小接缝同步折叠在同一集成补丁里。账号验证或服务契约证据不足只冻结相关 capability，资产、编译和调度 dry-run 可正常合入。

最小验收用本集 manifest、旧审计输入和合成回执离线跑全链路。在线工作另验两件事：同账号同项目、同设置的匹配样本是否确实缩短提交前 p50/p95；变更后引用、质量、报价、计费和断点恢复是否仍满足生产约束。
