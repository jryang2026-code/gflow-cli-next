# gflow-next 命名规范 v1

目标：看名字就知道“是谁、属于哪集哪镜、在哪个环节、第几版”；本地文件、卡片 id、Flow 侧实体三处一一对应；按名字排序即按制作顺序排序。

## 1. 层级编码

| 层级 | 格式 | 例 |
|---|---|---|
| 系列 series | 小写短码 | `ben` |
| 集 episode | `<series>-s<季2位>e<集2位>` | `ben-s01e03` |
| 镜头 shot | `sh<3位>`，步长 10，插镜用中间数 | `sh010`、`sh015`、`sh020` |
| 生成批次 take | `t<2位>`，只增不改 | `t01` |
| 资产修订 revision | `v<2位>`，只增不改 | `v02` |

旧集（`ben_birthday_ep01`、`s01`…）保留原名，作为 legacy 别名读取，不强制迁移。

## 2. 实体（卡片）id

`<kind>-<slug>`，slug 用小写英文 kebab-case；同一实体的不同视图用 `@view`。

| kind | 含义 | 例 |
|---|---|---|
| `chr` | 角色 | `chr-ben`、`chr-mice` |
| `loc` | 地点/布景 | `loc-birthday-yard` |
| `prp` | 道具 | `prp-red-pail` |
| `sty` | 风格圣经 | `sty-pencil-book` |

视图：`@34`（3/4 侧）、`@front`、`@side`、`@back`、`@sheet`（多视图设定图）、`@plate`（空景底板）、`@alpha`（透明层）。

## 3. 文件名

字段用 `_` 分隔，字段内用 `-`，不含空格和中文：

```
库资产：  <entity>_<view>_v<NN>.<ext>              chr-ben_34_v02.png
镜头产物：<episode>_<shot>_<stage>[_<entity>]_t<NN>.<ext>
          ben-s01e03_sh010_kf_t01.png
          ben-s01e03_sh010_ly_chr-ben_t01.png
          ben-s01e03_sh010_vd_t02.mp4
```

stage 代码：

| 代码 | 环节 |
|---|---|
| `kf` | 关键帧 |
| `bg` | 空景底板 |
| `ly` | 透明分层素材（后接实体 id） |
| `cmp` | 分层合成图 |
| `fix` | 局部修改后的关键帧（对象编辑/移除） |
| `ang` | 换机位（Shot Explorer）衍生图 |
| `ef` | 尾帧 |
| `vd` | 草稿视频（0 积分档） |
| `vf` | 正式视频 |
| `ext` | 延长片段 |
| `up` | 超分 |
| `qa` | 审片总览 |

每个产物旁放 `<文件名>.meta.json`：sha256、job_id、prompt digest、模型、Flow media id、积分、来源 take。**哪一版被批准记在 `approved.json`，不靠改文件名。**

## 4. 目录

```
paoma-dub/
  library/<series>/                     # 系列级，跨集复用
    sty/sty-<slug>/card.json + refs/
    chr/chr-<slug>/card.json + refs/chr-<slug>_<view>_v<NN>.png
    loc/loc-<slug>/...
    prp/prp-<slug>/...
  episodes/<episode>/                   # 例 ben-s01e03
    production.json                     # episode_id、shot id 按本规范
    takes/<shot>/<episode>_<shot>_<stage>..._t<NN>.<ext>
    approved.json
    renders/<episode>_<aspect>_<res>.mp4
```

## 5. Flow 侧命名

| Flow 对象 | 名称 | 说明 |
|---|---|---|
| 项目 | `Ben S01` | 每季一个，跨集复用 |
| 角色 | `本 Ben` | @提及用短名；性格说明末行写 `id: chr-ben v02` |
| 集合 | `ben · 角色`、`ben · 地点`、`ben · 道具`、`ben-s01e03 · 关键帧` | 系列级在前，集级在后 |
| 记忆卡 | `sty-pencil-book v02` | 默认停用，跑本系列时启用 |
| 上传媒体 | 本地文件名原样 | 名字里带 id 与版本，Flow 内可搜索 |

本地与 Flow 的对应关系以卡片里的 `flow_binding`（project_id、entity_id、entity_kind、synced_at、revision）为准，名字只用于人读和搜索。
