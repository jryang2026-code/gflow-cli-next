# gflow-next

用系列卡片制作绘本动画镜头。关键帧和预演用 Flow 零积分档，正式视频按实时报价扣费。成品素材可直接交给 `paoma story assemble`。

## 五分钟上手

在本目录运行 `uv sync` 并用 `source .venv/bin/activate` 激活环境，然后切到 paoma-dub 工作目录。也可以在本目录使用 `uv run gflow-next`，并按命令用 `--episode` 指定集目录。

```bash
gflow-next init episodes/ben-s01e03
gflow-next lint
gflow-next draft --dry-run
gflow-next final --dry-run
```

上面四步只读本地输入，`init` 会保存当前选择。在 paoma-dub 根目录或 `library/ben/` 添加 `gflow-next.toml`，填入本季的 Flow 项目 UUID 后可以同步和生成。

```toml
project = "00000000-0000-0000-0000-000000000000"
interval = 45
```

```bash
gflow-next sync
gflow-next draft --shots sh020-sh040
gflow-next review
gflow-next review approve sh020 --take t02
gflow-next review fix sh030 --remove "second red pail"
gflow-next review fix sh030 --recolor "red pail" "#C93232"
gflow-next review approve sh030  # 选择最新修图，也可按完整文件名选
gflow-next review approve sh040
gflow-next draft --shots sh020-sh040 --count 3
gflow-next review contact-sheet --stage vd
gflow-next review approve sh020 --stage vd --take t02
gflow-next final --shots sh020-sh040 --max-credits 120
gflow-next status
gflow-next export
```

- `draft` 用 NB3 生成两张 2K、高思考、16:9 关键帧，已同步的角色以 @ 挂载，地点和道具用参考图。单次至多 14 项引用。复用底板和需要合成的镜头遵循剧本。
- 批准关键帧后再次运行 `draft`。Veo Lite LP 帧模式使用批准的首帧与指定的尾帧，素材模式固定 8 秒。预演每镜可选 2–4 条。可用 `review reject <shot> --take t02` 驳回任选一版，或用完整文件名消除不同阶段的重号。
- `final` 只提交有有效关键帧审批的镜头。Omni 1.2 Flash 720p 先经 Ego 报价，再用上游 gflow 以该报价作为本次 `--max-credits`。每镜一条，完成后登记为正式批准版。正式额度是整次运行的累计上限。
- `export` 把批准图复制到 `work/keyframes/<shot>.png|jpg`，把匹配同一关键帧的批准视频复制到 `work/clips/<shot>.mp4`，优先选正式版。

## 目录与配置

- 工作区从当前目录或显式集路径向上找 `gflow-next.toml`，否则找包含 `episodes/` 的目录。 `GFLOW_NEXT_ROOT` 可指定工作区。
- 集按 `--episode` → `GFLOW_NEXT_EPISODE` → 当前所在集 → `init` 最近一次选择解析。卡片优先用根配置的 `[series.<id>].library`，其次是根配置的 `library` 父目录下的系列目录。没有显式配置时可用剧本的 `library_dir`，或默认 `library/<series>/`。旧卡片布局与旧镜头 ID 仍可读取。
- 项目和间隔按根配置 → 根配置 `[series.<id>]` → 系列库内配置覆盖。项目也可用 `GFLOW_NEXT_PROJECT` 作为缺省值。运行状态默认写在工作区 `.gflow-next/runs/<episode>-<tier>/`。
- 实际产物存入 `episodes/<episode>/takes/<shot>/`，每个 take 有 `.meta.json` 侧车，审批写 `approved.json`。见[命名规范](docs/NAMING.md)。

## 模块图

```text
production.json + library → assets / prompts → routing → scheduler
                                                          ├─ adapters/ego（NB3、修图、Veo、Omni 报价）
                                                          ├─ adapters/upstream（正式提交与关键帧回退）
                                                          └─ takes / approved.json → export → paoma
```

调度器按顺序跑镜头，每个 run 有互斥锁。Flow 写入走同一通道并处理异常活动退避。预算在提交前预留，结果未知时保留额度，需经证据对账。跨工作区共用账号时可配置 `GFLOW_NEXT_LANE_FILE`。

恢复入口为 `gflow-next x resume <run>` 和 `gflow-next x reconcile <run> <shot> <step>`。卡片、提示词、合成和高级 Ego 能力见 `gflow-next x --help`。Image Extract、Shot Explorer 和 Sticker Maker 只提供 `gflow-next x ego tool-quote`。离线检查用 `uv run pytest` 和 `uvx ruff check src tests`。
