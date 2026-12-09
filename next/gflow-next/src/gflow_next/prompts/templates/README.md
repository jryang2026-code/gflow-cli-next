# R4 提示词模板

模板语法：`{{slot}}` 为槽位，`{{#list}}…{{/list}}` 为循环，`[[if cond]]…[[/if]]` 为条件块。槽位名与 `../R4_cards.schema.json` 字段对应。编译器把每个块编成一句或一行，空块整行删除。顺序就是输出顺序，不要重排。

| 文件 | 用途 | 目标长度（字符） | 硬上限 |
|---|---|---|---|
| `nb3_keyframe.tmpl` | Nano Banana 3 关键帧（i2i，带参考图） | 700–1200 | 1400 |
| `nb3_layer_character.tmpl` | 分层素材：单角色、纯色抠像底 | 350–700 | 1000 |
| `nb3_layer_set.tmpl` | 分层素材：空场景板（无角色） | 450–900 | 1200 |
| `nb3_layer_prop.tmpl` | 分层素材：单道具板（带尺寸锚） | 300–600 | 900 |
| `nb3_fix_edit.tmpl` | 关键帧局部修正（只改 X） | 200–500 | 800 |
| `video_omni.tmpl` | omni-1.2-flash i2v / r2v / 首尾帧 | 500–1100 | 1400 |
| `video_veo.tmpl` | Veo 3.1 Lite（i2v / ingredients / frames） | 500–1200 | 1400 |
| `gptimage_keyframe.tmpl` | gpt-image 补位：关键帧 | 600–1300 | 1800 |
| `gptimage_layer.tmpl` | gpt-image 补位：透明底素材 | 300–700 | 1000 |
| `gptimage_edit.tmpl` | gpt-image 补位：局部修正 / 去重复道具 | 200–600 | 900 |
| `lint_rules.yaml` | 自动打分规则（见 R4_prompting.md 第 6 节） | — | — |

所有模板共用的编译约定：

1. 描述符逐字复制：`canonical_descriptor` 在一条图像提示词里只出现一次（首次提及），之后用 `name`。视频提示词用 `short_descriptor`。
2. 参考图标注：参考图按传入顺序逐一写成 `Image N is … — use it only for …`。数量和顺序必须与 `--ref` 一致。
3. 道具：画面内的每个道具都写数量、位置和尺寸锚；画面外的固定道具写成构图句（例如 `framed so that … is outside the frame`），不要只写一个否定。
4. 否定：正文里用正面描述。末尾 `Avoid:` 只放名词短语，最多 8 项，不放动作。
5. 不写胶片规格（35mm、film grain、IMAX）、不写 `cinematic`，不写 8k/masterpiece 这类 SD 时代关键词。

## gflow-next 迁入后的改动（相对 R4_templates 原稿）

- `manifest.yaml`：新增，登记每个编译目标的模板、上下文类型、lint 标签、长度区间和参考图上限（Omni 按 6 张）。
- `video_omni.tmpl`：Continuity 改用编译器生成的 `continuity_sentence`（单角色 "X keeps …"，群体角色 "Exactly two field mice: …"），并追加触发的纠错短语 `{{#locks}}`。
- `video_veo.tmpl`：时间段前缀改为 `{{beat_lead}}`（首段写运镜和景别，其余段只写该段的运镜变化），避免每段重复 "wide shot:"。
- `nb3_layer_prop.tmpl`：删掉写死的 "(for example the edge of Ben's yellow wheel)"，尺寸锚整句只在提供 `scale_anchor_words` 时出现。
- `gptimage_keyframe.tmpl`：没有风格参考图时省略 "Match the drawing style of Image N"；单角色时省略 "Characters (exactly …)"。
- `nb3_keyframe.tmpl`：场景段改用 `show_geometry` / `background_sentence`。镜头写了 `background_elements` 时（如 s09 仰拍天空）不再贴整段场地几何，改写一句背景清单。
- `nb3_keyframe.tmpl`：总数句缩成 R4 §5 示例里的 `Exactly N characters: A and B.`。
- 分层素材的长度上限从 900–1200 提到 1400（gpt 1800）：模板固定文字约 500 字，加上 canonical 和风格句就超过原上限。1400 与关键帧用的是同一条实测依据，图层提示词本身仍未实测。
