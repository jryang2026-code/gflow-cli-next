"""Single-image providers with verified, no-overwrite PNG publication."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from ..contracts.prompt import CompiledPrompt
from ..jsonio import sha256_file

_THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
_MODEL = "openai_gpt_image_2_6_sunburst"
_FINAL_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["ok", "tool_unavailable", "failed"]}},
    "required": ["status"],
    "additionalProperties": False,
}
_IMAGE_INSTRUCTIONS = """Use the built-in image_gen tool exactly once to make one image. Use only this
tool for generation and use the attached references in order. Preserve the
original tool output under its generated_images thread directory as PNG.
If the tool fails or is unavailable, report that status without a second call.
Set transparent_background={transparent}.

"""


class ExternalImageError(RuntimeError):
    def __init__(self, code: str, message: str, *, retry_at: str | int | None = None):
        super().__init__(message)
        self.code = code
        self.retry_at = retry_at


@dataclass(frozen=True)
class ImageReceipt:
    provider: str
    path: Path
    size: tuple[int, int]
    has_cutout: bool
    sha256: str
    elapsed_s: float
    recovered: bool = False
    thread_id: str | None = None
    exit_code: int | None = None
    timed_out: bool = False


def _references(prompt: CompiledPrompt, limit: int) -> list[Path]:
    if len(prompt.refs) > limit:
        raise ValueError(f"provider accepts at most {limit} reference images")
    refs = []
    for n, ref in enumerate(prompt.refs, 1):
        if ref.n != n or not ref.path:
            raise ValueError(f"reference {n} is missing or out of order")
        path = Path(ref.path).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"reference is not a file: {path}")
        if ref.sha256 and sha256_file(path) != ref.sha256:
            raise ValueError(f"reference SHA-256 mismatch: {path}")
        refs.append(path)
    return refs


def _output(path: Path) -> Path:
    path = path.expanduser().absolute()
    if path.suffix.lower() != ".png":
        raise ValueError("external image output must have a .png extension")
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _validate_png(
    path: Path, *, transparent: bool, expected_size: tuple[int, int] | None
) -> tuple[tuple[int, int], bool]:
    try:
        with path.open("rb") as stream:
            stream.seek(-len(_PNG_END), os.SEEK_END)
            if stream.read() != _PNG_END:
                raise ValueError("missing complete PNG end chunk")
        with Image.open(path) as image:
            if image.format != "PNG" or getattr(image, "is_animated", False):
                raise ValueError("expected a single PNG image")
            width, height = image.size
            if max(image.size) > 8192 or width * height > 32_000_000:
                raise ValueError(f"unsupported image dimensions {image.size}")
            if expected_size and image.size != expected_size:
                raise ValueError(f"expected image size {expected_size}, received {image.size}")
            image.verify()
        with Image.open(path) as image:
            image.load()
            hist = image.convert("RGBA").getchannel("A").histogram()
        has_cutout = hist[0] > 0 and sum(hist[250:]) > 0
        if transparent and not has_cutout:
            raise ValueError("PNG does not have a usable alpha cutout")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ExternalImageError("bad_image", f"Invalid image: {exc}") from exc
    return (width, height), has_cutout


def _publish_png(
    temp: Path, output: Path, *, transparent: bool, expected_size: tuple[int, int] | None
) -> tuple[tuple[int, int], bool, str]:
    size, has_cutout = _validate_png(temp, transparent=transparent, expected_size=expected_size)
    sha256 = sha256_file(temp)
    with temp.open("rb") as stream:
        os.fsync(stream.fileno())
    os.link(temp, output)
    return size, has_cutout, sha256


def _json_object(value: str) -> dict:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _codex_error(events: list[dict], stderr: str, final: str | None, timed_out: bool) -> ExternalImageError:
    errors = [event for event in events if event.get("type") in {"error", "turn.failed"}]
    message = (json.dumps(errors) + stderr).lower()
    if re.search(r"rate[ _-]?limit|usage[ _-]?limit|quota[ _-]?exhausted|(?<!\d)429(?!\d)", message):
        reset = re.search(
            r'"(?:resetsAt|resets_at|retry_at)"\s*:\s*(?:"([^"]+)"|(\d+))', json.dumps(errors)
        )
        retry_at = (reset[1] or int(reset[2])) if reset else None
        return ExternalImageError("quota_exhausted", "Codex image generation is rate limited", retry_at=retry_at)
    if final == "tool_unavailable":
        return ExternalImageError("tool_unavailable", "Codex image generation tool is unavailable")
    if timed_out:
        return ExternalImageError("timeout", "Codex timed out without a recoverable image")
    if re.search(r"not logged in|auth(?:entication)? required|unauthorized|(?<!\d)401(?!\d)", message):
        return ExternalImageError("auth_required", "Codex requires ChatGPT authentication")
    return ExternalImageError("no_output", "Codex did not write a recoverable image")


def _stop_child(run: subprocess.Popen) -> None:
    try:
        os.killpg(run.pid, signal.SIGTERM)
        run.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(run.pid, signal.SIGKILL)
        run.wait()
    except ProcessLookupError:
        run.wait()


def _check_membership_login(codex: str, env: dict[str, str]) -> None:
    try:
        status = subprocess.run(
            [codex, "login", "status"], env=env, capture_output=True, text=True, timeout=12, check=False,
        )
    except FileNotFoundError as exc:
        raise ExternalImageError("tool_unavailable", "Codex executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExternalImageError("auth_required", "Could not verify the Codex login") from exc
    diagnostic = status.stdout + status.stderr
    if status.returncode != 0 or not re.search(r"\blogged in using ChatGPT\b", diagnostic, re.IGNORECASE):
        raise ExternalImageError("auth_required", "Codex image generation requires a ChatGPT login")


class CodexGptImageProvider:
    name = "codex_gptimage"
    model_id = _MODEL

    def __init__(self, *, codex: str | Path = "codex", timeout_s: float = 340):
        self.codex = str(Path(codex).expanduser().absolute()) if os.sep in str(codex) else str(codex)
        self.timeout_s = timeout_s

    def generate(
        self, prompt: CompiledPrompt, out_dir: Path, *, transparent: bool = False, max_usd_micros: int
    ) -> list[Path]:
        if max_usd_micros < 0:
            raise ValueError("max_usd_micros must be non-negative")
        return [self.generate_with_receipt(prompt, out_dir / "image.png", transparent=transparent).path]

    def generate_with_receipt(
        self,
        prompt: CompiledPrompt,
        output: Path,
        *,
        transparent: bool = False,
        expected_size: tuple[int, int] | None = None,
    ) -> ImageReceipt:
        refs = _references(prompt, 5)
        output = _output(output)
        env = os.environ.copy()
        for key in (
            "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_BASE_URL",
            "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
        ):
            env.pop(key, None)
        codex_home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
        env["CODEX_HOME"] = str(codex_home)
        brief = _IMAGE_INSTRUCTIONS.format(transparent=str(transparent).lower()) + prompt.text
        start = time.monotonic()
        _check_membership_login(self.codex, env)
        with tempfile.TemporaryDirectory(prefix=".codex-image-", dir=output.parent) as work:
            job = Path(work)
            schema, final = job / "schema.json", job / "final.json"
            schema.write_text(json.dumps(_FINAL_SCHEMA), encoding="utf-8")
            cmd = [
                self.codex, "-a", "never", "exec", "--ignore-user-config", "--ephemeral",
                "--sandbox", "workspace-write", "--skip-git-repo-check", "--json", "--color", "never",
                "-C", work, "--output-schema", str(schema), "-o", str(final),
            ]
            for ref in refs:
                cmd.extend(["-i", str(ref)])
            cmd.extend(["--", "-"])
            timed_out = False
            with (job / "events.jsonl").open("w+") as events, (job / "stderr.log").open("w+") as stderr:
                try:
                    with subprocess.Popen(
                        cmd, env=env, cwd=job, text=True, stdin=subprocess.PIPE,
                        stdout=events, stderr=stderr, start_new_session=True,
                    ) as run:
                        try:
                            run.communicate(brief, timeout=self.timeout_s)
                        except subprocess.TimeoutExpired:
                            timed_out = True
                            _stop_child(run)
                        except KeyboardInterrupt:
                            _stop_child(run)
                            raise
                        exit_code = run.returncode
                except FileNotFoundError as exc:
                    raise ExternalImageError("tool_unavailable", "Codex executable not found") from exc
                events.seek(0)
                items = [_json_object(line) for line in events]
                stderr.seek(0)
                diagnostic = stderr.read()
            status = _json_object(final.read_text(encoding="utf-8")).get("status") if final.exists() else None
            threads = {str(item.get("thread_id")) for item in items if item.get("type") == "thread.started"}
            if len(threads) > 1:
                raise ExternalImageError("ambiguous_artifacts", "Codex reported several threads for one image")
            thread_id = next(iter(threads), "")
            originals = []
            if _THREAD_ID.fullmatch(thread_id):
                image_root = codex_home / "generated_images"
                thread_dir = image_root / thread_id
                if thread_dir.resolve().parent == image_root.resolve() and not thread_dir.is_symlink():
                    originals = sorted(thread_dir.glob("*.png"))
            if not originals:
                raise _codex_error(items, diagnostic, status, timed_out)
            if len(originals) != 1 or originals[0].is_symlink():
                raise ExternalImageError("ambiguous_artifacts", "Expected one original PNG from the Codex thread")

            staged = job / "asset.png"
            with originals[0].open("rb") as original, staged.open("wb") as destination:
                # Copy the original bytes before validation so the validated file is the one published.
                while chunk := original.read(1 << 20):
                    destination.write(chunk)
            size, cutout, sha256 = _publish_png(
                staged, output, transparent=transparent, expected_size=expected_size
            )
            return ImageReceipt(
                self.name, output, size, cutout, sha256, time.monotonic() - start,
                recovered=timed_out or exit_code != 0 or status != "ok",
                thread_id=thread_id, exit_code=exit_code, timed_out=timed_out,
            )
