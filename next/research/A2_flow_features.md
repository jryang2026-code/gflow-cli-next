# A2 Flow 功能接入与在线验证

仅在 `gflow-next-recon`（`65e4c83f-d4ab-432c-b2c5-c53ea5408199`）通过 Ego Lite 操作。所有生成点击前均读取 **0 点**。视频提交仅使用 Veo 3.1 Lite [Lower Priority]。在线测试的 FlowLane 间隔为 60 秒，首次异常退避 300 秒。

试验前后余额均为 **23,952 点**。Ego 测试页已关闭。[试验前](A2_shots/01-balance-before.png) · [试验后](A2_shots/21-balance-after.png) · [在线汇总](A2_receipts/online-summary.json)

| 功能 | UI 路径 | 报价、计时与验证 |
|---|---|---|
| NB3 参数 | 主编辑器 → 设置 → 图片 → Nano Banana 3 | 14 比例、1K/2K、低中高、x1–x4。2K、4:3、高、x4，@本（测试）与地点，**0 点**，四张 JPEG 均为 **2336×1752**，四个独立 ID。端到端 **127.0 秒**。1 角色加 13 图片、1K、8:1、低、x3 同为 **0 点**，下载三张 **2816×352** JPEG，端到端 **117.8 秒**。[2K 回执](A2_receipts/ben-s01e01_sh010_kf_t01.json) · [14 引用成图](A2_receipts/ben-s01e01_sh020_kf_t01.json) |
| 原生移除和换色 | 图片详情 → 选择对象 → 移除，或颜色 → 十六进制 → 完成 → 应用更改 | **均为 0 点**。Face 移除在历史面板出现 2048×2048 JPEG，点击后约 136 秒内已在历史面板看到成图，旧轮询超时后从面板补下载。修正后以 `#5B78DC` 换色全流程 **40.2 秒**，并自动下载 2048×2048 原图。回执标明 `history_asset`，该版本留在源编辑器的历史中。[移除回执](A2_receipts/ben-s01e01_sh010_fix_t01-reconciled.json) · [换色回执](A2_receipts/ben-s01e01_sh010_fix_t03.json) |
| 原生文字编辑、对象提取 | 同上 → 编辑或提取 | 编辑的对象内提示框只有提交入口，提取子面板列出「移除背景 NB3」和「提取 NB3」。当前未见对应的明确报价，脚本分别用 7.7 秒、4.4 秒停在对象面板。原生移除和换色使用另一处有报价的编辑提示框。[文字编辑回执](A2_receipts/A2-change-preflight.json) · [对象提取回执](A2_receipts/A2-extract-preflight.json) |
| Image Extract | 工具 → 模板 → Image Extract | 已打开，**报价未知**，脚本预检 **9.4 秒**。选 Flow 图、上传或拖入后自动分层。内置说明可悬停单层下载透明 PNG，或导出压平图。当前只读到「可能会消耗点数」。[入口](A2_shots/05-image-extract.png) · [回执](A2_receipts/A2-image-extract-preflight.json) |
| Shot Explorer | 工具 → 模板 → Shot Explorer | **报价未知**，脚本预检 **16.1 秒**。挂载已有图可见俯视、侧面、后方、平移、缩放、细节，以及 Fast／Pro。选源图后仍无金额，停在换机位按钮之前。[源图](A2_shots/08-shot-explorer-source.png) · [回执](A2_receipts/A2-shot-explorer-preflight.json) |
| Sticker Maker | 工具 → 模板 → Sticker Maker | 正常载入，有导入、提示、边框、材质、Export、Save to Grid。**报价未知**，停在草稿，脚本预检 **12.4 秒**。[入口](A2_shots/06-sticker-maker.png) · [回执](A2_receipts/A2-sticker-maker-preflight.json) |
| 首尾帧视频 | 主编辑器 → 设置 → 视频 → 帧；分别添加开始和结束，再可交换 | **0 点**。LP、4 秒、16:9、x1，交换后读回两张图，下载 **1280×720、3.917 秒 H.264 MP4**，全流程 **83.4 秒**。另读到 8 秒 x4 为 **0 点**。首次曾返回异常活动，冷却后新一轮成功。[x4 报价](A2_receipts/A2-frames-x4-preflight.json) · [成功回执](A2_receipts/ben-s01e01_sh010_vd_t04.json) · [报价](A2_shots/ben-s01e01_sh010_vd_t04-quote.png) |
| 素材视频 | 主编辑器 → 设置 → 视频 → 素材；@角色、添加图片 | **0 点**。LP、8 秒、16:9、x1，@本（测试）与地点生成 **1280×720、7.917 秒 H.264 MP4**，含 AAC 音轨。成片 **62.3 秒**，脚本首次因原始菜单译名超时，随后补下载并修正。4 秒时两项素材标红，UI 显示「所选模型不支持添加的素材」。[4 秒限制](A2_shots/16-ingredients-lp-disabled.png) · [8 秒回执](A2_receipts/ben-s01e01_sh010_vd_t03-reconciled.json) |
| 付费型号 | 帧与素材的模型菜单 | 普通 Veo Lite 和 Omni 仅可报价，Python 和浏览器两层都拦截生成。同用 8 秒、x1 及角色和图片时，普通 Veo Lite **5 点**（9.0 秒），Omni 720p **36 点**（12.5 秒）。Omni 空草稿设置曾见 **24 点**，实际门槛以挂载后的最终报价为准。[素材 Lite](A2_receipts/A2-lite-quote-preflight.json) · [素材 Omni](A2_receipts/A2-omni-quote-preflight.json) · [帧 Lite](A2_receipts/A2-lite-frames-preflight.json) · [帧 Omni](A2_receipts/A2-omni-frames-preflight.json) |

## 只读入口

- **延长**。已在本轮素材视频详情时间线点击「添加片段 → 延续镜头」，进入专用提示模式。可通过「退出延续镜头模式」返回；停在提交按钮前。历史提交 RPC 为 `fZytfe`。[菜单](A2_shots/19-video-extend-menu.png) · [草稿](A2_shots/20-video-extend-draft.png) · [历史协议](../../docs/FLOW_WIRE_RPCS.md)
- **编辑视频**。视频详情已显示带片段的场景时间线，片段下方有「描述如何编辑此视频…」、素材入口与 Omni 1.2 Flash。历史提交 RPC 为 `jIps6`。[时间线](A2_shots/18-video-detail-timeline.png)
- **角色音色和台词**。角色表单支持绑定预设音色，试听面板有演绎风格及最多 120 字的示例台词。视频模式可用 @角色和文字提示描述台词。这次的本（测试）没有绑定音色，也未指定对白。成片 AAC 音轨只证明导出含音轨。[语音选择器](R2_shots/41-character-voices.png)
- **批量**。主编辑器提供每个提示的 x1–x4。未发现多提示词导入入口。[侦察记录](R2_flow_recon.md#4-精细调度)

## 失败与恢复

- 首次首尾帧在提交后 **1.0 秒**显示「异常活动」。只读冷却超过 5 分钟，刷新确认失败图块消失、项目无生成视频，才解除测试日志中的待对账项。随后的视频测试用新作业 ID。全轮实际生成点击 7 次，异常活动共 1 次。[异常截图](A2_shots/12-frames-unusual-activity.png) · [初始回执](A2_receipts/ben-s01e01_sh010_vd_t01.json) · [刷新回读](A2_receipts/frames-reconciliation.json)
- 同名图的素材选取最初被唯一性检查拦下。修正后从指定 UUID 的详情提取缩略图键，在列表按标题和该键共同匹配。不存在可核对的缩略图时，同名候选继续中止。
- 原生对象结果的主页面路由保留源图。改为点击前后比较历史面板的 `data-media-id`，只接受唯一新增版本并下载它的原始大小。视频下载使用实测的「720p 原始尺寸」，避开 1080p／4K 菜单。
- 上游 `gflow` 生成命令使用次数为零。常驻项目未打开。

## 接口

- 由总调度注册 `gflow_next.adapters.ego.cli_features.ego_features`。命令组有 `nb3`、`nb3-edit`、`video-frames`、`video-ingredients`、`tool-quote`。
- Python 入口为 `EgoFlowProject.nb3_generate`、`nb3_edit`、`video_frames`、`video_ingredients` 和 `tool_quote`。图像输入接受项目媒体 UUID 字符串或本地 `Path`。角色参数为 `{"id": "...", "name": "..."}`。命令行对应 `--character UUID=名字`，可重复传 `--ref`。视频默认 LP，其他型号传 `--quote-only`。
- 回执始终有 `phase`、`credits`、`media_id`。多结果提供 `media_ids`、`outputs` 及逐项 `artifacts`（路径、哈希与尺寸）。`_tNN` 文件名递增 take 号，其他名称追加 `-02` 等。透明图选 `.png`，本轮非透明 NB3 原图用 `.jpg`，视频用 `.mp4`。
- CLI 提交走同一 `--root` 下的 FlowLane。直接调用 Python API 的调度方应持有同一 lane。浏览器脚本仅负责报价和单次发送日志，无计时节流。待对账项拦截后续提交。

- 并行重构期间，Click 组可导入并显示五个命令。整机 CLI 注册由总调度负责。当前工作树中 scheduler 的包导入仍依赖 A1 同步更新的 `assets.cards.load_library`，在线测试直接加载了同一份 `scheduler/lane.py`。

离线验证为 `uv run pytest tests/ego`，36 例通过。Ruff 与新增浏览器脚本语法检查通过。
