# R8 · Colab Pro+ 开源生成模型栈调研（2D 彩铅绘本风儿童动画）

> 日期：2026-12-10 · 作者：研究子代理 · 状态：完成（研究 + 只读查询，未实跑模型）
> 标注：【官方】厂商/仓库/文档；【社区】实测帖、issue、博客；【推测】本文推断，未验证。

## 0. 本地现状（已读代码 + 只读查询）

- `colab` CLI v0.8.1 已授权；`colab usage` → **余额 4985.30 CU**，当前无活动分配（只读查询，未启动运行时）。
- `colab new --gpu` 支持：**T4 / L4 / G4 / H100 / A100**；`--tpu` 支持 V5E1 / V6E1；`--high-mem` 对 A100/T4/CPU 有效，L4 与 TPU 只有单一规格。
- `colab/run_job.py`：`colab new` → `exec` 建目录 → `upload` 到 `/content/paoma_cli/_colab_jobs/inbox/job_*.tar`（失败重试 3 次）→ `exec -f worker.py --timeout 0`（worker 代码由 `paoma_colab_worker.ipynb` 各 code cell 拼接）→ `download` result.tar + md5 校验 → `finally colab stop`。`--gpu` 目前只放开 `L4|G4`。
- `colab_bridge.py`：job tar 打包 / gdrive 推送；模型缓存约定 `/content/drive/MyDrive/泡妈译制成片/_cache/models`；`SUPPORTED_OSS_MODELS=("indextts25","qwen3tts","voxcpm2","gptsovits4")`。`colab_story.py`：故事集 job 的 prepare/import，含视频流与音频校验。

> 章节顺序：0 本地 → 2 图像 → 3 视频 → 4 音频 → 5 后期 → 1 Colab → 6 推荐栈 → 7 风险。**先看 §6。**

> 方法说明：模型“是否真开源/发布日期/许可”一律以 **Hugging Face API 实查**（`/api/models?author=…`，2026-12-10 查询）为准，SEO 站、排行榜只作参考。多个“Wan 2.7 开源”“Wan 3 开源”页面经核实为假。

## 2. 开源图像（文生图 / 编辑 / 角色一致 / 透明层）

### 2.1 现役候选（HF 实查）

| 模型 | 发布 | 规模 / 体积 | 许可（商用要点） | 关键能力 | 在 G4 96GB 上 |
|---|---|---|---|---|---|
| **MiniMax-H3-Image** | 2026-11-03 | DiT BF16 66.3GB + VAE 2.3GB + 文本编码器(Qwen3-VL) 66.7GB；6 步蒸馏无 CFG | MiniMax-H3-Image Community License：**排除美/欧/英/韩**（中国大陆可用），营收超额需书面授权、需署名【官方】 | 文生图+编辑统一；**最多 16 张参考图**；原生 ~16MP（4096²）；“开源最强指令跟随”（自称） | ✅ 单卡；Unsloth 实测 2048² 约 3 s/张【官方·Unsloth】 |
| **Qwen-Image-2.1 / -Turbo** | 2026-09-14 / 10-09 | 视觉生成部分 7B；Turbo 8 步 | **qwen-research 许可（研究用途）** ⚠️ 商用需核实【官方】 | T2I+编辑统一；**原生 RGBA 透明**、透明层编辑、抠主体；**最多 10 张参考**；圈注/涂抹/蒙版局部编辑 | ✅ 轻松 |
| Qwen-Image-Edit-2511 | 2025-12-17 | 20B | Apache-2.0 | 多图编辑、角色漂移明显下降；LoRA 生态最成熟（lightx2v 4/8 步 Lightning、ai-toolkit、musubi-tuner） | ✅ |
| Qwen-Image-Layered | 2025-12-17 | 20B | Apache-2.0 | 单图拆成多 RGBA 图层 | ✅ |
| **FLUX 3 Image Klein (+Base)** | 2026-10-13 | 5.6B（+Qwen3-VL-4B 编码器，可选 9B 提示词扩写） | FLUX Kommunity v1.0：年营收 < 500 万美元可商用产出【官方】 | 最多 10 参考、bbox 布局、文字渲染；B200 峰值 31GB BF16 / 26GB FP8；LoRA 用 **Klein Base** | ✅ 很轻 |
| HunyuanImage-3.0(-Instruct) | 2025-09 / Distil 2026-01 | 80B MoE | 腾讯社区许可 | 推理强但重，近 6 个月无新版本 | ⚠️ 需量化，不推荐 |
| Z-Image(-Turbo) | 2025-11 / 2026-01 | 6B | Apache-2.0 | 快、中英文字 | ✅ 备用 |

排名参考（编辑倾向，非官方）：theailiveshow 汇总的 Arena/AA 数据中，开源 T2I 第一梯队为 Qwen-Image-2.1（Arena T2I 1225 初步）与 FLUX 3 Klein（AA T2I 1043），H3-Image 发布太新未上榜【社区】。

### 2.2 对“2D 彩铅绘本 + 角色一致”的判断
- **主选 MiniMax-H3-Image**：16 张参考图 + 强指令跟随，适合“卡片库多视图 → 新姿态关键帧”；更关键的是它与 H3 视频**同一 DiT 架构/同一文本编码器**，风格 LoRA 思路可在图与视频两端对齐【推测】。
- 社区反馈 H3 系**底模 2D 动画风偏 3D**，有人专门做“2D 扁平滑杆 LoRA”来纠正【社区：civitai 2783657】→ 彩铅绘本质感**必须靠 LoRA**，不能指望 prompt。
- Qwen-Image-2.1 的**原生 RGBA** 是“透明层/分层”问题的最直接答案（角色单独出透明 PNG，背景另出，后期合成）；但它是研究许可，商用发布（小红书账号带货/广告）前需读 LICENSE；Apache 的替代是 Qwen-Image-Layered（拆层）+ Qwen-Image-Edit-2511。
- 与 Flow 的 Nano Banana 3 比：NB3 的一致性和审美仍是基准，开源这层的价值是 **①可训 LoRA 锁定本/田鼠造型与彩铅笔触 ②透明层 ③不耗 Flow 积分的批量变体/修图**【推测】。

### 2.3 角色 / 风格 LoRA 训练（可行性：高）
| 目标 | 工具 | 显存 / 耗时 | 来源 |
|---|---|---|---|
| H3-Image 风格/主体 LoRA | Unsloth Studio（≥2026.11.5）、DiffSynth-Studio | bf16 底模需 56GB 空闲（峰值 45.5GB），否则 int8 ≈24GB；RTX PRO 6000 **1.5 step/s**，默认 150 步 rank32 1024px，全流程约 **8 分钟**（含 6 分钟下载加载） | 【官方·Unsloth docs】 |
| Qwen-Image-Edit-2511 LoRA | ai-toolkit / musubi-tuner | 24–48GB 舒适；多控制图会推高显存 | 【社区：RunComfy、HF 示例】 |
| FLUX 3 Klein Base LoRA | ai-toolkit / Unsloth | 5.6B，24GB 级即可 | 【官方卡片指向 Base；耗时未见】 |

建议数据：本、田鼠各 20–40 张卡片库图（多角度、多表情、统一彩铅风），每张一句 caption + 触发词（如 `paoma_ben`）；**风格 LoRA 与角色 LoRA 分开训**，推理时叠加（风格 0.6–0.8 + 角色 0.8–1.0）【推测，依 Unsloth 权重建议】。

## 3. 开源视频

### 3.1 现役候选（HF 实查）

| 模型 | 发布 | 规模 | 许可 | 能力 | 单卡 G4 / A100 / H100 |
|---|---|---|---|---|---|
| **MiniMax H3（Base FL2VA / Ref2VA）** | 2026-07-28 | 33B 稠密 DiT + Qwen3-VL-32B 编码器；全精度合计 ≈124GB | H3 Community License：排除美/欧/英/韩；年营收 > 2000 万美元需授权、需标注 | **文生/首帧/尾帧/首尾帧**；Ref2VA：≤9 图 + ≤3 视频 + ≤3 音频；4–15 s、24fps、开源版短边 768p（2K 重生成模块仅 API）；**原生 32kHz 立体声 + 11 种语言对白** | **G4：FastH3 V2(NVFP4) 5s@1344×768 = 36.5 s，5s@480p = 13.5 s**；BF16 base 在 G4 上可放下 66GB transformer（编码器换出）；A100/H100 无 FP4 → 走 FP8 或 nf4，明显更慢 |
| LTX-2.5 | 2026-07-23 | 22B + Gemma-4-12B 编码器 | LTX-2.x Community（年营收 < 1000 万美元免费） | T2V/I2V + 同步音频；**首尾帧模板**；最长 20 s；官方 IC-LoRA 全家桶（上色、去模糊、Refine-Details、Restore、Layout-To-Render…） | 16GB 可推理；训练 80GB（低显存配置 32GB） |
| MAGI-2-preview (Sand.ai) | 2026-08-05 | 114B MoE（激活 ~6B） | Apache-2.0 | T2V/TI2V 10 s + 音频；1080p 需 refiner | 社区 NVFP4 版：**仅 96GB 单卡可跑**，540p/100 步 32 分钟 → 太慢 |
| Kandinsky 6.0 Lite(3B)/Pro(29B) | 2026-09 | 3B / 29B | MIT | T2AV 5 s + 自带 SR 管线 | ✅ |
| Wan 2.2 (A14B / TI2V-5B) | 2025-07 | 14B 激活 | Apache-2.0 | 无音频，~5 s；生态最大（VACE、LoRA、FLF2V） | ✅ |
| Wan-Animate-2 / Wan-Dancer | 2026-07/08 | 14B | Apache-2.0 | 动作迁移/角色驱动（默认 8×A800 跑 720p） | ⚠️ 单卡需蒸馏版 |
| HunyuanVideo 1.5 | 2025-11 | 8.3B | 腾讯社区 | 近 6 个月无更新 | 备选 |

**不开源（别被 SEO 骗）**：Wan 2.5/2.6/2.7/3.0、Kling、Vidu、Seedance、MAGI-2 全量 480B、H3 的 Context-IR 与 Regenerate-2K 模块【官方 HF 组织列表 + Fuser 2026-10-23 核验】。

### 3.2 排名与选择
- Arena（2026-09-21 数据）**MiniMax H3 图生视频 #1（1495）**、文生视频开源第一；AA 图生视频 #4。LTX-2.5 在 AA 排 #25 左右，且 Fuser 实测其音轨近乎静音【社区汇总：theailiveshow、fuser.studio】。
- 结论：**H3 是唯一接近闭源一线的开源视频模型**，且 G4 正是它最友好的单卡（Blackwell 支持 NVFP4）。

### 3.3 视频角色/风格 LoRA
- **H3 视频 LoRA**：Unsloth 官方示例 12 段 1 秒片段、400 步、rank16、nf4 底模，RTX PRO 6000 **训练 27 分钟 + 加载编码 9 分钟 = 36 分钟**；**每段训练片段必须带音轨**（静音会被拒），只训前 22 帧；使用 LoRA 必须加载原版 bf16（约 144GB 下载、68GB 显存、加载 9 分钟），864×480×5.2s 约 1 分钟/条。FastH3/GGUF 版**不能挂 LoRA**【官方·Unsloth】。也有 fal 托管 trainer（T2V/I2V/首尾帧/Ref2VA）与 ai-toolkit（帧数 17n+5）【社区】。
- **LTX-2.5 LoRA**：官方 ltx-trainer，80GB 标准配置，20–30 段素材、500–2000 步，角色 LoRA 建议开 first_frame 条件；绝大多数 LTX-2.3 LoRA 可直接用【官方 docs.ltx.io】。
- 对本项目：素材来源可直接用 **Flow Omni 已出片的满意镜头**（带音轨，正好满足 H3 训练要求）→ 训“泡妈彩铅风 + 本/田鼠”视频 LoRA，让 Colab 产出与 Flow 镜头风格可混剪【推测】。

### 3.4 与 Flow Omni 1.2 Flash 的分工（推测）
| 镜头类型 | 谁更合适 | 理由 |
|---|---|---|
| 常规叙事镜头、复杂交互 | Flow Omni（主力） | 质量/一致性基准，团队已有提示词资产 |
| **首尾帧精确衔接**、过场 | H3 FL2VA（补位） | 开源支持首尾帧，可无限重试不耗积分 |
| **同一角色大量变体/抽卡** | H3 + 角色 LoRA（补位） | LoRA 锁造型，批量跑 20–50 个 seed 挑选 |
| 10–15 s 长镜头、一镜到底 | H3（补位） | 原生 4–15 s |
| 空镜/环境（草地、天空、工地） | H3 或 LTX-2.5（补位） | 风格 LoRA 足以 |
| 修复/上色/细节增强已有镜头 | LTX-2.5 IC-LoRA（后期） | Refine-Details/Restore/Deblur 官方现成 |

## 4. 音频

### 4.1 音乐（BGM / 儿歌）
| 模型 | 发布 | 许可 | 要点 | 资源 |
|---|---|---|---|---|
| **MiniMax Music 3** | 2026-08-07 | MiniMax-Music3 Community（营收 < 2000 万美元可商用，需标注模型名）【社区转述，HF 卡片未写 license 字段，需读 LICENSE】 | 带人声完整歌曲 ≤5 分钟；结构标签 [Verse]/[Chorus]…；8B Global LLM + 0.6B Local + 2.4B Flow Matching；32kHz 立体声；AA 音乐榜开源第一（人声 #9） | <24GB；SGLang-Omni / diffusers / ComfyUI【官方】 |
| **ACE-Step 1.5 (XL)** | 2026-01-23 | **MIT** | 10 s–10 min，50+ 语言歌词；翻唱、局部重绘（repaint）、人声转 BGM；A100 上整首 < 2 s | < 4GB（2B），XL 12–24GB【官方】 |

建议：儿歌/主题曲用 Music 3（质量），批量 BGM 变体、改段落用 ACE-Step 1.5（快 + MIT 干净）。

### 4.2 音效 / 拟音（V2A）
| 模型 | 许可 | 要点 |
|---|---|---|
| **HunyuanVideo-Foley XXL** | 腾讯混元社区许可 | 视频 + 可选文字 → 同步音效；XXL 20GB（offload 12GB）；仍是开源 V2A 的事实标准（2026-11 仍有 MLX 移植）【官方 GitHub】 |
| LTX-2.3-22b-LoRA-Foley-V2A | LTX 社区许可（gated） | Lightricks 官方 V2A LoRA（2026-07-15），可给静音视频补声【官方 HF，未读卡片】 |
| H3 自带音轨 / Kandinsky 6 / MAGI-2 | — | 生成即带声，但声音不可单独控 |
| PrismAudio、Sony Woosh | **非商用** ⚠️ | 不建议进生产 |

彩铅绘本动画的音效以“卡通化挖掘机履带、液压、小动物脚步”为主，V2A 适合**铺底环境声 + 动作同步点**，重点音效仍建议音效库补【推测】。

### 4.3 TTS（与现有三件套对比）
| 模型 | 发布 | 许可 | 对现有栈的意义 |
|---|---|---|---|
| IndexTTS-2.5（已部署） | 2026-08-10 | bilibili 模型许可 | 情绪/时长控制仍强，~6GB |
| Qwen3-TTS-1.7B（已部署） | 2026-01-21 | Apache-2.0 | 中文克隆稳，VoiceDesign |
| VoxCPM2（已部署） | 2026-04-03 | Apache-2.0 | 30 语言 |
| **Ming-3.0-tts-0.5B（新增候选）** | 2026-09-22 | **MIT** | 44.1kHz；零样本克隆 + 自然语言声线设计 + **14 种副语言标签（呼吸/笑/叹气/惊讶）**、情绪/语速/音高显式控制、粤语/川话；AA 开源可商用最高（Elo ~1188，2026-10/11 第三方转述）【官方卡片 + 社区】 |
| Fish Audio Drama 3 | 2026-10-01 | **fish-audio-research-license**（HF 卡片实查）⚠️ 第三方称“社区许可可商用”有误/待核 | 35B-A3B，多角色剧（≤16 角色）、AA 语音榜开源 #6；质量最好但许可风险 |

结论：现有三件套不过时；**唯一值得加的是 Ming-3.0-tts**（儿童角色的笑声、惊呼等副语言正是绘本动画需要的，且 MIT）。Drama 3 只做内部试听参考。

### 4.4 口型同步（“挡风玻璃脸”）
- 开源唇形模型（LatentSync 1.6、MuseTalk 1.5、InfiniteTalk、LongCat-Video-Avatar 1.6）全部针对**人脸关键点/人脸裁剪**训练，对车辆挡风玻璃上的卡通眼嘴基本检测不到脸，强行用会失败或产生人脸伪影【社区：sync.so、DomoAI 对卡通/动物脸不支持的说明；对车脸属推测】。
- 更可行的两条路【推测】：
  1. **生成时带声**：H3 FL2VA/Ref2VA 原生“对白 + 口型”联合生成，在提示词里写角色台词，让模型自己动嘴（对 2D 卡通口型足够）。
  2. **2D 口型贴片**：既然挡风玻璃脸是平面、正对镜头，用 TTS 音素/音量包络驱动 3–6 张嘴型贴图（rhubarb-lip-sync 类开源工具）在后期合成，比神经网络唇形更稳、可控、零 GPU。
- 结论：对本项目**不建议部署神经唇形模型**；若做，就用方案 2 放在本地 render 阶段。

## 5. 后期

| 环节 | 主选 | 备选 | 说明 |
|---|---|---|---|
| 视频超分 | **SeedVR2-7B**（Apache-2.0；ComfyUI 官方打包 2026-06） | FlashVSR v1.1（快，A100 上约 17fps@768×1408；ComfyUI 版若缺稀疏注意力会掉质）；Kandinsky 6 SR 管线；LTX-2.5 IC-LoRA Refine-Details | 第三方对比称 2D 内容 SeedVR2 眼睛线条最锐【社区】；G4 96GB 可一次跑 1080p 较长片段，无需切块【推测】。H3 开源版只出 768p，**超分是 H3 进片的必经环节** |
| 插帧 | **RIFE 4.25**（Comfy-Org/Frame-Interpolation 打包） | GIMM-VFI | 绘本风建议**不插到 60fps**（会变“丝滑塑料感”），仅用于修补 24fps 内的跳帧/慢动作【推测】 |
| 去闪烁 / 修复 | LTX-2.5 IC-LoRA **Restore / Deblur / Refine-Details** | SeedVR2 本身有时序一致性 | 官方现成，v2v |
| 风格统一（视频风格迁移） | **H3 Ref2VA + 风格 LoRA**（以 Flow 镜头为视频参考重生成） | LTX-2.5 IC-LoRA（Layout-To-Render、Colorization）、Wan2.1-VACE | 把 Flow 与开源镜头拉到同一彩铅质感；会改动作细节，只用于空镜/过场【推测】 |
| 透明层 | Qwen-Image-2.1 RGBA（研究许可） | Qwen-Image-Layered（Apache） | 角色/道具单独出层，背景视差 |

## 1. Colab Pro+ 现状（2026-12）

- **硬件**【CLI 实查 + 社区】：`colab new --gpu` = T4 / L4 / **G4** / **A100** / **H100**；TPU v5e-1 / v6e-1。G4 = **RTX PRO 6000 Blackwell 96GB**，48 vCPU、176GiB 内存【社区 flaviocopes / GCP G4 公告】；A100 有 40/80GB（`--high-mem` 影响机器内存形态）；H100 80GB。据称 G4/H100 目前**仅 Pro+**，从动态池分配、高峰可能分不到【社区转述 Colab PM】。
- **计费**【社区实测，Google 不公开】：G4 ≈ **8.9–10 CU/h**；H100 ≈ **18 CU/h**；A100 ≈ 5.4–7.5（旧表）到 10–15 CU/h；L4 ≈ 2 CU/h。Pro+ 每月 600 CU，**90 天过期**、先用旧的。
- **本账户余额 4985 CU**（实查）→ 折合约 **500 G4 小时**或 ~270 H100 小时。注意 90 天过期：按“用不完”的现状，应**主动排批量任务**。
- **会话**【官方 FAQ】：Pro+ 在有 CU 时支持**连续执行最长 24 小时**（后台执行）；“空闲超时只在代码停止执行后才生效”；VM 最长寿命、空闲超时、GPU 类型“随时间变化、不公开”；CU 耗尽会被终止。FAQ 还写明免费/无余额时 SSH 等远控会被终止——有余额时 CLI 的 `colab exec/ssh` 属正常使用。
- **对大模型的实际限制**：①**磁盘与下载**：H3 全精度 ≈124GB、H3 + H3-Image 一起 >200GB，每次新 VM 都要重下（HF 带宽通常数百 MB/s 到 1GB/s，估 5–15 分钟）【推测，需首轮实测 `df -h` 与下载速度】；②**单卡**：只能 1 GPU，H3 官方多卡 SGLang 配方不可用，必须走单卡 FastH3 / ComfyUI / Unsloth 路线；③**FP4 只有 G4（Blackwell）有**，A100/H100 跑 H3 只能 FP8/nf4，G4 反而是本栈最佳卡；④24h 上限 → 任务要可断点续跑。

**选卡结论**：视频/图像/LoRA 一律 **G4**（96GB + FP4，CU/h 只有 H100 一半）；TTS/音乐/Foley/RIFE 用 **L4**；H100 只在 G4 分不到时兜底。

## 6. 推荐「Colab 模型栈」

| 类别 | 主 | 备 | 工作流位置 | 单次耗时（G4，估） | 部署难度 |
|---|---|---|---|---|---|
| 关键帧 / 编辑 | **MiniMax-H3-Image** + 彩铅风格 LoRA + 本/田鼠角色 LoRA | FLUX 3 Klein（+Base LoRA）；透明层用 Qwen-Image-2.1 RGBA | 补位（NB3 主力；开源做 LoRA 锁角色、批量变体、透明层） | 2048² ≈ 3 s/张（加载 ~2.5–6 分钟） | 中（diffusers/Unsloth 现成） |
| 图像 LoRA 训练 | **Unsloth（H3-Image）** | ai-toolkit（Qwen-Image-Edit-2511 / FLUX 3 Klein Base） | 一次性资产 | 150 步 ≈ 2 分钟，全流程 ~8 分钟 | 低–中 |
| 视频生成 | **MiniMax H3**：无 LoRA 时 FastH3 V2(NVFP4)；有 LoRA 时 bf16 base | LTX-2.5（首尾帧模板、IC-LoRA） | 补位（首尾帧衔接、长镜头、空镜、批量抽卡） | FastH3：5 s@1344×768 ≈ 37 s；bf16+LoRA：5 s@480p ≈ 1 分钟（加载 ~9 分钟） | **高**（144GB 权重、新框架） |
| 视频 LoRA 训练 | **Unsloth（H3，片段须带音轨）** | ltx-trainer（LTX-2.5，80GB 配置 → G4 可） | 一次性资产 | 12 段 × 400 步 ≈ 36 分钟 | 中 |
| 音乐 | **MiniMax Music 3** | ACE-Step 1.5 XL（MIT） | 主力（目前无） | 一首 1–3 分钟歌：分钟级 / ACE 秒级 | 中 / 低 |
| 音效 V2A | **HunyuanVideo-Foley XXL** | LTX-2.3 Foley-V2A LoRA | 补位（环境声铺底） | 8–10 s 片段 ≈ 数十秒（L4 可） | 低 |
| TTS | 现有 IndexTTS-2.5 / Qwen3-TTS / VoxCPM2 | **新增 Ming-3.0-tts-0.5B（MIT，副语言标签）** | 主力（已在用） | 秒级 | 低（同现有桥） |
| 口型 | **不用神经模型**：H3 生成即带口型 / 本地 2D 嘴型贴片 | LatentSync 1.6（仅当有人脸角色） | — | — | — |
| 超分 | **SeedVR2-7B** | FlashVSR v1.1 / LTX IC-LoRA Refine-Details | 后期（H3 768p → 1080p/2K 必经） | 5 s 1080p：分钟级【推测】 | 低–中 |
| 插帧 / 修复 | **RIFE 4.25** / LTX IC-LoRA Restore | GIMM-VFI | 后期 | 秒级 | 低 |

### 6.1 接入 `colab/run_job.py` 的方式（不改代码，只给方案）
1. **放开 GPU 选项**：`--gpu choices` 现为 `L4|G4`，加 `H100|A100` 作兜底；视觉类任务默认 G4，音频类默认 L4。
2. **任务类型分发**：沿用 job tar 协议，在 tar 内 `manifest.json` 加 `task` 字段（`h3img_gen` / `h3img_lora_train` / `h3_fl2va` / `h3_lora_train` / `music3` / `foley` / `seedvr2` / `ming_tts`），worker notebook 增加对应 cell，按 `task` 分发；产物仍打成 `result.tar` + md5，`colab_story.py` 的 import 校验（视频流/音频）可直接复用。
3. **摊薄加载成本**：H3 加载 ~9 分钟、下载 ~124–144GB，所以**一个 job = 一整集的所有补位镜头**（如 20–40 个 shot × 2–4 seed），而不是一镜一 job；`exec --timeout 0` 已满足长任务；worker 内每完成一个 shot 就写入 outbox，保证 24h 上限或断线时可部分回收。
4. **权重缓存**：TTS 现用 Drive `_cache/models`；但 100GB+ 的视频权重放 Drive 读速慢且占配额，建议**直接从 HF 下载到 `/content/`**（必要时 `hf_transfer`），只把 LoRA（几百 MB）放 Drive `_cache/loras/`。路径一律带 `/content/` 前缀（与现有约定一致）。
5. **LoRA 资产流**：本地从卡片库打包训练集（图像：PNG+txt；视频：带音轨 mp4+txt）→ `task=*_lora_train` job → 结果 tar 带回 `.safetensors` → 推送 Drive `_cache/loras/` → 后续生成 job 的 manifest 引用 LoRA 名。
6. **首轮验证清单**（建议下一个子任务做，属实测）：G4 实际分配成功率、`df -h /content` 磁盘、HF 下载速度、H3 bf16 加载时间、1 条 768p 5s 的 CU 消耗。

## 7. 风险与待核实
- **许可**：H3/H3-Image/Music3 区域排除美欧英韩（对国内账号影响小，但要署名/标注要求）；Qwen-Image-2.1、Fish Drama 3、PrismAudio、Woosh 为研究/非商用；小红书账号若有商业合作，用 Apache/MIT 备选（Qwen-Image-Edit-2511、ACE-Step、Ming-TTS、SeedVR2）。
- **2D 风格**：H3 底模偏 3D，**未做 LoRA 前不要评估 H3 画风**。
- **G4 可用性**：动态池，首轮实测分配成功率；准备 H100 兜底。
- **测速数据**多来自 Hao AI Lab / Nuva Lab（有商业利益）与 Unsloth 文档，需首轮实测校正。
- 未覆盖：H3 Ref2VA 在“卡通车辆 + 小动物”多角色同框的稳定性——只能实测。

## 来源
- HF API（2026-12-10 实查）：https://huggingface.co/api/models?author=Wan-AI 、…author=Qwen、MiniMaxAI、Lightricks、black-forest-labs、fishaudio、Tongyi-MAI、inclusionAI
- MiniMax H3 卡片：https://huggingface.co/MiniMaxAI/MiniMax-H3 ；H3-Image：https://huggingface.co/MiniMaxAI/MiniMax-H3-Image ；Music 3：https://huggingface.co/MiniMaxAI/MiniMax-Music3
- Qwen-Image-2.1：https://huggingface.co/Qwen/Qwen-Image-2.1 、https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo ；Edit-2511：https://huggingface.co/Qwen/Qwen-Image-Edit-2511 ；Layered：https://huggingface.co/Qwen/Qwen-Image-Layered
- FLUX 3 Image Klein：https://huggingface.co/black-forest-labs/flux-3-image-klein
- LTX-2.5：https://huggingface.co/Lightricks/LTX-2.5 、https://docs.ltx.io/open-source-model/usage-guides/lo-ra 、https://ltx.io/blog/how-to-train-a-character-lora
- MAGI-2-preview：https://huggingface.co/sand-ai/MAGI-2-preview 、https://huggingface.co/colinb83/MAGI-2-preview-NVFP4
- Kandinsky 6：https://huggingface.co/kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers
- Wan-Animate-2：https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B ；Wan 开源停在 2.2：https://howaiworks.ai/alibaba-wan-open-weights-stopped-at-2-2/
- H3 显存/速度：https://nuvalab.ai/blog/run-minimax-h3-locally-gpu-vram-requirements/ 、https://nuvalab.ai/blog/minimax-h3-inference-speed-steps-generation-time/
- Unsloth：https://unsloth.ai/docs/models/minimax-h3/fine-tune-minimax-h3 、https://unsloth.ai/docs/models/minimax-h3-image/fine-tune-minimax-h3-image
- H3 2D 风格 LoRA：https://civitai.com/models/2783657 ；fal 训练器：https://fal.ai/learn/devs/how-to-train-a-lora-for-minimax-h3
- 排行汇总：https://theailiveshow.com/leaderboard/open-models/ 、https://fuser.studio/articles/best-open-source-video-models
- 音频：https://huggingface.co/ACE-Music/Ace-Step1.5 、https://github.com/Tencent-Hunyuan/HunyuanVideo-Foley 、https://huggingface.co/Lightricks/LTX-2.3-22b-LoRA-Foley-V2A 、https://huggingface.co/inclusionAI/Ming-3.0-tts-0.5B 、https://huggingface.co/fishaudio/drama-3 、https://huggingface.co/IndexTeam/IndexTTS-2.5 、https://www.cartesia.ai/learn/open-source-tts 、https://huggingface.co/FunAudioLLM/PrismAudio
- 唇形：https://sync.so/blog/the-best-free-open-source-lipsync-tools 、https://domoai.app/blog/best-ai-lip-sync-video-tool 、https://huggingface.co/meituan-longcat/LongCat-Video-Avatar-1.6
- 后期：https://huggingface.co/ByteDance-Seed/SeedVR2-7B 、https://huggingface.co/JunhaoZhuang/FlashVSR-v1.1 、https://invideo.io/blog/ai-video-upscalers/ 、https://huggingface.co/Comfy-Org/Frame-Interpolation
- Colab：https://research.google.com/colaboratory/faq.html 、https://flaviocopes.com/google-ai-ultra-gpus/ 、https://fastero.com/blog/colab-compute-units 、https://news.sulat.com/2026/11/22/google-ai-ultra-colab-credits/ 、https://cloud.google.com/blog/ja/products/compute/introducing-g4-vm-with-nvidia-rtx-pro-6000
