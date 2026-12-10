# 工作流 v2：质量优先（共识稿，2026-12-10）

## 用户已拍板
| 项 | 决定 |
|---|---|
| 成本原则 | 质量最优。Flow 积分不省；Gemini API ≤100 美元/月内该用就用；Colab 用足 |
| 交付 | 16:9 1080p 正片，每集 4–6 分钟（约 25–35 镜） |
| 语言 | 中文配音 + 中英双字幕 |
| 对白 | TTS 为主（Gemini 3.8 Flash TTS，`voices.create` 固化角色音色）；Omni 原生音频只作环境声/备选 |
| 审片 | AI 初审（子代理看总览图/抽帧逐镜打分、不合格重拍，不走 API）+ 用户终审（总览图 + 成片） |
| Colab | 专项补强：角色/风格 LoRA、超分（SeedVR2）、插帧（RIFE）、音乐/拟音、开源 TTS 备选；不与 Flow 并跑主生成 |
| 音乐 | 系列主题曲（中文儿歌，带歌词）+ 每集原创分场配乐（自动避让对白）+ 拟音 + 主题曲 MV 单独发布 |
| 包装 | 封面用 NB3 或 gpt-image 2.6；标题、简介、置顶评论由 Antigravity Gemini 4 Neon（medium）撰写 |
| 浏览器 | **全部迁移到 ego-browser**：Flow 所有操作（含正式档提交、超分）与小红书发布，不再依赖上游 Playwright |
| 终点 | ego-browser 上传小红书创作者中心：视频 + 封面 + 文案 + AI 声明 + 合集，存草稿/定时；发布前用户确认一次 |

## 预算（用户 12-10 修正）
- 产能目标：**每月约 20 集**（4–6 分钟）。
- **Gemini API 只用于 TTS**（`gemini-3.8-flash-tts`，5 分钟约 $0.14/集；可每句多抽几版择优），月度远低于 100 美元。
- 视频、关键帧、封面、配乐（Flow Music）全部走 Flow 积分；NB3 走 Flow（0 点）。
- 脚本/分镜打磨、AI 初审（视觉 QA）、文案均由**子代理**（Claude / Codex / Antigravity，会员订阅）完成，不花赠金。
- R7 的 $8.5/集 估算作废（它把脚本、QA、Lyria、NB3 API 都算进了 API）。

## 调研结论摘要
- R7（Gemini API）：TTS = `gemini-3.8-flash-tts`；`lyria-realtime-exp` 12-15 关停，配乐可用 `lyria-3.5`（约 $0.08/首）；Gemini 4 做脚本打磨与视觉 QA（5 分钟正片 QA 约 $3）；5 分钟正片 API 成本约 $8.5/集。
- R8（Colab）：G4 96GB 首选，余额约 4985 CU（90 天过期）。开源栈：图像 MiniMax-H3-Image（风格/角色 LoRA），视频 MiniMax H3（补位，需彩铅 LoRA），音乐 MiniMax Music 3 / ACE-Step，音效 HunyuanVideo-Foley，超分 SeedVR2，插帧 RIFE，TTS 备选 Ming-3.0-tts。
- R6（Flow 质量上限与音乐）：进行中。

## 待 R6 后确认
- 主题曲与配乐引擎：Flow 音乐 / Lyria 3.5 / MiniMax Music 3 —— 生成同题样本供用户试听后定。
- Omni 最高档（分辨率、时长）、视频 4K/1080p 超分在 Flow 与 SeedVR2 之间的取舍。
- Flow 工具（Image Extract / Shot Explorer 等）真实费用与价值。
