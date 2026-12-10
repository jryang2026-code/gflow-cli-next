# W3：paoma-dub 音频与双语字幕升级报告

> **完成日期**：2026-12-10 ｜ **仓库**：`/Volumes/1TB/个人项目/paoma-dub`
> **遵循共识**：[WORKFLOW_V2.md](/Volumes/1TB/个人项目/gflow-cli-next/next/research/WORKFLOW_V2.md)（Gemini API **仅用于 TTS**，不调 API 翻译或生成音乐）

---

## 1. 改动清单

| 文件 | 变更说明 |
|---|---|
| [src/paoma_dub/story_tts.py](/Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_tts.py) | **新增**：TTS v2 主管线——统一 `gemini-3.8-flash-tts`、`VoiceRegistry` 持久化音色设计（`voices.create(..., store=True)`）、内联标签派生与 `lint_production`、同镜双人合并合成与静音谷切分、默认 3 版抽卡 + 本地 `mlx_whisper`（`whisper-large-v3-turbo`）CER / 时长 / 语速 / 削波 / 响度 / 尾音质检择优、低分句自动单轨补抽（`<60` 分补 2 版）、候选缓存与成本记账（`run_id` 加短 UUID 防同秒碰撞） |
| [src/paoma_dub/story_music.py](/Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_music.py) | **新增**：外部配乐与拟音消费接口——解析与校验 `work/music/manifest.json`（`theme` / `score` / `sting`）与 `work/foley/manifest.json`（含 `work/foley/<shot_id>.wav` 零配置回退）、按类型目标响度归一、交叉淡化循环、非循环短音频尾音淡出修复、静音占位生成器（`write_placeholder_manifest` / `write_placeholder_foley_manifest`） |
| [src/paoma_dub/story_audio.py](/Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_audio.py) | **更新**：`mix_story` 接入外部 `work/music` 与 `work/foley`（存在即替代内置合成乐/同镜拟音）、对白 sidechain 避让（默认 `-12 dB`，支持 manifest 自定义 `duck_db` 与单 cue `duck: false`）、母带目标 `-16 LUFS / -1 dBTP`（编码前 `-1.5 dBFS` 留余量）并输出 `mix_report.json` |
| [src/paoma_dub/story_assemble.py](/Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/story_assemble.py) | **更新**：`build_timeline` 透传 `text_en` 与 `end_card_en` 并支持 `--vo`；中英双行 ASS 烧录（中上英下、5% 安全区 `MarginL/R=96, MarginV=59`、`Yuanti SC` 60px 白色 + `Arial Rounded MT Bold` 42px 暖奶油色 + `#543322` 暖棕描边）；`export_subtitles` 同目录导出 `.zh.srt` / `.zh.ass` / `.en.srt` / `.en.ass`；支持 `--suffix` 不覆盖既有成片；AAC 混流后自动二次校准响度满足 `-16.0 LUFS ±0.5 / ≤ -1.0 dBTP` |
| [src/paoma_dub/cli.py](/Volumes/1TB/个人项目/paoma-dub/src/paoma_dub/cli.py) | **更新**：`paoma story voices` 切至 v2（`--takes` / `--out` / `--merge` / `--force` / `--legacy`）；新增 `paoma story lint` 与 `paoma story music-placeholder`；`paoma story assemble` 新增 `--vo` 与 `--suffix` |
| [config/series_voices/ben.json](/Volumes/1TB/个人项目/paoma-dub/config/series_voices/ben.json) | **新增**：《小挖掘机本》全系列 9 角色音色注册表，已通过 `voices.create` 固化本集 4 角色 `voice_id`（`narrator`、`ben`、`mouse_a`、`mouse_b`） |
| [episodes/ben-s01e03/production.json](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/production.json) | **更新**：补齐 10 句儿童简短英文 `text_en`、关联 `tts_cast`（`../../config/series_voices/ben.json`）与 `end_card_en: "The End"` |
| [tests/test_story_assemble.py](/Volumes/1TB/个人项目/paoma-dub/tests/test_story_assemble.py) & [tests/test_story_audio_v2.py](/Volumes/1TB/个人项目/paoma-dub/tests/test_story_audio_v2.py) | **更新/新增**：修正安全区断言，补齐双语字幕导出、TTS v2（lint/标签/固化音色/质检/3 版择优/缓存/计价）与配乐拟音静音占位+侧链避让+母带单测 |

> 未触碰其他代理文件（`package_*.py`、`publish_xhs.py`、`package_cli.py`、`colab_post.py`）与原有 `renders/ben-s01e03_16x9_1080p.mp4`。

---

## 2. TTS v2 架构与 `ben-s01e03` 实测质量对比

### 2.1 角色音色持久化（`config/series_voices/ben.json`）
已通过 `client.voices.create(type="prompted", store=True, api_version="v1beta")` 固化以下 4 个出镜角色（含柔和防刺耳护耳约束 `safety_style`）：
- `narrator`（泡妈旁白，基底 `Kore`）：`voice_kaj9qu34c8rb`
- `ben`（本，基底 `Puck`）：`voice_9bwmtmsbihay`
- `mouse_a`（金棕田鼠，基底 `Leda`）：`voice_5ffobw0m0xhl`
- `mouse_b`（灰棕田鼠，基底 `Zephyr`）：`voice_i5uqsoqusmpe`
- 其余 5 个系列常驻角色（`karla` / `willi` / `kiki` / `rudi` / `felix`）已预置 `design_prompt` 与 `base_voice`，首次出场时自动创建并回写。

### 2.2 旧版（v1 单版预置音色）vs 新版（v2 固化音色 + 3 版择优 + 弱句补抽）
使用同一套本地 `mlx_whisper`（`whisper-large-v3-turbo`）与 `score_take` 对 [tmp/backup_w3/ben-s01e03_vo/](/Volumes/1TB/个人项目/paoma-dub/tmp/backup_w3/ben-s01e03_vo)（旧版）与 [episodes/ben-s01e03/work/vo_v2/](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/work/vo_v2)（新版）逐句评分：

| 台词 | 旧 v1 得分 | 旧 CER | 旧时长 | 新 v2 选中 | 新 v2 得分 | 新 CER | 新时长 | 变化要点 |
|---|---:|---:|---:|---|---:|---:|---:|---|
| `sh010_01_narrator` | 87.3 | 0.00 | 6.83s | `single_t2.wav` | **83.1** | 0.00 | 7.37s | 固化泡妈音色，发音 0 错，略舒缓 |
| `sh020_01_ben` | 78.7 | 0.05 | 5.28s | `single_t3.wav` | **100.0** | 0.00 | 5.90s | 满分；修正旧版尾字“啦→了” |
| `sh030_01_mouse_a` | 73.0 | 0.10 | 2.10s | `single_t1.wav` | **88.0** | 0.10 | 2.37s | 派生 `<short pause>`，修复旧版吞掉开头“本！” |
| `sh040_01_mouse_b` | 37.7 | 0.14 | 5.84s | `single_t5.wav` | **38.4** | 0.14 | 6.80s | 拦截 `merged_t3` 复读幻觉（CER 0.93）；自动补抽单轨较合并版（27.3 / 7.90s）提分 +11.1 |
| `sh040_02_ben` | 77.5 | 0.06 | 3.30s | `merged_t3.wav` | **85.0** | 0.00 | 2.97s | 双人合并自然接话，CER 降至 0.00 |
| `sh050_01_narrator` | -26.8 | 1.00 | 8.34s | `single_t3.wav` | **80.7** | 0.12 | 7.78s | 修复旧版严重失真/转写幻觉（仅余“本/挖臂”同音字） |
| `sh060_01_mouse_a` | 61.4 | 0.31 | 3.69s | `merged_t1.wav` | **89.3** | 0.08 | 3.67s | 修复旧版误读“站起来了，白岸” |
| `sh060_02_mouse_b` | 53.6 | 0.18 | 3.90s | `merged_t2.wav` | **80.8** | 0.00 | 3.37s | 修复旧版多读“呼”及“小翁车”，CER 0.00 |
| `sh070_01_narrator` | 81.9 | 0.00 | 5.87s | `merged_t2.wav` | **78.9** | 0.00 | 6.24s | 双人合镜自然承接，CER 0.00 |
| `sh070_02_ben` | 87.0 | 0.00 | 4.00s | `merged_t2.wav` | **62.7** | 0.06 | 4.17s | 尾音略紧凑触发 `-15` 软扣分，发音准确 |
| **合计 / 均值** | **61.13** | **0.185** | **49.15s** | — | **78.68 (+17.55)** | **0.051 (-73%)** | **50.63s** | 全部 10 句 `passed=true`，零削波 |

- 全部候选音频与评分记录存于：[episodes/ben-s01e03/work/vo/candidates/](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/work/vo/candidates)（每句 `scores.json` + 汇总 `summary_*.json`）。

### 2.3 TTS 花费统计（按官方单价）
记账文件：[episodes/ben-s01e03/work/tts_usage.jsonl](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/work/tts_usage.jsonl)

| 批次 | 请求数 | 输入 Tokens | 输出 Tokens | 合成总时长 | 促销价（≤2026-12-31，`$0.50/$9.00`） | 标准价（2027-01 起，`$1.00/$18.00`） |
|---|---:|---:|---:|---:|---:|---:|
| v2 主跑（7 组×3 版，含 3 组双人合并） | 21 | 501 | 4,204 | 167.94s | **$0.0381** | $0.0762 |
| v2 弱句补抽（`sh040_01_mouse_b` 单轨×2） | 2 | 32 | 347 | 13.87s | **$0.0031** | $0.0063 |
| **v2 合计** | **23** | **533** | **4,551** | **181.81s** | **$0.0412（≈¥0.30）** | **$0.0825（≈¥0.60）** |
| 对照：旧 v1（10 句×1 版） | 10 | 166 | 1,235 | ~49.2s | $0.0112 | $0.0224 |

> 换算至 5 分钟正片（约 30 句、双人合并后约 20 组×3 版 ≈ 60 次请求，合成量 ~540s / 13,500 tokens）：促销期仅 **~$0.12/集**，2027 标准价 **~$0.24/集**，每月 20 集不到 **$5/月**，远低于 $100 预算上限。

---

## 3. 中英双字幕方案

- **零 API 翻译**：`production.json` 每句台词由脚本阶段填写 `text_en`；缺失时 `paoma story lint` 与 `assemble` 仅输出警告，不调用翻译 API。
- **烧录样式**（1920×1080）：
  - **安全区**：左右 5%（`MarginL=MarginR=96`），底部 `MarginV=59`（≥5% 安全边），底部居中（`Alignment=2`）。
  - **中上英下**：中文主行 `Spoken`（`Yuanti SC` 60px，纯白 `#FFFFFF`，暖棕描边 `#543322` 4.4px + 柔影 1.2px）；英文次行 `SpokenEN`（`Arial Rounded MT Bold` 42px，暖奶油 `#FFF3C9`，暖棕描边 3.4px + 柔影 1.0px），通过 `\N{\rSpokenEN}` 组合。
  - **片头/片尾卡**：同步渲染双语副标题（`title_en` / `end_card_en`）。
- **独立字幕轨导出**：`assemble` 在 `renders/` 同目录自动生成 `.zh.srt`、`.zh.ass`、`.en.srt`、`.en.ass`。

---

## 4. 配乐 / 拟音消费接口（Manifest 规范与验证）

### 4.1 `work/music/manifest.json`
文件路径相对 `work/music/`，支持 `title` / `end` 与任意 `shot_id`：
```json
{
  "version": 1,
  "duck_db": -12,
  "cues": [
    {
      "id": "theme_open",
      "type": "theme",
      "file": "theme_open.wav",
      "from_shot": "title",
      "to_shot": "title",
      "loop": false,
      "fade_in": 0.0,
      "fade_out": 1.0,
      "gain_db": 0.0,
      "offset_sec": 0.0,
      "duck": true
    },
    {
      "id": "score_act1",
      "type": "score",
      "file": "score_act1.wav",
      "from_shot": "sh010",
      "to_shot": "sh020",
      "loop": true,
      "fade_in": 1.0,
      "fade_out": 1.5
    },
    {
      "id": "lift_sting",
      "type": "sting",
      "file": "lift.wav",
      "from_shot": "sh050",
      "offset_sec": 0.4,
      "fade_out": 0.3,
      "duck": false
    }
  ]
}
```
- **类型与默认目标响度**：`theme`（-20 LUFS，主题曲）、`score`（-27 LUFS，分场配乐）、`sting`（-24 LUFS，短转场/点缀，默认 `duck: false`）。
- **循环与淡入淡出**：`loop: true` 自动以 0.25s 交叉淡化铺满 `from_shot` 起点至 `to_shot` 终点；`loop: false` 保留实际音频长度并在音频真实尾端施加 `fade_out`。

### 4.2 `work/foley/manifest.json`
```json
{
  "version": 1,
  "items": [
    {
      "id": "sh050_foley",
      "shot": "sh050",
      "file": "sh050_foley.wav",
      "offset_sec": 0.0,
      "gain_db": 0.0,
      "fade_in": 0.03,
      "fade_out": 0.2,
      "loop": false,
      "replace_synth": true
    }
  ]
}
```
- 无 `manifest.json` 时自动扫描 `work/foley/<shot_id>.wav`；`replace_synth: true` 自动跳过该镜内置合成拟音。
- **静音占位验证**：在临时目录用 `write_placeholder_manifest` + `write_placeholder_foley_manifest` 驱动 `ben-s01e03` 真实时间线混音，确认命中 5 条配乐 cue + 7 条拟音 stem，母带实测 **`-16.00 LUFS / -2.88 dBFS`**；并在单测中用可听测试音验证对白区间 BGM 侧链压低 >7 dB（目标 `-12 dB`）。

---

## 5. `ben-s01e03` v2 成片交付与 QA

- **主成片**：[episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.mp4](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.mp4)（原 `ben-s01e03_16x9_1080p.mp4` 完整保留）
- **外挂字幕**：
  - [ben-s01e03_16x9_1080p_v2.zh.srt](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.zh.srt) / [.zh.ass](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.zh.ass)
  - [ben-s01e03_16x9_1080p_v2.en.srt](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.en.srt) / [.en.ass](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/ben-s01e03_16x9_1080p_v2.en.ass)
- **质检报告与抽帧总览**：[qa_16x9_1080p_v2.json](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/qa_16x9_1080p_v2.json) ｜ [qa_contact_sheet_v2.png](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/renders/qa_contact_sheet_v2.png)
- **QA 指标**：`1920x1080 @ 24fps H.264 + AAC 48kHz`，时长 `71.42s`（1714 帧，音画零漂移），集成响度 **`-16.09 LUFS`**，真峰值 **`-2.86 dBTP`**（`loudness_ok: true`），视觉抽帧确认片头/片尾及全部 7 镜双语字幕均单行清晰、居中无越界。

---

## 6. 测试与遗留

- **测试全绿**：`uv run pytest -q` → **78 passed, 3 skipped**（新增 9 个测试，覆盖 TTS v2、双语字幕与配乐/拟音 manifest）。
- **遗留 / 后续建议**：
  1. `ben-s01e03` 实际时长 `71.42s`（旧版 `70.83s`），超过 `target_runtime_sec: 60`（±10% 上限 66s），主要因 `sh010`（7.37s > 6s）与 `sh040` 两句含拟声吹气“呼……”共占 ~10.1s；后续写分镜脚本可按 3.5 字/s 预留镜头时长或精简拟声省略号。
  2. `config/series_voices/ben.json` 其余 5 个未在本集出场的角色（`karla`/`willi`/`kiki`/`rudi`/`felix`）待下集登场时会自动触发 `voices.create` 固化。
  3. 当前 v2 成片仍使用内置合成配乐（未写入静音占位到正式集目录以免静音 BGM），待 Flow Music / 外部配乐就位后放入 `work/music/` 与 `manifest.json` 即可零代码切换。
