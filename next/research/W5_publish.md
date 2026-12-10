# W5 · 包装与小红书发布

## 已核对

- V2 交付为 1920×1080、240–360 秒。本次指定的旧规格 `ben-s01e03` 实测 70.833 秒，`production.json` 目标为 60 秒，将为此集的占位草稿保留单独时长校验。
- `approved.json` 内 `sh020` 的 `kf` 是本的单角色中近景。将校验原图 SHA-256 后使用。
- 默认封面经 `gflow-next x ego nb3 --root /Volumes/1TB/个人项目/paoma-dub`，联调改用 `codex_gptimage`，本轮避开 Flow。
- ego-browser 任务空间 16 已进入创作服务平台，账号显示「泡妈车车双语动画」，草稿箱显示已有 2 篇。
- 旧 CLI 与构建配置已备份至 `paoma-dub/tmp/backup_w5/`。

## 界面核对

- 笔记管理地址为 `https://creator.xiaohongshu.com/new/note-manager?source=official`，提供「定时发布」筛选。视频草稿由创建页的「草稿箱 → 视频笔记」管理。页面明确说明网页草稿存储在当前浏览器，清除浏览器数据会删除。
- 已在发布表单核对「笔记含AI合成内容」和合集「🚗车迷宝宝：工程车与交通工具」。草稿联调用 `[占位]小挖掘机本去找风`。
- 归档目录包含宣传素材和文案，没有找到带互动计数的历史笔记导出，简报提供标题写法，保留对 JSON/CSV 互动量导出的读取和排序。
- gpt-image 已生成首张竖图。首次叠字在 macOS 缺少 DejaVu 字体时失败，已改用系统 Arial Bold，复用原图并继续生成横版。封面默认本地叠字保证中英文清晰。

## 交付与运行

```bash
uv run paoma package cover ben-s01e03
uv run paoma package cover ben-s01e03 --provider gpt-image
uv run paoma package copy-brief ben-s01e03
uv run paoma package validate ben-s01e03
uv run paoma publish xhs ben-s01e03 --mode draft
uv run paoma publish xhs <episode> --mode schedule --at "2026-12-12 20:30"
```

- 3:4 封面为 1080×1440，16:9 为 1920×1080，两版都来自已批准的 sh020。已目视核对本的大特写、纯蓝背景和中英文标题。网页发布表单只提供一个自定义封面位，上传 3:4，横版作为交付一并保存。默认 NB3 命令已校验参数和共享 FlowLane 路径，对本轮唯一在用的 Flow 页面未执行浏览器操作。
- 定时使用北京时间，命令在提交前询问确认，也支持 `--confirm-schedule`。本轮只实测草稿路径。待成片公开后，`copy.json` 里的置顶评论可在笔记下发布和置顶，草稿/定时表单没有置顶评论入口。
- 回执从浏览器载入后用允许字段列表输出。`--verify-only` 可以对提交结果不确定的任务只回读，避免重复上传。遇到登录、扫码或验证码时浏览器交还控制权，回执状态 `needs_user`，可用 `--space-id` 续接。
- 正常发布校验 1920×1080、4–6 分钟、两版 PNG 和 copy.json。70.833 秒的 ben-s01e03 仅凭 `[占位]` 草稿享有该旧片时长例外。

## 在线草稿结果

- 账号「泡妈车车双语动画」→ 发布笔记 → 草稿箱 → 视频笔记 → `[占位]小挖掘机本去找风`。列表回读保存时间为北京时间 2026-12-10 12:38:41，显示时长 1:10。发布模式仅存草稿。
- 保存前界面已核对 3:4 自定义封面、双语正文和标签、AI 声明及「🚗车迷宝宝：工程车与交通工具」合集。读回草稿列表截图后已关闭任务空间。
- 第一次提交已成功，Ego Browser 将脚本结果写到 stderr，解析器初版误报未验证。修正后用 `--verify-only` 确认同一条草稿，重复运行返回已核验回执。查看旧草稿编辑器以核对表单控件时，页面自动刷新了那条旧草稿的保存时间；界面操作只用于查看字段。
- [草稿箱截图](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/package/xhs_draft_verification.png)
- [草稿回执 JSON](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/package/xhs_draft_receipt.json)
- [竖版封面](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/package/cover_3x4.png) · [横版封面](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/package/cover_16x9.png) · [文案简报](/Volumes/1TB/个人项目/paoma-dub/episodes/ben-s01e03/package/copy-brief.md)

## 离线测试

- `uv run pytest -q tests/test_package_publish.py`，7 项通过。
- 全套复跑只有并行装配改动的字幕样式断言未通过，`tests/test_story_assemble.py::test_ass_uses_absolute_timeline_and_bottom_alignment` 仍期望旧的 `,2,86,86,59,1`。该文件由装配阶段负责。
