# R5 · Codex 图像引擎评估

核查日期 2026-12-10。本机用 ChatGPT Plus 套餐完成四次图像生成或编辑，保留四张模型原图，另做了 1080p 背景转换和一次本地 alpha 合成。OpenAI Images API 费用为零。未打开 Google Flow、未运行 gflow 命令、未修改 gflow 源码。

## 结论

**先用 Codex 补透明道具和单角色素材，保留 NB3 作为连续关键帧主力。** 红桶一次生成就做出了敞口、提手和绿色蝴蝶结，适合直接做透明道具。角色素材能做预演和低动作构图，正式关键帧需核对轮组、挖臂、机位和接地阴影。空景可补位，尤其是已有同机位参考、允许本地做画幅归一时。纠错编辑能去掉指定物体，但本次有明显的框外像素变化，关键帧要用原图加局部补丁保护连续性。文字没有实测，可试独立标题或道具字样，批量字幕、准确字形与固定排版建议走本地排版。

**本机的 Codex CLI 确实能出图。** 一次完整退出并写到指定路径，另三次已生成原图，但后续 WebSocket 重连超时。生产接入时应从当前线程的图像目录恢复原文件，再独立检验 CLI 状态、图像格式、尺寸和透明度。

## 1. 能力、模型与额度

| 项目 | 本机 Codex 会员路径 | OpenAI Images API 备选 |
| --- | --- | --- |
| 工具及模型 | 当前 T3 会话未开放独立 `image_gen`。本机 Codex CLI 0.175.0 的 `image_generation` 为启用，实测可用。工具在技能中称 `image_gen`，客户端登记的调用是 `image_gen.imagegen`。0.175.0 源码发送的图像模型 ID 固定为 `gpt-image-2`，成功事件和 PNG 未提供服务器实际模型快照，无法确认会员端是否映射到 2.6。CLI 的 `-m` 选的是主代理模型。 | 可显式指定 `gpt-image-2.6-sunburst`（详细编辑）或 `gpt-image-2.6-flare`（快速迭代）。公开模型目录的旧 `gpt-image-2` 标记为 deprecated。 |
| 图像输入 | `codex exec -i` 附图；本机用两张参考图完成一次角色生成。源码限制为每次最多 5 张，可用 `referenced_image_paths` 或 `num_last_images_to_include`，两者择一。 | 有参考图时用 `/v1/images/edits`，每次最多 16 张。文本生成用 `/v1/images/generations`。 |
| 编辑和局部重绘 | 支持以参考图和文字指令编辑，实测删除红桶成功。原生工具没有逐像素蒙版参数。 | `mask` 引导重绘首张输入。2.6 也可用 `markup` 指定圈选、草图或标注，和蒙版择一。保区像素必须精确相同时，可把修好的局部合成回原图。 |
| 透明素材 | `transparent_background=true`，两次生成均得到真实透明 RGBA PNG。 | 2.6 官方指南支持 `background="transparent"` 搭配 `output_format="png"` 或 `"webp"`。本次未调用。 |
| 分辨率和画幅 | 工具固定 `size=auto`、`quality=auto`，可在提示中指定画幅与期望像素。实测空景 1672×941，纵向总计裁约 0.5 行即可对齐 16:9，本地转成精确的 1920×1080。原生精确 1080p 和 4K 无法作为这条路径的保证。 | 2.6 支持自定义尺寸，边长均为 16 的倍数、长短边比 ≤3、单边 ≤3840、总像素 655,360–8,294,400。原生 1920×1080 不符合步长。可生成 2048×1152、2560×1440 或 3840×2160，再按需缩到 1080p。 |
| 单次数量 | 一次工具调用取一张原图，代码未向服务请求自定义 `n`。 | 常规栅格图 `n=1–10`，默认 1，按模型和请求校验。 |
| 额度、计费 | `codex login status` 确认 ChatGPT 登录，`account/read` 显示 Plus。预检时 Codex 五小时窗口已用 29%、七天窗口已用 57%，可正常使用，付费积分余额为零。官方口径是共享 Codex 通用额度，平均消耗速度约为类似纯文字 turn 的 3–5 倍。额度耗尽后，有余额时会用积分。 | 独立 OpenAI 项目和 API key，按 API 账单付费。2.6 两型号标准费率相同，非缓存文本输入 $5、图像输入 $8、图像输出 $30，单位均为每百万 tokens。每张费用取决于尺寸、质量、输入图和模型 token 用量。 |
| 速率 | 没有查到单独公示的会员图片/分钟或固定张数。客户端会识别 `image_gen` 和 `imagegen_premium` 限流事件，接入时保留服务端的重置时间。四张原文件从启动到写盘约 74–101 秒，首张 CLI 完整退出约 126 秒。另三张同批执行并在 340 秒超时后恢复，日志出现 TLS EOF 和 WebSocket 断开，原因尚未定位。先按串行接入，记录原文件产生和完整退出两类耗时。 | 官方指南说明复杂请求可能到约两分钟。RPM、TPM、IPM 取决于账户和使用层级，2.6 模型页引导查看组织额度，未公布统一数值。可记录响应限流头、请求 ID 和 429。 |

[Codex 0.175.0 图像工具源码](https://github.com/openai/codex/blob/rust-v0.175.0/codex-rs/ext/image-generation/src/tool.rs#L70) · [透明参数变更](https://github.com/openai/codex/pull/47484) · [Codex 用量说明](https://developers.openai.com/codex/pricing#image-generation-usage-limits) · [GPT-Image-2.6 Sunburst](https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst) · [GPT-Image-2.6 Flare](https://developers.openai.com/api/docs/models/gpt-image-2.6-flare) · [旧 GPT-Image-2](https://developers.openai.com/api/docs/models/gpt-image-2) · [图像生成指南](https://developers.openai.com/api/docs/guides/image-generation) · [API 限流](https://developers.openai.com/api/docs/guides/rate-limits)

## 2. 非交互接入

### Codex 套餐路径

`codex exec` 复用已有登录。非交互模式读取 stdin，`--json` 将事件流写到 stdout，诊断在 stderr，`--output-schema` 和 `-o` 可产生最终 JSON。CLI 工具自身没有用于指定输出文件的参数。原图保存在 `${CODEX_HOME:-~/.codex}/generated_images/<thread_id>/`，由代理复制或由调用者在校验后发布。首张完整执行证实了两种文件之间字节相同；后续三张证实原图写盘可以早于最终消息和 CLI 成功退出。此版本的实测 stdout 有 `thread.started`、`turn.started` 和代理、命令事件，没收到独立的图像完成事件，故不要用 `item.completed` 或代理自述代替文件验证。图像扩展源码与 app-server 也有更细的图像事件，升级后可另做协议测试。 [非交互模式](https://developers.openai.com/codex/noninteractive) · [认证](https://developers.openai.com/codex/auth) · [App Server 协议](https://developers.openai.com/codex/app-server)

生产侧启动前运行 `codex login status`，或通过 app-server 的 `account/read` 和 `account/rateLimits/read` 核对 ChatGPT 登录、使用窗口和是否有积分。只允许套餐内用量时，需要确认自动购买关闭并避免启用付费积分支出。Codex CLI 无公开的逐次调用参数可强制“套餐内禁止积分”。无可用套餐额度、权限不明或账号有可能自动续用付费积分时，路由返回额度错误。API 仅在用户授权后启用。

以下模板使用 Python 3 和 Pillow，基于上述实测参数。Mac 本机找不到 PATH 中的 `codex` 时，可传入 T3 安装的 `~/.t3/tools/codex/0.175.0/bin/codex` 的展开路径。一个任务只生成一张，目标目录需可写，调用前须完成上述会员额度检查。它会把超时后的可用图片标为 `recovered`，并保留 CLI 日志供定位。模板的正常结束与超时恢复分支均已用本地模拟子进程验证。

```python
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile

from PIL import Image

FINAL_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "tool_unavailable", "failed"]},
        "detail": {"type": "string"},
    },
    "required": ["status", "detail"],
    "additionalProperties": False,
}
THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

def codex_image(codex, brief, references, output, *, transparent=False,
                timeout_s=340):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if len(references) > 5:
        raise ValueError("Codex supports at most five image references")

    job = Path(tempfile.mkdtemp(prefix=".codex-image-", dir=output.parent))
    schema, final = job / "schema.json", job / "final.json"
    stdout, stderr = job / "events.jsonl", job / "stderr.log"
    schema.write_text(json.dumps(FINAL_SCHEMA), encoding="utf-8")
    env = os.environ.copy()
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL",
                "CODEX_BASE_URL", "CODEX_THREAD_ID", "CODEX_SESSION_ID",
                "CODEX_TOOL_CALL_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE"):
        env.pop(key, None)

    stage = job / "generated.png"
    prompt = (
        "Use the built-in image_gen exactly once. Use the attached references "
        "in order. No script-generated art, additional tool calls to generate "
        "images, or external API. Preserve PNG bytes and alpha. "
        f"Set transparent_background={str(transparent).lower()}. "
        f"Copy the original tool output to {stage}, then return the final JSON. "
        "If generation fails or image_gen is unavailable, report the error.\n\n"
        + brief
    )
    cmd = [os.path.expanduser(str(codex)), "-a", "never", "exec",
           "--ignore-user-config", "--ephemeral", "--sandbox", "workspace-write",
           "--skip-git-repo-check", "--json", "--color", "never", "-C", str(job),
           "--output-schema", str(schema), "-o", str(final)]
    for path in references:
        cmd += ["-i", str(Path(path).resolve(strict=True))]
    cmd += ["--", "-"]

    timed_out = False
    with stdout.open("w") as events, stderr.open("w") as diagnostic:
        with subprocess.Popen(
            cmd, env=env, cwd=job, text=True, stdin=subprocess.PIPE,
            stdout=events, stderr=diagnostic, start_new_session=True,
        ) as run:
            try:
                run.communicate(prompt, timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                if run.poll() is None:
                    try:
                        os.killpg(run.pid, signal.SIGTERM)
                        run.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(run.pid, signal.SIGKILL)
                        run.wait()
                    except ProcessLookupError:
                        run.wait()
            exit_code = run.returncode

    def parse_object(text):
        try:
            value = json.loads(text)
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}

    with stdout.open() as stream:
        events = [parse_object(line) for line in stream]
    thread_ids = {e.get("thread_id") for e in events
                  if e.get("type") == "thread.started"}
    result = parse_object(final.read_text()) if final.exists() else {}
    thread_id = next(iter(thread_ids)) if len(thread_ids) == 1 else None
    if not isinstance(thread_id, str) or not THREAD_ID.fullmatch(thread_id):
        raise RuntimeError(f"No valid Codex thread ID. Diagnostics: {job}")
    codex_state = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    artifacts = sorted((codex_state / "generated_images" / thread_id).glob("*.png"))
    if len(artifacts) != 1:
        raise RuntimeError(
            f"Expected one image, found {len(artifacts)}; timeout={timed_out}; "
            f"CLI={exit_code}; final={result.get('status')}; diagnostics={job}"
        )

    original = artifacts[0]
    with Image.open(original) as image:
        if image.format != "PNG":
            raise ValueError(f"Invalid PNG: {original}")
        image.verify()
    with Image.open(original) as image:
        image.load()
        size = image.size
        alpha = image.convert("RGBA").getchannel("A")
        hist = alpha.histogram()
        has_cutout = hist[0] > 0 and sum(hist[250:]) > 0
    if transparent and not has_cutout:
        raise ValueError(f"Image has no usable transparent cutout: {original}")

    staged_publish = job / "verified.png"
    shutil.copyfile(original, staged_publish)
    os.link(staged_publish, output)  # 原子发布，同目录所在卷，无覆盖
    staged_publish.unlink()
    complete = exit_code == 0 and result.get("status") == "ok" and not timed_out
    return {"status": "ok" if complete else "recovered",
            "path": str(output), "size": size, "has_cutout": has_cutout,
            "thread_id": thread_id, "exit_code": exit_code,
            "timed_out": timed_out, "diagnostics": str(job)}
```

限制和处理建议如下。

- `--ephemeral` 在本机仍留下本次工具原文件。恢复时只读取从同一子进程 JSONL 得到的线程目录，禁止从全局按修改时间挑“最新图片”。若部署版本更改了原图落点，应改用其已验证的协议或落盘契约。
- 先验 PNG 格式、完整解码、尺寸和透明度，再发布。外层还要做画幅、素材和任务级验收。对支持硬链接的本地文件系统，模板以无覆盖硬链接原子发布。若目标卷不支持硬链接，使用该卷的无覆盖原子发布机制或由任务队列独占目标文件名。
- 超时、断线先恢复，避免重复扣套餐额度。只有确认本线程无可用输出、额度仍可用且错误可重试时，才在新任务目录限次重试。登录失效、无权限、参数错误和用量耗尽直接返回。对提供重置时间的 429，等待重置或由队列排程。
- 把传输超时和验收失败作为不同状态，诊断日志只在本机留存，不把参考图片路径、任务指令或完整事件流送到公共日志。本次实际测试用进程组 TERM，10 秒后再 KILL，防止子进程遗留。
- 本机的一次成功用了 126 秒，含真正生成、Agent 读取技能、复制文件与输出结构化消息。原图约 77 秒。三次超时任务的原图均在 102 秒内出现。实用优化是让调用端监看本线程的已完成图像或使用 App Server 的完成通知，主响应中断时仍能取回原文件。

### Images API 直连备选

`POST https://api.openai.com/v1/images/generations` 接受 JSON；`POST https://api.openai.com/v1/images/edits` 支持 multipart 文件及 JSON 的 `images` 数组。两者返回 `data[].b64_json`，可从 `usage` 收集 token，用响应头或 SDK 元数据记录请求 ID。开通项目、项目 key 和组织验证要求按账号配置执行。`mask` 用和首图同尺寸、带 alpha 的 PNG，透明区域是编辑区。若首图是 JPEG，先无损解码成 PNG 再与同尺寸 PNG 蒙版配对。对严格局部编辑，先确认前后图对齐，再用蒙版把补丁写回，框外沿用原始像素。 [生成 API](https://developers.openai.com/api/reference/resources/images/methods/generate) · [编辑 API](https://developers.openai.com/api/reference/resources/images/methods/edit) · [蒙版指南](https://developers.openai.com/api/docs/guides/image-generation#edit-an-image-using-a-mask)

下例只说明调用方式，本次没有运行。没有 mask 时仍可把多个参考图写进 `image=[...]` 给 edits；第一个输入用于编辑主体。各输入文件应在 `ExitStack` 中管理。生产调用的失败处理可区分 400/422 参数错误、401/403 密钥或权限、429 速率或额度、5xx/连接中断。对超时及 5xx 先查任务账本；由于可能已经出图并计费，避免不加约束地重发。只在明确接受重试成本时，按响应头或指数退避限次重试。

```python
import base64
from pathlib import Path
from openai import OpenAI

def paid_generate(prompt, output, *, allow_paid_api=False):
    if not allow_paid_api:
        raise PermissionError("Paid Images API requires explicit authorization")
    with OpenAI(timeout=180, max_retries=0) as client:  # OPENAI_API_KEY
        response = client.images.generate(
            model="gpt-image-2.6-flare", prompt=prompt, size="2048x1152",
            quality="medium", background="transparent", output_format="png", n=1,
        )
    payload = base64.b64decode(response.data[0].b64_json, validate=True)
    with Path(output).open("xb") as destination:
        destination.write(payload)
```

编辑时替换为 `client.images.edit(model="gpt-image-2.6-sunburst", image=[source, *refs], mask=mask, prompt=prompt, n=1, size="2048x1152", output_format="png")`，其中 `source`、`refs`、`mask` 为打开的二进制文件对象。应先用 Pillow 验证解码和业务要求，再原子发布。固定镜头优先在与首图等比例的尺寸生成，必要时对齐到首图像素网格。

## 3. 小规模实测

本集的 `production.json` 指定彩铅、水彩、暖秋色、奶油色纸纹和二维绘本风格，主版 16:9 1080p。此处以文件中的本集风格执行。空景对照 s01 的生日工地幼儿园，使用右上方晨光、左侧带蝴蝶结的红色道具、右侧木牌与黄色施工结构、秋树、彩旗和远方天际线。 [production.json](/Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/production.json)

| 测试 | 输入、约束和实测 |
| --- | --- |
| a · 本的透明全身 | 参考 `refs/char_ben_34.jpg` 与 `refs/sheet_ben.jpg`，要求 3/4 侧视、金黄车身和安全帽、挡风玻璃笑脸、四轮底盘、单挖臂、灰铲、右上光、无地面和无投影。PNG 1312×1199 RGBA。本的单挖臂、安全帽与笑脸特征保留，三只轮子可见，第四轮受视角遮挡。Pillow 统计完全透明 994,625 像素，占 63.23%；alpha ≥250 的主体像素占 34.85%。alpha ≥8 的有效边界为 `(225, 32, 1055, 1115)`，阈值 1 会纳入边缘散点。 [本的透明 PNG](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/01_ben_transparent.png) |
| b · 空场景背景 | 以 `refs/scene_11.jpg` 作机位、布景与画风参考，要求无角色、右上方晨光和宽银幕，提示请求 2048×1152。原图 1672×941 RGB，空地、树、彩旗、木牌、天际线均在，场内无可见角色和文字。左侧维持参考图的倒扣红色容器，弓结呈黄绿条纹。Pillow `ImageOps.fit` 轻微裁边、Lanczos 转成 1920×1080。 [原图](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/02_background_raw.png) · [1080p 背景](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/02_background_1080p.png) |
| c · 本地合成 | Pillow 用 alpha ≥8 的边界裁角色，再等比缩到 333×435，合成到 1080p 背景的 `(844, 510)`。本地没有重绘、补影或调色。机位与透视能支撑构图预演，暖色和高光方向大致协调。轮底缺接触阴影，角色有轻微悬浮感，轮胎纹理也比背景更硬。正式画面需把轮底接地，补短接触阴影并轻调反差。 [1080p 合成](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/03_ben_composite_1080p.png) |
| d · 透明红桶道具 | 文本要求单个红色敞口锥圆桶、椭圆桶沿、可见暗色内壁、半圆金属提手及系在提手正面的单个绿色蝴蝶结。输出 1278×1230 RGBA，四项外形约束均满足，桶内红色深色区保留。Pillow 统计完全透明 748,597 像素，占 47.62%，alpha ≥250 的像素占 50.74%。本样本可用于独立道具素材。 [透明红桶](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/04_bucket_transparent.png) |
| e · 局部去桶 | 选 `work/keyframes/s22.jpg`，删除队伍后面唯一需要去掉的红色大桶，保留围着蛋糕的车辆、田鼠、天际线、彩旗和构图。原图 1376×768，输出 1679×937 RGB。红桶去除成功，围圈叙事完整。将输出中心适配回原尺寸，在排除目标矩形 `(702, 100, 1046, 415)` 后，RGB 每通道平均绝对差为 10.72/255，52.60% 的保区像素至少一个通道相差 >10。该统计包含重采样与小幅构图漂移；目视可见围栏、背景和彩旗重画。适合出补丁或插图备选，原帧直接替换会有连续性风险。 [编辑输入](/Volumes/1TB/个人项目/paoma-dub/episodes/ben_birthday_ep01/work/keyframes/s22.jpg) · [编辑输出](/Volumes/1TB/个人项目/gflow-cli-next/next/research/R5_gptimage/05_keyframe_edit.png) |

逐项从启动到原 PNG 写盘的近似耗时为 a 77 秒、b 74 秒、d 101 秒、e 94 秒。计时以每次输入文件写入、原图文件修改时间为近似，不等同于服务端纯推理时长。Pillow 使用 13.0.0。所有原图保留生成字节。未采集模型服务端快照，也未做 NB3 同提示、同种子或等预算重跑。

## 4. 模型路由器草案

保持镜头现有 `backend=flow_nb3`；当产物需要真实 alpha、简单独立道具或可复用空景时，优先 `codex_membership`。纠错请求带指定编辑区和保区要求时，先走会员生成候选，再用原帧与补丁合成。文本或固定排版另设本地渲染阶段。只有明确授权且会员路径的能力或额度无法完成本次请求时才允许 `openai_images_api`。与 NB3 的比较依据为用户反馈的红桶误画、现有关键帧和上面四张结果。这个规模可以筛选补位任务，无法估计两者总体成功率。

```python
from pathlib import Path
from typing import Literal, TypedDict

class ImageInput(TypedDict):
    path: str
    role: Literal["style", "character", "layout", "edit_target"]

def generate_image(
    prompt: str,
    references: list[ImageInput],
    output: Path,
    *,
    operation: Literal["generate", "edit"] = "generate",
    backend: Literal["auto", "flow_nb3", "codex_membership", "openai_images_api"] = "auto",
    size: tuple[int, int] | None = None,
    transparent: bool = False,
    region_mask: Path | None = None,
    allow_paid_api: bool = False,
    timeout_s: int = 340,
) -> "ImageResult": ...
```

输入示例。目标路径可由项目工作根解析，输出目录由路由器检查可写。兼容入参 `size` 表示交付尺寸，同时在结果中保留原始尺寸与转换方式。

```json
{
  "job_id": "s01-birthday-yard-plate",
  "operation": "generate",
  "backend": "auto",
  "prompt": "参考原机位生成无角色的秋日生日工地幼儿园空景，右上晨光，二维彩铅水彩",
  "references": [{"path": "refs/scene_11.jpg", "role": "layout"}],
  "output": "work/keyframes/background.png",
  "size": [1920, 1080],
  "transparent": false,
  "region_mask": null,
  "allow_paid_api": false,
  "timeout_s": 340
}
```

参考结果。保留工具请求的模型 ID 和服务端快照两个字段。候选值 `ok`、`recovered`、`failed` 单独编码，失败时 `asset` 为 null，并使用 `error.code`、`error.retryable` 和可选 `error.retry_at`。建议的错误码为 `tool_unavailable`、`quota_exhausted`、`auth_required`、`timeout`、`ambiguous_artifacts`、`bad_image`、`quality_check_failed`。

```json
{
  "job_id": "s01-birthday-yard-plate",
  "status": "recovered",
  "backend": "codex_membership",
  "billing": "chatgpt_included",
  "requested_model": "gpt-image-2",
  "resolved_model": null,
  "asset": {
    "path": "work/keyframes/background.png",
    "original_size": [1672, 941],
    "size": [1920, 1080],
    "format": "png",
    "transparent_pixels": 0,
    "postprocess": "center_fit_lanczos"
  },
  "transport": {"timed_out": true, "artifact_write_s": 74.42},
  "error": null
}
```

路由器可用 `job_id` 和输入清单哈希避免重复出图，用输出原文件哈希追踪合成与缩放。将 `region_mask` 传给允许付费的 Images API，或用于本地补丁合成；单靠订阅工具的文字提示无法承诺锁定蒙版边缘。默认按单任务并发接入，验收可用后再评估并发、超时和额度消耗。
