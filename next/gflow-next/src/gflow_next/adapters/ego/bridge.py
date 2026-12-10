"""Process isolation and persistent TaskSpace identity for Ego Lite."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Any

from ...jsonio import atomic_write_json, read_json

OPERATIONS = frozenset({
    "page_state", "project_snapshot", "ensure_media", "character_upsert",
    "collection_upsert", "style_memory_upsert", "nb3_generate", "nb3_edit",
    "video_generate", "video_transform", "upscale", "tool_quote", "finish",
})


@contextmanager
def local_lock(path: Path) -> Iterator[None]:
    """Serialize access to a local browser lane or synchronization journal."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def default_state_dir() -> Path:
    if value := os.getenv("GFLOW_NEXT_EGO_STATE"):
        return Path(value).expanduser().resolve()
    return Path.home() / ".cache" / "gflow-next" / "ego"


#: Flow's risk-control notice, in either UI language.
ABNORMAL_ACTIVITY = re.compile(r"异常活动|unusual activity", re.IGNORECASE)


def failure(code: str, message: str) -> dict[str, Any]:
    return {"status": "error", "code": code, "message": message, "timings_s": {}}


def flag_activity(receipt: dict[str, Any], *texts: str | None) -> dict[str, Any]:
    """Mark a receipt whose process output or fields mention Flow's unusual-activity notice."""
    fields = [receipt.get(key) for key in ("code", "message", "detail")]
    if receipt.get("code") == "unusual_activity" or any(
        isinstance(text, str) and ABNORMAL_ACTIVITY.search(text) for text in (*texts, *fields)
    ):
        receipt["abnormal_activity"] = True
    return receipt


class SdkBridge:
    """Run fixed SDK code. Only the disposable JSON file's path enters the launcher."""

    def __init__(self, state_dir: Path | None = None, executable: str = "ego-browser") -> None:
        self.state_dir = (state_dir or default_state_dir()).resolve()
        self.executable = executable

    def run(self, script: str, params: Mapping[str, Any], *, timeout_s: float) -> dict[str, Any]:
        if script not in OPERATIONS:
            raise ValueError(f"unknown Ego operation: {script}")
        scripts = resources.files(__package__).joinpath("scripts")
        common = scripts.joinpath("common.js").read_text(encoding="utf-8")
        if script in {"nb3_generate", "nb3_edit", "video_generate", "video_transform", "upscale", "tool_quote"}:
            common += "\n" + scripts.joinpath("composer.js").read_text(encoding="utf-8")
        operation = scripts.joinpath(f"{script}.js").read_text(encoding="utf-8")
        session_path = self.state_dir / "space.json"
        with local_lock(self.state_dir / "bridge.lock"):
            session = read_json(session_path) if session_path.exists() else {}
            with tempfile.TemporaryDirectory(prefix="gflow-next-ego-") as tmp:
                params_path = Path(tmp) / "input.json"
                atomic_write_json(params_path, {
                    "params": dict(params), "session": session,
                    "session_path": str(session_path),
                })
                source = (
                    f"const inputFile = {json.dumps(str(params_path))};\n"
                    f"{common}\n{operation}\nawait main(operation);\n"
                )
                receipt = self._invoke(source, timeout_s)
            if script == "finish" and receipt.get("status") == "ok":
                session_path.unlink(missing_ok=True)
            return receipt

    def _invoke(self, source: str, timeout_s: float) -> dict[str, Any]:
        try:
            result = subprocess.run(
                [self.executable, "nodejs"], input=source, capture_output=True,
                text=True, encoding="utf-8", timeout=timeout_s, check=False,
            )
        except FileNotFoundError:
            return failure("ego_missing", "Install Ego Lite and make ego-browser available on PATH.")
        except subprocess.TimeoutExpired as exc:
            return flag_activity(failure("ego_timeout", "The Ego SDK round timed out."),
                                 _text(exc.stdout), _text(exc.stderr))
        texts = (result.stdout, result.stderr)
        if result.returncode:
            return flag_activity(failure("ego_process", f"The Ego SDK process exited with code {result.returncode}."),
                                 *texts)
        try:
            # Ego 2.2.1 on macOS forwards embedded Node stdout to the
            # launcher stderr when nodejs reads a piped script.
            output = json.loads(result.stdout or result.stderr)
        except ValueError:
            return flag_activity(failure("ego_protocol", "The Ego SDK did not emit one JSON receipt."), *texts)
        if not isinstance(output, dict) or output.get("status") not in {"ok", "error", "needs_user"}:
            return flag_activity(failure("ego_protocol", "The Ego SDK emitted an invalid receipt."), *texts)
        return flag_activity(output, *texts)

    def page_state(self, space_id: str, page_label: str) -> dict[str, Any]:
        return self.run("page_state", {"space_id": space_id, "page_label": page_label}, timeout_s=20)


def _text(value: str | bytes | None) -> str | None:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value
