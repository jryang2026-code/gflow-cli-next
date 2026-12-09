# gflow-next

《小挖掘机本》这类 2D 彩铅绘本动画的离线规划层：卡片库 → 提示词编译 → lint → 路由 dry-run。
本包**不联网、不打开 Flow、不运行 gflow**；生成由后续 adapter（P1/P3/P4/P5）和调度器（P7）负责。

```bash
cd next/gflow-next
uv sync
uv run pytest                      # 55 个离线测试
uv run gflow-next --help
```

## 模块地图

| 路径 | 作用 | 状态 |
|---|---|---|
| `contracts/` | v1 契约（pydantic）：`JobSpec`、`RoutePlan`、`AssetRevision`、`EpisodePlan`、`ShotSpec`、`CompiledPrompt`、`LintReport`、`UiTask`/`UiResult`、`ErrorEnvelope`；`lifecycle.py` 是提交状态机（not_sent → sending → accepted/unknown → completed）；`ports.py` 是 adapter 要实现的 Protocol | 完成 |
| `schemas/` | `gflow-next schemas export` 导出的 v1 JSON Schema；`r4_cards.schema.json` 是 R4 卡片 schema（用于 `cards validate`） | 完成 |
| `episode.py` | 读取 paoma-dub `production.json`；复现旧脚本的提示词拼法（lint 对照基线） | 完成 |
| `assets/cards.py` | 卡片模型（风格圣经/角色/场景/道具）、本地目录读写、R4 文档互转、合并、校验 | 完成 |
| `assets/importer.py` | `cards import-episode`：从 production.json 推导卡片和镜头**草稿** | 完成（启发式） |
| `assets/colors.py` | 抠像色与配色撞色检查（ΔE） | 完成 |
| `prompts/templates/` | R4 的 10 个模板 + `manifest.yaml`（目标、长度、参考图上限）；改动记录见其中 README | 完成 |
| `prompts/template.py` | R4 模板语法渲染器 + 规范化 | 完成 |
| `prompts/compiler.py` | ShotSpec + 卡片 → `CompiledPrompt` | 完成 |
| `prompts/lint.py` + `lint_rules.yaml` | R4 的 L01–L46 规则，另加 L06（占位符）、L47（时长不受模型支持） | 完成 |
| `routing.py` + `data/model_registry.yaml` | 读注册表（R3 数据文件）→ 每个任务的 `RoutePlan`；整集 DAG 与积分估算 | 完成 |
| `cli.py` | `gflow-next` 命令 | 完成 |
| `adapters/upstream.py` | P1：只通过子进程调 `gflow` CLI（见下文"上游依赖"） | 空壳 |
| `adapters/ego/` | P3：`EgoBridge` Protocol | 空壳 |
| `adapters/computer_use.py` | P5：任务文件布局 + `UiQueuePort` | 空壳 |
| `adapters/flow_shapes.py` | P4：`ShapeCatalog` Protocol | 空壳 |
| `adapters/external_image.py` | gpt-image / Gemini API：`ExternalImageProvider` Protocol | 空壳 |
| `scheduler/` | P7：`Scheduler`、`BudgetLedger` Protocol | 空壳 |

依赖方向：业务模块 → `contracts`；adapter 实现 `contracts.ports`；`cli.py` 负责组装。

## 卡片目录约定

```
<library>/
  style/style_bible.json                 风格圣经（唯一，逐字进每条提示词）
  characters/<id>/card.json  refs/…      角色卡
  scenes/<id>/card.json      refs/…      场景卡（R4 里叫 set；setups 里每个机位有一张 plate）
  props/<id>/card.json       refs/…      道具卡
  episodes/<episode_id>/shots.json       该集的 ShotSpec 列表
```

- 所有文件都是普通 JSON，原子写入（临时文件 + rename），可以直接手改。
- 参考图复制到卡片的 `refs/` 下，路径相对卡片目录，并记录 `sha256`。`cards validate` 会重新计算哈希，图被改过就报 `sha256 drift`。文件名冲突时自动加哈希前缀。
- 卡片字段遵循 `R4_cards.schema.json`，另有扩展：`id`、`revision`、`draft`、`notes`、`aliases`（道具的旧叫法，只给 lint 用）、`palette`、`count`（群体角色，如两只田鼠是 2）、`flow_binding`。
- `flow_binding` 预留给 P2 同步：`project_id`、`entity_id`、`entity_kind`、`media_ids`（参考图 sha256 → Flow 媒体 id）、`last_synced_at`、`state`。本包只读写这个字段，不做同步。
- 纠错条目 `corrections[].trigger`：`always | video_only | image_only | visible | when_in_frame | when_paws_visible | shot_size>=medium | author_note`。`author_note` 是写给人的备注，编译器不会注入。
- 卡片 digest 不包含 `flow_binding`，同步状态变化不会让提示词失效。

## 命令

```bash
EP=../../../paoma-dub/episodes/ben_birthday_ep01
LIB=~/paoma-library          # 或 export GFLOW_NEXT_LIBRARY=…

# 1) 从 production.json 起草卡片和 28 个镜头（全部标 draft，拷贝并哈希参考图）
uv run gflow-next cards import-episode $EP/production.json --library $LIB
#    已有库时只补新 id；--force 才覆盖

# 2) 叠加人工精修的卡片（本包附带 R4 示例扩展版：本/田鼠/卡拉/菲利克斯/红桶/布包 + s09/s17/s18/s20）
uv run gflow-next cards import-r4 examples/ben_birthday_ep01.cards.r4.json \
    --library $LIB --base-dir $EP --episode-id ben_birthday_ep01

uv run gflow-next cards list --library $LIB
uv run gflow-next cards show prop:red_pail --library $LIB
uv run gflow-next cards validate --library $LIB          # 有 error 时 exit 1

# 3) 编译单条提示词（stdout 是提示词，stderr 是参考图顺序、lint、警告；lint 拦截时 exit 2）
uv run gflow-next prompt compile --episode $EP/production.json --shot s18 --target omni --library $LIB
uv run gflow-next prompt compile --episode $EP/production.json --shot s20 --target nb3_keyframe --library $LIB --json --out s20.json
uv run gflow-next prompt compile --target nb3_layer_character --entity ben --library $LIB
uv run gflow-next prompt compile --target nb3_layer_prop --entity prop:red_pail --state closed \
    --scale-anchor "the front edge of Ben's yellow wheel" --library $LIB
uv run gflow-next prompt compile --target nb3_fix_edit --change "remove the second red pail on the right" \
    --keep "Ben, the two field mice and the giant red pail on the left" --library $LIB

# 4) lint：任意文本，或旧脚本当年拼出的提示词
uv run gflow-next prompt lint prompt.txt --target omni
uv run gflow-next prompt lint --episode $EP/production.json --shot s17 --legacy video --library $LIB

# 5) 整集 dry-run：关键帧 → QA → 视频 → 超分，含路由理由和积分估算
uv run gflow-next plan --episode $EP/production.json --library $LIB --summary --out plan.json
uv run gflow-next plan --episode $EP/production.json --policy policy.yaml   # 不给 --library 时用内存草稿

uv run gflow-next registry                       # 列出注册表里的模型
uv run gflow-next schemas export                 # 重新导出 v1 JSON Schema
uv run gflow-next schemas check record.json      # 按 kind 解析一条记录，失败时输出 ErrorEnvelope
```

编译目标：`nb3_keyframe`、`nb3_layer_character`、`nb3_layer_set`、`nb3_layer_prop`、`nb3_fix_edit`、`omni`、`veo`、`gptimage_keyframe`、`gptimage_layer`、`gptimage_edit`（别名见 `prompts/templates/manifest.yaml`）。

`policy.yaml` 的字段（都可省略）：

```yaml
video_resolution: 720p
account_tier: free_or_pro        # Veo Lite 按条计价时用的档位：free_or_pro | ultra | ultra_20x_only
authorized_external: []          # 例如 [gemini_api_nano_banana_3]；不在列表里的外部 provider 不会被选中
prefer_veo_for_static: true
upscale: 1080p
keyframe_count: 1
```

注册表是数据文件 `src/gflow_next/data/model_registry.yaml`（由 R3 迁入）。R2 实测结果和它不一致时，直接改这个文件，或用 `--registry` / `GFLOW_NEXT_REGISTRY` 指向改过的副本。`capability_revision` 的值是 `updated_at+文件哈希`，会写进每个 RoutePlan。

## 编译器做什么

- 描述符逐字复制：图像提示词用 `canonical_descriptor`，视频提示词用 `short_descriptor`；角色超过 3 个时图像提示词也改用 short，以控制长度。
- 参考图顺序固定为：角色 identity 图 → 机位 plate → 画内道具图 → `extra_refs`，每张写一句 `Image N is … — use it only for …`。镜头里写了 `keyframe.refs` 时按它的顺序。
- 不变量和纠错短语：按 `inject_when` / `trigger` 注入；内容已经被描述符覆盖（实词全部出现）的不重复写。
- 道具：图像里写数量、位置、尺寸锚，景别 ≥ 中景时写区分特征；画外道具写构图句。视频里静止道具只在 Continuity 出现一次（"the only pail … stays exactly where it is"），`Avoid` 自动加 "a second pail"。
- 视频：Omni 用 `[0-3s]`，Veo 用 `[00:00-00:03]`；运镜句来自 `camera_move`（或其 `sentence` 原文）。镜头在动时，风格句里的 "steady camera" 分句会被去掉。
- `input_digest` = sha256(编译器版本、目标、模板、风格圣经、镜头、所用卡片 digest、选项)。只有引用了某张卡的镜头会在这张卡改动后失效。
- 编译结果不会再交给 LLM 改写。

## 偏离 R1/R4 设计的地方

- **单人本地**：去掉 claim epoch、fencing、租约和 SQLite，状态一律用 JSON 文件加原子写。`UiTask` 是精简版，没有 `claim_epoch`（带这个字段的记录会被拒绝）；`authorization.max_submits ≤ 1`，`submit` 只允许在 `intent=execute`、`phase=not_sent` 时出现。
- **上游依赖**：不 import `gflow_cli`，P1 只通过子进程调 `gflow` CLI（加 `--json`），所以本包不依赖 playwright/mcp。
- **模板改动**（详见 `prompts/templates/README.md`）：Omni Continuity 改用编译器生成的句子；Veo 时间段改用 `beat_lead`；道具设定图去掉写死的"本的轮子"；场景段改为 `show_geometry`/`background_sentence`；总数句缩短；分层素材的长度上限提到 1400（R4 原定的 900–1200 比模板固定文字加描述符还短）。
- **L26** 视频提示词不检查"画外构图句"（i2v 的首帧已经决定了构图，R4 自己的 s20 视频示例里也没有这句）。**L39** 是简化启发式（对照场景 `axis` 里的 "faces frame-left/right"）。
- **新增规则**：L06（`<TODO>` 或未渲染槽位，error）、L47（时长不在模型支持范围，error）。
- **Omni 参考图上限按 6**（Omni API 文档），不按 gflow 目录的 7。
- **s18 时长**：production.json 写 9 秒，R4 §5.1 写 10 秒。示例卡片按 9 秒重排了时间段。
- `brushing_car_wash_ep01` 没有 production.json（只有配音用的 episode.json），`import-episode` 不支持这一集。

## import-episode 的启发式（结果都需要人工确认）

- 风格圣经：`look` 按逗号分句，凑满 260 字作为 `medium_descriptor`；`negative` 里的 "no X" 转成 Avoid 名词（photorealism → photographic look），"extra/duplicated" 这类改由计数句承担，不进 Avoid。
- 角色：`refs` 里的 `char_<id>` / `sheet_<id>`；英文描述取自旧提示词里 "Name the … (…)" 的写法；括号里的 "no …" 记进 notes，不进描述符；挖掘机类角色自动加 `part_lexicon: bucket → digger scoop`，镜头文字里的 "his/digger bucket" 同步改名。
- 道具：旧提示词里带修饰语的常见道具名词（bucket、bundle、bell、cake…），按"颜色 + 中心词"合并，所有写法记为 `aliases`。
- 场景：continuity_rules 里一起出现的 plate（scene_11/21/25）合成一个场景，每张 plate 是一个 setup；找不到英文描述时写 `<TODO …>`，lint L06 会拦住。
- 镜头：中文 `camera` 映射景别、角度、运镜；`motion` 按分句平均切成 2–4 段；运镜分句移到 `camera_move`，否定分句丢弃并记 notes；旧字段保存在 `source`。

## 留给后续包的接口

- P1 `adapters/upstream.py`：实现 `contracts.ports.GenerationPort`（prepare/quote/submit/reconcile/fetch）。在 `submit` 之前要把 `sending` 写进 checkpoint。
- P2 `assets/`：读写卡片的 `flow_binding`，用 `CardLibrary.card_digest` 和 `RefSpec.sha256` 做同步键；`FlowProjectPort` 负责远端操作。
- P3/P4/P5：分别实现 `EgoBridge`、`ShapeCatalog`、`UiQueuePort`；CU 任务文件放在 `.gflow-next/runs/<run_id>/ui/<task_id>/`。
- P7 `scheduler/`：消费 `EpisodePlan.entries`（`depends_on` 就是 DAG），用 `lifecycle.check_transition` 推进状态，预算走 `BudgetLedger`。
- 契约有变更时改 `contracts/`，再运行 `gflow-next schemas export`；`tests/test_contracts.py` 会检查已提交的 schema 是否过期。
