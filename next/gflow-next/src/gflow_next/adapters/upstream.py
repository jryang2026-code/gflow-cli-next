"""Upstream gflow adapter (P1): the `gflow` CLI in a subprocess, nothing imported.

Decision (P0): gflow-next does not import `gflow_cli`. This adapter calls the `gflow`
binary with `--json` and parses its envelope, so the package stays free of
playwright/mcp and of upstream internals.

Covered (gflow 0.116 flags, read from `--help`):
- image t2i / i2i: --model, --aspect, --ref (repeatable, order kept), -n, --thinking-level, --project
- video t2v / i2v / r2v: --model, --aspect, --duration, --resolution (Omni only), --count, --ref,
  --initial-frame/--end-frame, --max-credits, --project
- video upscale <media_id> --scale
- credits user (balance read)

The argv is always a list (never a shell string), options come first, then `--`, then
positionals, so a prompt starting with "-" cannot be parsed as an option.

Outcome mapping (gflow #1201 envelope: `charged` no|maybe|yes, `next_action`):
- `status: ok`                              -> accepted (artifact already downloaded; fetch() verifies)
- error with `charged: "no"`                -> not_sent (safe to reschedule)
- error with charged maybe/yes + media ids  -> accepted, next_action reconcile
- error with charged maybe/yes, no ids      -> unknown (reconcile before any retry)
- clip `succeeded: false` (Flow took it)    -> accepted, generation_failed, reconcile
- timeout / crash / unparsable output       -> unknown (charged maybe), except click usage errors (exit 2)
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..contracts.common import ErrorEnvelope
from ..contracts.jobs import RoutePlan
from ..contracts.lifecycle import SubmitPhase, check_transition
from ..contracts.receipts import SubmitReceipt
from ..jsonio import atomic_copy_file, atomic_write_json, digest, read_json
from ..observability import NullRecorder, TimingRecorder

GFLOW_BIN = "gflow"  # resolved on PATH; override with GFLOW_NEXT_GFLOW_BIN or UpstreamAdapter(gflow_bin=...)
GFLOW_BIN_ENV = "GFLOW_NEXT_GFLOW_BIN"
TESTED_GFLOW_VERSION = "0.116.0"

# Choice sets of gflow 0.116 (`gflow image t2i --help`, `gflow video i2v --help`).
IMAGE_MODELS = frozenset({"nano2", "nano21", "nano2.1", "nano-2.1", "nano-pro", "nano2-lite", "nano3", "nano-3",
                          "image4", "imagen4"})
IMAGE_ASPECTS = frozenset({"9:16", "16:9", "1:1", "4:3", "3:4"})
VIDEO_MODELS = frozenset({"omni-flash", "omni-1.2-flash", "omni-1.2", "veo-lite", "veo-fast", "veo-quality",
                          "veo-lite-lp"})
VIDEO_ASPECTS = frozenset({"9:16", "16:9"})
VIDEO_RESOLUTIONS = frozenset({"360p", "720p"})
UPSCALE_SCALES = frozenset({"4k", "1080p", "720p", "270p"})
THINKING_LEVELS = frozenset({"low", "medium", "high"})
R2V_CAP = {"omni-1.2-flash": 7, "omni-1.2": 7, "omni-flash": 7, "veo-lite": 3, "veo-lite-lp": 3, "veo-fast": 3}

DEFAULT_TIMEOUT_S = {"image": 900.0, "video": 1800.0, "upscale": 900.0, "credits": 120.0}
CLICK_USAGE_EXIT = 2
CREDIT_CAP_EXIT = 45

class UpstreamError(Exception):
    """Raised before anything is sent (prepare/validation); always phase not_sent."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def envelope(self) -> ErrorEnvelope:
        return ErrorEnvelope(code=self.code, message=self.message,
                             details={"phase": SubmitPhase.NOT_SENT.value, "charged": "no", **self.details})


# --------------------------------------------------------------------------- output parsing


def parse_json_output(stdout: str) -> dict[str, Any] | None:
    """The JSON object gflow printed (whole stdout, else the last line/block that parses)."""
    text = stdout.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    start = text.find("{")
    while start != -1:
        try:
            obj = json.loads(text[start:])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
    return None


def _error_code(err: Mapping[str, Any]) -> str:
    t = str(err.get("type") or "")
    if t.startswith("http") and "/" in t:
        return t.rstrip("/").rsplit("/", 1)[-1].replace("-", "_")
    cls = str(err.get("class") or err.get("title") or "upstream_error")
    cls = re.sub(r"Error$", "", cls)
    return re.sub(r"(?<!^)(?=[A-Z])", "_", cls).lower().replace(" ", "_") or "upstream_error"


def _ids_and_outputs(op: str, payload: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    if op == "image":
        imgs = payload.get("images") or []
        return ([str(i["media_name"]) for i in imgs if i.get("media_name")],
                [str(i["local_path"]) for i in imgs if i.get("local_path")])
    media = [str(payload["media_id"])] if payload.get("media_id") else []
    out = payload.get("local_path") or payload.get("path")
    return media, ([str(out)] if out else [])


def interpret(op: str, exit_code: int | None, stdout: str, *, timed_out: bool = False,
              expected_credits: int | None = None) -> dict[str, Any]:
    """Map one gflow run to receipt fields (phase, charged, next_action, error, ids, outputs, quote)."""
    payload = parse_json_output(stdout)
    res: dict[str, Any] = {"exit_code": exit_code, "raw": payload, "media_ids": [], "outputs": [],
                           "quoted_credits": None, "project_id": None, "error": None, "retryable": False}
    if timed_out:
        res.update(phase=SubmitPhase.UNKNOWN, charged="maybe", next_action="reconcile",
                   error=ErrorEnvelope(code="timeout", message="gflow did not finish before the timeout; the "
                                       "request may have been sent", details={"exit_code": exit_code}))
        return res
    if payload is None:
        if exit_code == CLICK_USAGE_EXIT:
            res.update(phase=SubmitPhase.NOT_SENT, charged="no", next_action="fix_input",
                       error=ErrorEnvelope(code="usage_error", message="gflow rejected the arguments",
                                           details={"exit_code": exit_code}))
        elif exit_code == CREDIT_CAP_EXIT:
            res.update(phase=SubmitPhase.NOT_SENT, charged="no", next_action="fix_input",
                       error=ErrorEnvelope(code="credit_cap_exceeded", message="quote above --max-credits",
                                           details={"exit_code": exit_code}))
        else:
            res.update(phase=SubmitPhase.UNKNOWN, charged="maybe", next_action="reconcile",
                       error=ErrorEnvelope(code="unparsed_output",
                                           message=f"gflow exited {exit_code} without a JSON envelope",
                                           details={"exit_code": exit_code}))
        return res

    res["project_id"] = payload.get("project_id")
    quoted = payload.get("quoted_credits")
    if payload.get("status") == "ok" and exit_code in (0, None):
        ids, outs = _ids_and_outputs(op, payload)
        cost = quoted if quoted is not None else expected_credits
        res.update(phase=SubmitPhase.ACCEPTED, media_ids=ids, outputs=outs, quoted_credits=quoted,
                   charged=payload.get("charged") or ("yes" if cost else "no"), next_action="none")
        return res

    err = payload.get("error")
    if isinstance(err, dict):
        charged = err.get("charged") if err.get("charged") in ("no", "maybe", "yes") else "maybe"
        # gflow (#1201): `completed_media_ids` is set only with evidence Flow accepted media, so it wins over
        # everything; `charged: "no"` means Flow neither billed nor created a generation (a refused submit,
        # e.g. an unusual-activity refusal with no generation record, is "no"; one that may have been
        # accepted is "maybe"); `operation_id` may be a local job id, so it proves nothing on its own.
        completed = [str(x) for x in (err.get("completed_media_ids") or [])]
        ids = completed or ([str(err["operation_id"])] if err.get("operation_id") and charged != "no" else [])
        if completed:
            phase = SubmitPhase.ACCEPTED
        elif charged == "no":
            phase = SubmitPhase.NOT_SENT
        elif ids:
            phase = SubmitPhase.ACCEPTED
        else:
            phase = SubmitPhase.UNKNOWN
        details = {k: err[k] for k in ("class", "exit_code", "title", "remediation_hint", "max_credits", "quoted",
                                       "retry_after", "operation_id", "docs") if err.get(k) is not None}
        res.update(phase=phase, charged=charged, media_ids=ids, quoted_credits=err.get("quoted"),
                   next_action=err.get("next_action") or ("none" if charged == "no" else "reconcile"),
                   retryable=bool(err.get("retryable", False)),
                   error=ErrorEnvelope(code=_error_code(err), message=str(err.get("detail") or err.get("title")
                                                                          or "gflow failed"), details=details))
        return res

    # A clip Flow accepted but did not finish (`succeeded: false`, #1201: maybe/reconcile).
    ids, outs = _ids_and_outputs(op, payload)
    res.update(phase=SubmitPhase.ACCEPTED if ids else SubmitPhase.UNKNOWN, media_ids=ids, outputs=outs,
               quoted_credits=quoted, charged=payload.get("charged") or "maybe",
               next_action=payload.get("next_action") or "reconcile",
               error=ErrorEnvelope(code="generation_failed",
                                   message=str(payload.get("error_message") or payload.get("generation_status")
                                               or f"gflow exited {exit_code}"),
                                   details={"failure_reasons": payload.get("failure_reasons") or [],
                                            "generation_status": payload.get("generation_status"),
                                            "exit_code": exit_code}))
    return res


# --------------------------------------------------------------------------- process runner


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGTERM the whole process group, SIGKILL it if it does not exit within 5 s."""
    for sig, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _run(argv: list[str], *, timeout: float, env: Mapping[str, str] | None = None,
         cwd: Path | None = None) -> dict[str, Any]:
    """Run argv; report exit code, output, time to first output byte, and whether it timed out."""
    t0 = time.perf_counter()
    first: list[float] = []
    chunks: dict[str, list[str]] = {"stdout": [], "stderr": []}
    # its own session/process group: a timeout must also stop gflow's Chrome/Playwright children
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            env=dict(env) if env is not None else None, cwd=cwd, text=True, encoding="utf-8",
                            errors="replace", start_new_session=True)

    def pump(stream: Any, key: str) -> None:
        for line in iter(stream.readline, ""):
            if not first:
                first.append(time.perf_counter() - t0)
            chunks[key].append(line)
        stream.close()

    threads = [threading.Thread(target=pump, args=(proc.stdout, "stdout"), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, "stderr"), daemon=True)]
    for th in threads:
        th.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc)
    for th in threads:
        th.join(timeout=5)
    return {"exit_code": proc.returncode, "stdout": "".join(chunks["stdout"]), "stderr": "".join(chunks["stderr"]),
            "timed_out": timed_out, "elapsed_s": time.perf_counter() - t0,
            "first_output_s": first[0] if first else None}


# --------------------------------------------------------------------------- adapter


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class UpstreamAdapter:
    """GenerationPort over the `gflow` CLI."""

    name = "upstream"

    def __init__(self, gflow_bin: str | os.PathLike[str] | None = None, *, profile: str | None = None,
                 registry: Any = None, recorder: TimingRecorder | NullRecorder | None = None,
                 env: Mapping[str, str] | None = None, timeouts: Mapping[str, float] | None = None,
                 extra_args: list[str] | None = None):
        self.gflow_bin = str(gflow_bin or os.environ.get(GFLOW_BIN_ENV) or GFLOW_BIN)
        self.profile = profile
        self._registry = registry
        self.recorder = recorder or NullRecorder()
        self.env = env
        self.timeouts = {**DEFAULT_TIMEOUT_S, **(timeouts or {})}
        self.extra_args = list(extra_args or [])  # e.g. ["--browser-visibility", "headed"]

    # ------------------------------------------------------------------ helpers

    @property
    def registry(self) -> Any:
        if self._registry is None:
            from ..routing import load_registry

            self._registry = load_registry()
        return self._registry

    def resolve_bin(self) -> str:
        path = shutil.which(self.gflow_bin)
        if path is None:
            raise UpstreamError("gflow_not_found", f"gflow executable {self.gflow_bin!r} not found",
                                {"hint": f"install gflow or set {GFLOW_BIN_ENV}"})
        return path

    def _env(self) -> dict[str, str] | None:
        if self.env is None:
            return None
        return {**os.environ, **self.env}

    def version(self) -> str | None:
        out = _run([self.resolve_bin(), "--version"], timeout=30, env=self._env())
        m = re.search(r"version\s+(\S+)", out["stdout"] + out["stderr"])
        return m.group(1) if m else None

    def credits(self, profile: str | None = None, *, job_id: str = "credits") -> dict[str, Any]:
        """Balance read (`gflow credits user --json`); spends nothing."""
        argv = [self.resolve_bin(), "credits", "user", "--json"]
        if profile or self.profile:
            argv += ["--profile", str(profile or self.profile)]
        with self.recorder.span(job_id, "read", "credits", backend="upstream", op="credits") as extra:
            out = _run(argv, timeout=self.timeouts["credits"], env=self._env())
            payload = parse_json_output(out["stdout"]) or {}
            extra["ok"] = out["exit_code"] == 0 and payload.get("credits") is not None
        if out["exit_code"] != 0 or payload.get("credits") is None:
            err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            raise UpstreamError(_error_code(err) if err else "credits_unavailable",
                                str(err.get("detail") or f"gflow credits exited {out['exit_code']}"),
                                {"exit_code": out["exit_code"]})
        return {"credits": int(payload["credits"]), "authenticated": payload.get("authenticated", True),
                "profile": payload.get("profile"), "raw": payload}

    # ------------------------------------------------------------------ GenerationPort

    def prepare(self, plan: RoutePlan, inputs: Mapping[str, Any]) -> dict[str, Any]:
        """Validate the shape against gflow 0.116 and build argv. Raises UpstreamError (not_sent)."""
        reg = self.registry
        st = plan.settings
        warnings: list[str] = []
        if st.mode == "upscale":
            return self._prepare_upscale(plan, inputs, reg)
        mid = plan.model_id
        model = reg.models.get(mid or "")
        if not model:
            raise UpstreamError("unknown_model", f"model {mid!r} is not in the registry")
        if not reg.selectable(mid):
            raise UpstreamError("model_not_selectable",
                                f"{mid} is {model.get('status')} (replaced by {model.get('replaced_by')})")
        if model.get("surface") != "flow":
            raise UpstreamError("unsupported_by_upstream", f"{mid} is not a Flow model ({model.get('surface')})")
        alias = reg.gflow_alias(mid)
        kind = model.get("kind")
        prompt = inputs.get("prompt")
        if not prompt:
            raise UpstreamError("bad_input", "a prompt is required")
        count = int(inputs.get("count") or st.count or 1)
        if not 1 <= count <= 4:
            raise UpstreamError("bad_input", f"count {count} outside 1-4")
        opts: list[str] = []
        positionals: list[str]
        if kind == "image":
            if alias not in IMAGE_MODELS:
                raise UpstreamError("unsupported_by_upstream", f"gflow has no image model alias for {mid}")
            aspect = st.aspect or "16:9"
            if aspect not in IMAGE_ASPECTS:
                raise UpstreamError("unsupported_by_upstream",
                                    f"gflow 0.116 image aspects are {sorted(IMAGE_ASPECTS)}; {aspect} needs the UI",
                                    {"aspect": aspect})
            refs = [str(r) for r in inputs.get("refs") or []]
            cap = (model.get("max_refs") or {}).get("total") or (model.get("max_refs") or {}).get("total_gflow")
            if cap is not None and len(refs) > cap:
                raise UpstreamError("bad_input", f"{len(refs)} refs > {mid} cap {cap}")
            sub = ["image", "i2i" if refs else "t2i"]
            opts += ["--model", alias, "--aspect", aspect, "--count", str(count)]
            for r in refs:
                opts += ["--ref", r]
            if inputs.get("thinking_level"):
                level = str(inputs["thinking_level"])
                if level not in THINKING_LEVELS:
                    raise UpstreamError("bad_input", f"thinking level {level!r} not in {sorted(THINKING_LEVELS)}")
                opts += ["--thinking-level", level]
            if st.resolution:
                warnings.append(f"gflow 0.116 has no image resolution flag; {st.resolution} requested, Flow's "
                                "default is used (NB3: 2K, 2720x1530 at 16:9)")
            if inputs.get("transparent"):
                warnings.append("gflow has no transparency flag: alpha comes from the prompt only "
                                "(R2 measured it in the Flow editor; via gflow untested) — verify the PNG has alpha")
            if inputs.get("out_dir"):
                opts += ["--out", str(inputs["out_dir"])]
            op = "image"
            positionals = [str(prompt)]
        elif kind == "video":
            if alias not in VIDEO_MODELS:
                raise UpstreamError("unsupported_by_upstream", f"gflow has no video model alias for {mid}")
            aspect = st.aspect or "16:9"
            if aspect not in VIDEO_ASPECTS:
                raise UpstreamError("unsupported_by_upstream", f"video aspect {aspect} not in {sorted(VIDEO_ASPECTS)}")
            mode = st.mode or ("i2v" if inputs.get("initial_frame") else "r2v" if inputs.get("refs") else "t2v")
            end = inputs.get("end_frame")
            if mode == "frames":
                mode = "i2v"
                if not end:
                    raise UpstreamError("bad_input", "frames mode needs end_frame")
            if mode not in ("t2v", "i2v", "r2v"):
                raise UpstreamError("unsupported_by_upstream", f"video mode {mode!r}")
            duration = int(inputs.get("duration") or st.duration_s or 0) or None
            durations = model.get("durations_sec") or []
            if duration is not None and duration not in durations:
                raise UpstreamError("bad_input", f"{duration}s not in {mid} durations {durations}")
            fl_max = (model.get("duration_constraints") or {}).get("first_last_max_sec")
            if end and duration and fl_max and duration > fl_max:
                raise UpstreamError("bad_input", f"first/last frame max {fl_max}s for {mid}")
            resolution = st.resolution
            native = (model.get("resolutions") or {}).get("native") or []
            send_resolution = None
            if resolution:
                if resolution not in native:
                    raise UpstreamError("bad_input", f"{resolution} is not native for {mid} ({native})")
                # gflow stops before submit (exit 11) when --resolution is given to a model without the row.
                if len(native) > 1 and resolution in VIDEO_RESOLUTIONS:
                    send_resolution = resolution
            sub = ["video", mode]
            opts += ["--model", alias, "--aspect", aspect, "--count", str(count)]
            if duration:
                opts += ["--duration", str(duration)]
            if send_resolution:
                opts += ["--resolution", send_resolution]
            positionals = [str(prompt)]
            if mode == "i2v":
                frame = inputs.get("initial_frame")
                if not frame:
                    raise UpstreamError("bad_input", "i2v needs initial_frame (path or in-project media id)")
                opts += ["--initial-frame", str(frame)]
                if end:
                    opts += ["--end-frame", str(end)]
            if mode == "r2v":
                refs = [str(r) for r in inputs.get("refs") or []]
                if not refs and not inputs.get("reference_entities"):
                    raise UpstreamError("bad_input", "r2v needs refs or reference_entities")
                cap = R2V_CAP.get(alias)
                if cap is not None and len(refs) + len(inputs.get("reference_entities") or []) > cap:
                    raise UpstreamError("bad_input", f"r2v refs > {alias} cap {cap}")
                for r in refs:
                    opts += ["--ref", r]
            if inputs.get("out_dir"):
                opts += ["--out-dir", str(inputs["out_dir"])]
            op = "video"
        else:
            raise UpstreamError("unsupported_by_upstream", f"{mid} kind {kind!r}")
        for ent in inputs.get("reference_entities") or []:
            opts += ["--reference-entity", str(ent)]
        project = inputs.get("project_id") or (plan.scope.project_id if plan.scope else None)
        if project:
            opts += ["--project", str(project)]
        if inputs.get("out_file"):
            opts += ["--out-file", str(inputs["out_file"])]
        expected = plan.estimated_cost.amount if plan.estimated_cost.unit == "flow_credits" else None
        return self._prepared(plan, op, sub, opts, positionals, expected, warnings,
                              supports_max_credits=(op == "video"), prompt=str(prompt))

    def _prepare_upscale(self, plan: RoutePlan, inputs: Mapping[str, Any], reg: Any) -> dict[str, Any]:
        media_id = inputs.get("media_id")
        if not media_id:
            raise UpstreamError("bad_input", "upscale needs media_id (the accepted take)")
        scale = (plan.settings.resolution or "1080p").lower()
        if scale not in UPSCALE_SCALES:
            raise UpstreamError("bad_input", f"scale {scale} not in {sorted(UPSCALE_SCALES)}")
        opts = ["--scale", scale]
        if inputs.get("out_dir"):
            opts += ["--out", str(inputs["out_dir"])]
        project = inputs.get("project_id") or (plan.scope.project_id if plan.scope else None)
        if project:
            opts += ["--project", str(project)]
        model = reg.models.get(plan.model_id or "", {})
        expected = ((model.get("pricing") or {}).get("upscale_credits") or {}).get(scale)
        if expected is None:
            expected = plan.estimated_cost.amount
        return self._prepared(plan, "upscale", ["video", "upscale"], opts, [str(media_id)], int(expected), [],
                              supports_max_credits=False)

    def _prepared(self, plan: RoutePlan, op: str, sub: list[str], opts: list[str], positionals: list[str],
                  expected: int | None, warnings: list[str], *, supports_max_credits: bool,
                  prompt: str | None = None) -> dict[str, Any]:
        return {
            "kind": "upstream_prepared", "job_id": plan.job_id, "op": op, "model_id": plan.model_id,
            "subcommand": sub, "options": opts + self.extra_args, "positionals": positionals,
            "expected_credits": expected, "supports_max_credits": supports_max_credits,
            "prompt_digest": digest(prompt) if prompt else None, "warnings": warnings,
            "capability_revision": plan.capability_revision,
        }

    def quote(self, prepared: Mapping[str, Any]) -> int | None:
        """Registry estimate; gflow has no dry-run quote (the real quote is checked by --max-credits)."""
        return prepared.get("expected_credits")

    def argv(self, prepared: Mapping[str, Any], *, max_credits: int | None) -> list[str]:
        opts = list(prepared["options"])
        if self.profile and "--profile" not in opts:
            opts += ["--profile", self.profile]
        if prepared.get("supports_max_credits") and max_credits is not None:
            opts += ["--max-credits", str(int(max_credits))]
        return [self.resolve_bin(), *prepared["subcommand"], *opts, "--json", "--", *prepared["positionals"]]

    def submit(self, prepared: Mapping[str, Any], *, max_credits: int, checkpoint: Path,
               attempt_id: str | None = None, queued_at: float | None = None) -> dict[str, Any]:
        """Run gflow once. Persists `sending` to checkpoint before spawning; refuses a dirty checkpoint."""
        checkpoint = Path(checkpoint)
        job_id = str(prepared["job_id"])
        attempt_id = attempt_id or uuid.uuid4().hex[:12]
        op = str(prepared["op"])
        span_fields = {"backend": "upstream", "model_id": prepared.get("model_id"), "op": op}
        if queued_at is not None:
            self.recorder.record(job_id, attempt_id, "queue_wait", time.time() - queued_at, **span_fields)
        if checkpoint.exists():
            prev = read_json(checkpoint)
            if prev.get("phase") not in (SubmitPhase.NOT_SENT.value, SubmitPhase.CANCELLED.value):
                raise UpstreamError("needs_reconcile",
                                    f"checkpoint {checkpoint} is {prev.get('phase')}; reconcile before resubmitting",
                                    {"attempt_id": prev.get("attempt_id")})
        expected = prepared.get("expected_credits")
        base = {"job_id": job_id, "attempt_id": attempt_id, "op": op, "model_id": prepared.get("model_id"),
                "expected_credits": expected, "max_credits": max_credits,
                "warnings": list(prepared.get("warnings") or [])}
        if expected is not None and expected > max_credits:
            receipt = SubmitReceipt(**base, phase=SubmitPhase.NOT_SENT, charged="no", next_action="fix_input",
                                    error=ErrorEnvelope(code="credit_cap_exceeded",
                                                        message=f"estimated {expected} credits > max {max_credits}",
                                                        details={"source": "registry", "quoted": expected}))
            self._write_checkpoint(checkpoint, receipt, [SubmitPhase.NOT_SENT])
            return receipt.model_dump(mode="json")
        argv = self.argv(prepared, max_credits=max_credits)  # raises gflow_not_found before `sending`
        atomic_write_json(checkpoint, {"kind": "upstream_checkpoint", "phase": SubmitPhase.SENDING.value,
                                       "history": [SubmitPhase.SENDING.value], "job_id": job_id,
                                       "attempt_id": attempt_id, "argv": self._redacted(argv, prepared),
                                       "sending_at": _now()})
        wall = time.time()
        try:
            out = _run(argv, timeout=self.timeouts.get(op, 1800.0), env=self._env())
        except OSError as exc:  # exec failed: the process never ran
            out = {"exit_code": None, "stdout": "", "stderr": str(exc), "timed_out": False, "elapsed_s": 0.0,
                   "first_output_s": None, "spawn_error": str(exc)}
        if out.get("first_output_s") is not None:
            self.recorder.record(job_id, attempt_id, "process_start", out["first_output_s"], started_at=wall,
                                 **span_fields)
        if out.get("spawn_error"):
            fields = {"phase": SubmitPhase.NOT_SENT, "charged": "no", "next_action": "fix_input", "exit_code": None,
                      "error": ErrorEnvelope(code="spawn_failed", message=out["spawn_error"])}
            history = [SubmitPhase.SENDING, SubmitPhase.UNKNOWN, SubmitPhase.NOT_SENT]
        else:
            fields = interpret(op, out["exit_code"], out["stdout"], timed_out=out["timed_out"],
                               expected_credits=expected)
            phase = fields["phase"]
            history = [SubmitPhase.SENDING]
            if phase == SubmitPhase.NOT_SENT:  # settled by gflow's own `charged: "no"` evidence
                history += [SubmitPhase.UNKNOWN, SubmitPhase.NOT_SENT]
            else:
                history.append(phase)
        ok = fields["phase"] == SubmitPhase.ACCEPTED and fields.get("error") is None
        self.recorder.record(job_id, attempt_id, "submit", out["elapsed_s"] - (out.get("first_output_s") or 0.0),
                             ok=ok, started_at=wall, exit_code=out["exit_code"], phase=str(fields["phase"]),
                             includes="upload,attach,submit,result,download (inside gflow)", **span_fields)
        self.recorder.record(job_id, attempt_id, "attempt_total", out["elapsed_s"], ok=ok, started_at=wall,
                             **span_fields)
        if out["stderr"] and fields.get("error") is not None:
            fields["error"].details.setdefault("stderr_tail", out["stderr"][-2000:])
        receipt = SubmitReceipt(**base, **{k: v for k, v in fields.items() if k in SubmitReceipt.model_fields},
                                duration_s=round(out["elapsed_s"], 3))
        self._write_checkpoint(checkpoint, receipt, history)
        return receipt.model_dump(mode="json")

    @staticmethod
    def _redacted(argv: list[str], prepared: Mapping[str, Any]) -> list[str]:
        """argv for the checkpoint, with the prompt replaced by its digest."""
        out = list(argv)
        if prepared.get("prompt_digest") and out:
            out[-1] = f"<prompt sha256:{prepared['prompt_digest'][:16]}>"
        return out

    @staticmethod
    def _write_checkpoint(path: Path, receipt: SubmitReceipt, history: list[SubmitPhase]) -> None:
        for a, b in itertools.pairwise(history):
            check_transition(a, b)
        prev = read_json(path) if path.exists() else {}
        atomic_write_json(path, {**prev, "kind": "upstream_checkpoint", "phase": receipt.phase.value,
                                 "history": [h.value for h in history], "settled_at": _now(),
                                 "receipt": receipt.model_dump(mode="json")})

    def reconcile(self, checkpoint: Path) -> SubmitPhase:
        """Offline settle from the checkpoint. `sending` means this process died mid-call -> unknown.

        Finding the media of an `unknown` attempt in Flow (gflow data list / project listing) is
        left to the scheduler: it needs a live read, which this adapter never starts on its own.
        """
        checkpoint = Path(checkpoint)
        if not checkpoint.exists():
            return SubmitPhase.NOT_SENT
        data = read_json(checkpoint)
        phase = SubmitPhase(data.get("phase", SubmitPhase.UNKNOWN.value))
        if phase == SubmitPhase.SENDING:
            data["phase"] = SubmitPhase.UNKNOWN.value
            data["history"] = [*data.get("history", []), SubmitPhase.UNKNOWN.value]
            atomic_write_json(checkpoint, data)
            return SubmitPhase.UNKNOWN
        if phase == SubmitPhase.ACCEPTED:
            outputs = (data.get("receipt") or {}).get("outputs") or []
            if outputs and all(Path(p).exists() for p in outputs):
                return SubmitPhase.ACCEPTED  # fetch() moves it to completed
        return phase

    def fetch(self, receipt: Mapping[str, Any], out_dir: Path, *, checkpoint: Path | None = None) -> list[Path]:
        """gflow already downloaded the artifact; verify it and copy it into out_dir."""
        out_dir = Path(out_dir)
        job_id, attempt_id = str(receipt.get("job_id")), str(receipt.get("attempt_id"))
        if receipt.get("phase") not in (SubmitPhase.ACCEPTED.value, SubmitPhase.COMPLETED.value):
            raise UpstreamError("not_accepted", f"receipt phase {receipt.get('phase')} has nothing to fetch")
        paths: list[Path] = []
        with self.recorder.span(job_id, attempt_id, "fetch", backend="upstream", model_id=receipt.get("model_id"),
                                op=receipt.get("op")) as extra:
            missing = [p for p in receipt.get("outputs") or [] if not Path(p).is_file()]
            if missing or not receipt.get("outputs"):
                extra["ok"] = False
                extra["missing"] = missing
            else:
                out_dir.mkdir(parents=True, exist_ok=True)
                for src in map(Path, receipt["outputs"]):
                    dst = out_dir / src.name
                    if src.resolve() != dst.resolve():
                        atomic_copy_file(src, dst)
                    paths.append(dst)
                extra["files"] = len(paths)
                extra["bytes"] = sum(p.stat().st_size for p in paths)
        if not paths:
            raise UpstreamError("output_missing", "gflow reported outputs that are not on disk",
                                {"outputs": receipt.get("outputs"), "media_ids": receipt.get("media_ids")})
        if checkpoint is not None and Path(checkpoint).exists():
            data = read_json(Path(checkpoint))
            if data.get("phase") == SubmitPhase.ACCEPTED.value:
                check_transition(SubmitPhase.ACCEPTED, SubmitPhase.COMPLETED)
                data["phase"] = SubmitPhase.COMPLETED.value
                data["history"] = [*data.get("history", []), SubmitPhase.COMPLETED.value]
                data["fetched"] = [str(p) for p in paths]
                atomic_write_json(Path(checkpoint), data)
        return paths
