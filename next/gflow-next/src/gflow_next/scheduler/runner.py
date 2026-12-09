"""Episode DAG executor (P7).

Per shot, in order (R1 §5):

    validate -> bind -> keyframe -> qa -> video -> upscale -> register

- validate  card/shot errors that concern this shot block it (`cards validate` errors)
- bind      ensure_media for every reference the keyframe prompt attaches; character entity ids
            are read from the cards' flow_binding (written by `sync push`)
- keyframe  reuse -> copy the approved plate; layered (needs_alpha / composite) -> transparent layers
            (NB3 via Ego, else codex gpt-image) + compose; otherwise NB3 via Ego, falling back to
            upstream gflow only when the Ego attempt is provably not sent
- qa        contact sheet + approve.json; nothing downstream runs until the keyframe sha is approved
- video     draft: Veo 3.1 Lite LP (0 credits); final: Omni 720p with --max-credits = the reservation
- upscale   final tier only (1080p)
- register  artifacts.json

Every step stores the digest of its inputs. A step that is done for the same digest
(and whose outputs still exist) is skipped, so `resume` / a re-run only redoes what
changed. Submit steps follow the lifecycle in contracts/lifecycle.py: budget is reserved
before the lane is taken, settled on evidence, held (with a reconcile task) on unknown.
An unknown attempt is never resubmitted until reconcile proves it was not sent.
"""

from __future__ import annotations

import inspect
import io
import re
import threading
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ..assets.cards import CardLibrary
from ..contracts.lifecycle import SubmitPhase
from ..contracts.prompt import CompiledPrompt
from ..contracts.receipts import SubmitReceipt
from ..contracts.shot import ShotSpec
from ..contracts.ui import UiTask
from ..episode import EpisodeSource
from ..jsonio import (
    atomic_copy_file,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    digest,
    read_json,
    sha256_file,
)
from ..routing import (
    KEYFRAME_EXTERNAL,
    VIDEO_TARGET,
    RoutingPolicy,
    load_registry,
    route_keyframe,
    route_upscale,
    route_video,
    shot_features,
)
from .backends import NeedsUi, Ports, from_ego, from_mapping, wants_ui
from .lane import FlowLane, LanePaused, acquire_lane, looks_abnormal
from .ledger import BudgetExceeded, CreditLedger
from .locks import exclusive_or_fail, file_lock
from .review import contact_sheet, is_approved
from .state import STEPS, RunConfig, RunState, RunStore, StepState, now

SCHEDULER_VERSION = "gflow-next-scheduler/0.1.0"
I2V_MAX_SIZE = (1920, 1080)  # Flow #719: 2K keyframes are refused as i2v first frames
I2V_MAX_BYTES = 1_000_000


class StepStop(Exception):
    """Stop this shot's pipeline here (the step state already says why)."""


# --------------------------------------------------------------------------- helpers


def parse_shots(spec: str | None, available: list[str]) -> list[str]:
    """`s01-s05`, `s01,s03,s07-s09` or None (all) -> shot ids in library order."""
    if not spec or spec == "all":
        return list(available)
    out: list[str] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        a, sep, b = part.partition("-")
        if a not in available or (sep and b not in available):
            raise ValueError(f"unknown shot in {part!r} (have {available[0]}..{available[-1]})")
        if sep:
            i, j = available.index(a), available.index(b)
            if j < i:
                raise ValueError(f"empty range {part!r}")
            out += available[i:j + 1]
        else:
            out.append(a)
    return list(dict.fromkeys(out))


def preview_shot(shot: ShotSpec, duration: int) -> ShotSpec:
    """The shot retimed to `duration` (draft previews run on 4/6/8 s Veo Lite LP).

    Beats are scaled proportionally (rounded to whole seconds) so every action stays in the preview
    and no segment shrinks to a sliver; the compiled prompt then lints against the model's
    real duration.
    """
    if duration == shot.duration:
        return shot
    k = duration / shot.duration

    def at(t: float) -> float:  # whole seconds: Veo timestamps are [00:SS-00:SS]
        return min(float(duration), float(int(t * k + 0.5)))

    beats = [b.model_copy(update={"t0": at(b.t0), "t1": at(b.t1)}) for b in shot.beats]
    beats[-1] = beats[-1].model_copy(update={"t1": float(duration)})
    beats = [b for b in beats if b.t1 > b.t0] or [shot.beats[0].model_copy(update={"t0": 0.0,
                                                                                    "t1": float(duration)})]
    return shot.model_copy(update={"duration": duration, "beats": beats})


def _files_exist(paths: list[str]) -> bool:
    return bool(paths) and all(Path(p).is_file() for p in paths)


def _rel(path: Path, base: Path) -> str | None:
    try:
        return str(Path(path).resolve().relative_to(base))
    except ValueError:
        return None


@dataclass
class Layout:
    entity: str
    x: float
    y: float
    scale: float


@dataclass
class RunResult:
    run_id: str
    status: str
    shots: dict[str, str]
    ledger: dict[str, int]
    contact_sheet: str | None = None
    waiting_review: list[str] = field(default_factory=list)
    waiting_ui: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    blocked: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


# --------------------------------------------------------------------------- runner


class EpisodeRunner:
    def __init__(self, root: Path, config: RunConfig, ports: Ports, *, lane: FlowLane | None = None,
                 registry: Any = None, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None, keyframe_resolution: str = "2K"):
        self.root = Path(root).resolve()
        self.config = config
        self.ports = ports
        self.store = RunStore(self.root, config.run_id)
        self.episode = EpisodeSource.load(config.episode)
        self.lib = CardLibrary.load(Path(config.library))
        self.registry = registry or load_registry(config.registry)
        pol = RoutingPolicy.load(config.policy)
        self.policy = replace(pol, quality=config.tier,
                              upscale=None if config.tier == "draft" else (pol.upscale or "1080p"))
        all_shots = {s.id: s for s in self.lib.shots.get(self.episode.episode_id, [])}
        if not all_shots:
            raise ValueError(f"library has no shots for {self.episode.episode_id}; run cards import-episode")
        missing = [s for s in config.shots if s not in all_shots]
        if missing:
            raise ValueError(f"shots not in the library: {missing}")
        self.shots = {sid: all_shots[sid] for sid in config.shots}
        lane_kw: dict[str, Any] = {"interval_s": config.submit_interval_s}
        if clock:
            lane_kw["clock"] = clock
        if sleep:
            lane_kw["sleep"] = sleep
        self.lane = lane or acquire_lane(self.root, **lane_kw)
        self.ledger = CreditLedger(self.store.dir / "ledger.json", cap=config.max_credits)
        self.keyframe_resolution = keyframe_resolution
        self._paused = threading.Event()
        self._compiler = None
        self._compile_lock = threading.Lock()
        self._validation: dict[str, list[str]] | None = None
        self._queue = None

    # ------------------------------------------------------------------ plumbing
    @property
    def queue(self):
        if self._queue is None:
            from ..adapters.computer_use import UiQueue

            self._queue = UiQueue(self.root, self.config.run_id, asset_root=self.root, lane=self.lane)
        return self._queue

    def compile(self, target: str, shot: ShotSpec | None, **opts: Any) -> CompiledPrompt:
        from ..prompts.compiler import CompileOptions, Compiler

        with self._compile_lock:
            if self._compiler is None:
                self._compiler = Compiler(self.lib)
            return self._compiler.compile(target, shot, CompileOptions(**opts), episode_id=self.episode.episode_id)

    def _upd(self, sid: str, step: str, **fields: Any) -> StepState:
        return self.store.update_step(sid, step, **fields)

    def _get(self, sid: str, step: str) -> StepState:
        return self.store.step(sid, step)

    def _block(self, sid: str, step: str, reason: str, status: str = "blocked") -> None:
        self._upd(sid, step, status=status, reason=reason)
        raise StepStop(reason)

    def _fresh(self, sid: str, step: str, dg: str) -> StepState | None:
        """The step if it is done for this digest with its outputs on disk; resets it when stale."""
        st = self._get(sid, step)
        if st.status in ("done", "skipped") and st.digest == dg and (not st.outputs or _files_exist(st.outputs)):
            return st
        if st.status in ("done", "skipped") and st.digest is not None and st.digest != dg:
            with self.store.edit() as state:
                s = state.shots[sid].step(step)
                s.reset("inputs changed")
        return None

    def _shot_dir(self, sid: str, step: str) -> Path:
        d = self.store.shot_dir(sid) / step
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------------ entry
    def run(self) -> RunResult:
        """Drive the run. Exactly one process may drive a run id at a time (raises LockBusy otherwise)."""
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            return self._run()

    def _run(self) -> RunResult:
        self.store.write_config(self.config)
        self.store.init(self.episode.episode_id, self.config.tier, list(self.shots))
        if self.config.reuse_from:
            self._reuse_from(self.config.reuse_from)
        with self.store.edit() as st:
            st.status = "running"
            st.events.append({"at": now(), "event": "run", "version": SCHEDULER_VERSION})
        self._validation = self._validate_library()
        workers = max(1, min(self.config.workers, len(self.shots)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="shot") as pool:
            list(pool.map(self._pipeline, self.shots))
        return self.finish()

    def finish(self) -> RunResult:
        state = self.store.load()
        pending = {}
        for sid, sh in state.shots.items():
            qa = sh.steps.get("qa")
            if qa and qa.status == "waiting_review":
                kf = sh.steps["keyframe"]
                pending[sid] = {"path": kf.outputs[0] if kf.outputs else None, "sha256": kf.sha256}
        sheet = contact_sheet(self.store.review_dir, pending)
        result = summarize(state, self.ledger.totals())
        result.contact_sheet = str(sheet) if sheet else None
        with self.store.edit() as st:
            st.status = result.status
        return result

    # ------------------------------------------------------------------ pipeline
    def _pipeline(self, sid: str) -> None:
        shot = self.shots[sid]
        try:
            self._step_validate(sid, shot)
            kf_route = route_keyframe(shot, shot_features(shot, self.lib), self.registry, self.policy)
            cp = self._keyframe_prompt(sid, shot, kf_route)
            self._step_bind(sid, shot, cp)
            self._step_keyframe(sid, shot, kf_route, cp)
            self._step_qa(sid, shot)
            v_out = self._step_video(sid, shot)
            self._step_upscale(sid, shot, v_out)
            self._step_register(sid)
        except StepStop:
            return
        except LanePaused as exc:
            self._paused.set()
            st = self.store.load().shots[sid]
            name = next((n for n in STEPS if not st.step(n).ok()), "register")
            self._upd(sid, name, status="paused", reason=str(exc))
        except Exception as exc:  # noqa: BLE001 — one shot's failure never stops the others
            st = self.store.load().shots[sid]
            name = next((n for n in STEPS if not st.step(n).ok()), "register")
            self._upd(sid, name, status="failed", reason=f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------ validate
    def _validate_library(self) -> dict[str, list[str]]:
        issues = [i for i in self.lib.validate(check_files=True) if i.level == "error"]
        out: dict[str, list[str]] = {}
        for sid, shot in self.shots.items():
            keys = {f"character:{c}" for c in shot.cast_ids()} | {f"set:{shot.set_id}", "style"}
            keys |= {f"prop:{p.id}" for p in shot.props_in_frame} | {f"prop:{p}" for p in shot.props_offscreen}
            keys.add(f"shot:{self.episode.episode_id}/{sid}")
            hits = []
            for i in issues:
                head = re.split(r"[ /]", i.where, maxsplit=1)[0] if not i.where.startswith("shot:") else \
                    i.where.split(" ")[0]
                if i.where in keys or head in keys:
                    hits.append(str(i))
            out[sid] = hits
        return out

    def _step_validate(self, sid: str, shot: ShotSpec) -> None:
        errors = (self._validation or {}).get(sid, [])
        dg = digest({"shot": shot.model_dump(mode="json", by_alias=True), "errors": errors,
                     "style": self.lib.style_digest()})
        if errors:
            self._upd(sid, "validate", digest=dg, data={"errors": errors})
            self._block(sid, "validate", f"card errors: {errors[0]}" + (f" (+{len(errors) - 1})" if
                                                                          len(errors) > 1 else ""))
        self._upd(sid, "validate", status="done", digest=dg, reason=None, data={"errors": []})

    # ------------------------------------------------------------------ prompts
    def _lint_gate(self, sid: str, step: str, cp: CompiledPrompt, label: str | None = None) -> None:
        if cp.lint and cp.lint.blocked:
            errs = [f"{f.rule_id}: {f.message}" for f in cp.lint.errors()]
            self._upd(sid, step, data={"lint": errs, "target": cp.target})
            self._block(sid, step, f"lint error{' in ' + label if label else ''}: " + "; ".join(errs))

    def _keyframe_prompt(self, sid: str, shot: ShotSpec, route) -> CompiledPrompt | None:
        if shot.keyframe.mode == "reuse" or self._layered(shot):
            return None
        target = ("gptimage_keyframe" if route.model_id and route.model_id.startswith(KEYFRAME_EXTERNAL)
                  else "nb3_keyframe")
        cp = self.compile(target, shot)
        self._write_prompt(sid, "keyframe", cp)
        self._lint_gate(sid, "keyframe", cp)
        return cp

    def _write_prompt(self, sid: str, step: str, cp: CompiledPrompt, name: str = "prompt") -> Path:
        d = self._shot_dir(sid, step)
        atomic_write_json(d / f"{name}.json", cp.model_dump(mode="json"))
        atomic_write_text(d / f"{name}.txt", cp.text + "\n")
        return d / f"{name}.txt"

    @staticmethod
    def _layered(shot: ShotSpec) -> bool:
        return shot.keyframe.mode != "reuse" and (shot.needs_alpha or shot.keyframe.mode == "composite")

    def _ref_paths(self, cp: CompiledPrompt | None) -> list[Path]:
        return [Path(r.path) for r in (cp.refs if cp else []) if r.path]

    # ------------------------------------------------------------------ bind
    def _step_bind(self, sid: str, shot: ShotSpec, cp: CompiledPrompt | None) -> None:
        project = self.config.project_id
        refs = self._ref_paths(cp)
        chars = {}
        for cid in shot.cast_ids():
            fb = self.lib.characters[cid].flow_binding if cid in self.lib.characters else None
            if fb and fb.entity_id and fb.project_id == project and fb.entity_kind == "character":
                chars[cid] = fb.entity_id
        shas = [sha256_file(p) for p in refs if p.is_file()]
        dg = digest({"project": project, "refs": shas, "characters": chars})
        if self._fresh(sid, "bind", dg):
            return
        if not refs and not chars:
            self._upd(sid, "bind", status="skipped", digest=dg, reason="no references to bind")
            return
        if not project or self.ports.flow is None or self.config.keyframe_backend == "upstream":
            self._upd(sid, "bind", status="skipped", digest=dg,
                      reason="no Flow project/port: gflow uploads the references itself",
                      data={"characters": chars})
            return
        missing = [c for c in shot.cast_ids() if c not in chars]
        media: dict[str, str] = {}
        for path in refs:
            if not path.is_file():
                self._block(sid, "bind", f"reference file missing: {path}")
            sha = sha256_file(path)
            with self.lane.write():
                media[sha] = self.ports.flow.ensure_media(project, path, sha, "reference")
        self._upd(sid, "bind", status="done", digest=dg, media_ids=list(media.values()), reason=None,
                  data={"media": media, "characters": chars,
                        "unbound_characters": missing,
                        "hint": "run `gflow-next sync push` to create Flow characters" if missing else None})

    # ------------------------------------------------------------------ keyframe
    def _step_keyframe(self, sid: str, shot: ShotSpec, route, cp: CompiledPrompt | None) -> None:
        if shot.keyframe.mode == "reuse":
            src = (self.episode.dir / shot.keyframe.image) if shot.keyframe.image else None
            if src is None or not src.is_file():
                self._block(sid, "keyframe", f"reuse image missing: {shot.keyframe.image}")
            sha = sha256_file(src)
            dg = digest({"reuse": sha})
            if self._fresh(sid, "keyframe", dg):
                return
            dst = self._shot_dir(sid, "keyframe") / f"reuse{src.suffix.lower()}"
            atomic_copy_file(src, dst)
            self._upd(sid, "keyframe", status="done", digest=dg, outputs=[str(dst)], sha256=sha, backend="local",
                      reason=None, data={"source": str(src)})
            return
        if self._layered(shot):
            self._layered_keyframe(sid, shot)
            return
        assert cp is not None
        dg = digest({"prompt": cp.input_digest, "model": route.model_id, "refs": [r.sha256 for r in cp.refs]})
        if self._fresh(sid, "keyframe", dg):
            return
        st = self._get(sid, "keyframe")
        if st.status == "unknown":
            self._reconcile(sid, "keyframe", st)
            st = self._get(sid, "keyframe")
            if st.status == "done":
                return
            if st.status != "pending":
                raise StepStop("keyframe outcome unknown")
        if st.status == "waiting_ui":
            if not self._collect_ui(sid, "keyframe", st):
                raise StepStop("waiting for CU")
            return
        self._upd(sid, "keyframe", digest=dg, model_id=route.model_id)
        if route.backend == "external_image":
            self._external_keyframe(sid, shot, cp, dg)
            return
        try:
            self._generate_still(sid, "keyframe", cp, route, transparent=False)
        except NeedsUi as exc:
            self._needs_ui(sid, "keyframe", exc, files=self._ref_paths(cp),
                           prompt=self._shot_dir(sid, "keyframe") / "prompt.txt",
                           settings={"model": route.model_id, "aspect": "16:9", "resolution": self.keyframe_resolution},
                           amount=route.estimated_cost.amount)

    def _backends(self) -> list[str]:
        order = []
        kb = self.config.keyframe_backend
        if kb in ("auto", "ego") and self.ports.nb3 is not None and self.config.project_id:
            order.append("ego")
        if kb in ("auto", "upstream") and self.ports.generation is not None:
            order.append("upstream")
        return order

    def _generate_still(self, sid: str, step: str, cp: CompiledPrompt, route, *, transparent: bool,
                        layer: str | None = None) -> list[Path]:
        """NB3 via Ego first; upstream gflow only if the Ego attempt was provably not sent."""
        order = self._backends()
        if transparent:
            order = [b for b in order if b == "ego"]  # gflow has no transparency flag
        if not order:
            if layer is not None:
                return []
            self._block(sid, step, "no keyframe backend: pass --project for Ego NB3 or configure gflow")
        last: SubmitReceipt | None = None
        for backend in order:
            if backend == "ego":
                receipt = self._ego_submit(sid, step, cp, transparent=transparent, layer=layer)
            else:
                receipt = self._port_submit(sid, step, route, {
                    "prompt": cp.text, "refs": [str(p) for p in self._ref_paths(cp)],
                    "out_dir": str(self._shot_dir(sid, step) / "gflow"), "project_id": self.config.project_id,
                }, op="image", layer=layer)
            last = receipt
            if receipt.phase == SubmitPhase.NOT_SENT and not wants_ui(receipt) and \
                    not looks_abnormal(receipt.model_dump(mode="json")):
                continue  # safe to try the next backend (never after an unusual-activity signal)
            break
        assert last is not None
        if layer is not None and last.phase == SubmitPhase.NOT_SENT and not wants_ui(last):
            return []  # the caller falls back to gpt-image for this layer (not a Flow write)
        if layer is not None and last.phase == SubmitPhase.ACCEPTED and last.error is not None and \
                last.error.code == "invalid_artifact":
            # NB3 drew the layer but it is not transparent: settle the 0-credit take, fall back to gpt-image
            if self.ledger.entries().get(last.attempt_id, {}).get("state") in ("reserved", "unknown"):
                self.ledger.settle(last.attempt_id, int(last.quoted_credits or 0), estimated=last.quoted_credits is None)
            self.store.event(shot=sid, step=step, event="layer_not_transparent", layer=layer,
                             attempt_id=last.attempt_id)
            self._upd(sid, step, data={**self._get(sid, step).data, "layer_inflight": None})
            return []
        return self._settle_receipt(sid, step, last, layer=layer)

    def _attempt(self, sid: str, step: str, layer: str | None = None) -> tuple[str, int]:
        st = self._get(sid, step)
        n = st.attempt + 1
        job = f"{sid}-{step}" + (f"-{layer}" if layer else "")
        return f"{job}-a{n}", n

    @contextmanager
    def _submit_slot(self, job_id: str, attempt_id: str) -> Iterator[None]:
        """lane.submit(); a reservation whose submit never got the lane (paused, interrupted) is released."""
        entered = False
        try:
            with self.lane.submit(job_id):
                entered = True
                yield
        except BaseException:
            if not entered and self.ledger.entries().get(attempt_id, {}).get("state") == "reserved":
                self.ledger.release(attempt_id, "lane not entered")
            raise

    def _ego_submit(self, sid: str, step: str, cp: CompiledPrompt, *, transparent: bool,
                    layer: str | None) -> SubmitReceipt:
        attempt_id, n = self._attempt(sid, step, layer)
        out_dir = self._shot_dir(sid, step)
        output = out_dir / f"{attempt_id}.png"
        checkpoint = out_dir / f"{attempt_id}.flow.json"
        job_id = f"{sid}-{step}"
        self._check_paused()
        self.ledger.reserve(attempt_id, job_id, 0)
        extra = {"data": {**self._get(sid, step).data,
                          "layer_inflight": {"entity": layer, "digest": cp.input_digest}}} if layer else {}
        self._upd(sid, step, attempt=n, attempt_id=attempt_id, checkpoint=str(checkpoint), backend="ego_ui",
                  phase=SubmitPhase.NOT_SENT.value, status="pending", **extra)
        with self._submit_slot(job_id, attempt_id):
            try:
                raw = self.ports.nb3.nb3_generate(
                    self.config.project_id, cp.text, output, aspect="16:9", resolution=self.keyframe_resolution,
                    image_refs=self._ref_paths(cp), transparent=transparent, checkpoint=checkpoint)
            except Exception as exc:  # noqa: BLE001 — Ego validation errors are raised before sending
                raw = {"status": "error", "code": type(exc).__name__, "message": str(exc)}
                if checkpoint.exists():
                    seen = read_json(checkpoint).get("phase")
                    raw["phase"] = "accepted" if seen == "accepted" else "unknown"
                else:
                    raw["phase"] = "not_sent"
            receipt = from_ego(job_id, attempt_id, raw, output)
            # inside the lane: the next submit must already see this signal (backoff / pause)
            self.lane.report(looks_abnormal(receipt.model_dump(mode="json")))
        self._upd(sid, step, receipt=receipt.model_dump(mode="json"), phase=receipt.phase.value)
        if receipt.phase == SubmitPhase.NOT_SENT:
            self.ledger.release(attempt_id, receipt.error.code if receipt.error else "not_sent")
        return receipt

    def _port_submit(self, sid: str, step: str, route, inputs: dict[str, Any], *, op: str,
                     layer: str | None = None) -> SubmitReceipt:
        """prepare -> quote -> reserve -> lane -> submit through the GenerationPort."""
        port = self.ports.generation
        job_id = f"{sid}-{step}"
        if port is None:
            self._block(sid, step, "no generation port (gflow) configured")
        try:
            prepared = port.prepare(route, inputs)
        except Exception as exc:
            code = getattr(exc, "code", type(exc).__name__)
            if code in ("unsupported_by_upstream", "needs_ui_action"):
                raise NeedsUi(str(exc), details={"code": code}) from exc
            self._block(sid, step, f"prepare failed ({code}): {exc}", status="failed")
        if isinstance(prepared, UiTask):
            raise NeedsUi("adapter returned needs_ui_action", details={"task": prepared.model_dump(mode="json")})
        quote = port.quote(prepared)
        amount = int(quote if quote is not None else route.estimated_cost.amount)
        attempt_id, n = self._attempt(sid, step, layer)
        checkpoint = self._shot_dir(sid, step) / f"{attempt_id}.checkpoint.json"
        self._check_paused()  # before reserving: a paused lane must not strand a reservation
        try:
            self.ledger.reserve(attempt_id, job_id, amount)
        except BudgetExceeded as exc:
            self._block(sid, step, f"budget: {exc}")
        kwargs: dict[str, Any] = {"max_credits": amount, "checkpoint": checkpoint}
        if "attempt_id" in inspect.signature(port.submit).parameters:
            kwargs["attempt_id"] = attempt_id
        with self._submit_slot(job_id, attempt_id):
            self._upd(sid, step, attempt=n, attempt_id=attempt_id, checkpoint=str(checkpoint),
                      backend=port.name, model_id=route.model_id, phase=SubmitPhase.NOT_SENT.value,
                      status="pending", data={**self._get(sid, step).data, "quoted": quote, "reserved": amount,
                                              "abnormal_hold": None})
            try:
                raw = port.submit(prepared, **kwargs)
            except Exception as exc:  # noqa: BLE001 — the checkpoint decides not_sent vs unknown
                sent = checkpoint.exists() and read_json(checkpoint).get("phase") not in ("not_sent", None)
                raw = {"phase": "unknown" if sent else "not_sent", "charged": "maybe" if sent else "no",
                       "error": {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)},
                       "next_action": "reconcile" if sent else "fix_input"}
            receipt = from_mapping(job_id, attempt_id, raw, backend="upstream", op=op)
            if receipt.attempt_id != attempt_id:
                receipt = receipt.model_copy(update={"attempt_id": attempt_id})
            abnormal = looks_abnormal(receipt.model_dump(mode="json"))
            self.lane.report(abnormal)  # inside the lane, before anyone else can submit
        if receipt.phase == SubmitPhase.NOT_SENT and abnormal and checkpoint.exists():
            # gflow's `charged: "no"` says Flow did not bill, not that no generation exists: R2 saw Flow show
            # "unusual activity / not charged" and the take appear afterwards. The request left the machine
            # (checkpoint written), so treat it as unknown: budget held, never resubmitted until a person (or a
            # CU reconcile) has checked the project — `gflow-next reconcile ... --not-sent` releases it.
            receipt = receipt.model_copy(update={
                "phase": SubmitPhase.UNKNOWN, "charged": "maybe", "next_action": "reconcile",
                "warnings": [*receipt.warnings, ("unusual-activity refusal after the request was sent: Flow may "
                                                 "still create the take; check the project before resubmitting")]})
            self._upd(sid, step, data={**self._get(sid, step).data, "abnormal_hold": True})
            self.store.event(shot=sid, step=step, event="abnormal_held", attempt_id=attempt_id)
        self._upd(sid, step, receipt=receipt.model_dump(mode="json"), phase=receipt.phase.value)
        if receipt.phase == SubmitPhase.NOT_SENT:
            self.ledger.release(attempt_id, receipt.error.code if receipt.error else "not_sent")
            if abnormal:  # never resubmitted automatically: the lane backs off, a later resume retries
                self.store.event(shot=sid, step=step, event="abnormal_not_retried", attempt_id=attempt_id)
        return receipt

    def _check_paused(self) -> None:
        if self._paused.is_set() or self.lane.paused:
            self._paused.set()
            raise LanePaused("Flow lane is paused; run `gflow-next resume <run>` after checking the account")

    def _settle_receipt(self, sid: str, step: str, receipt: SubmitReceipt, *, layer: str | None = None,
                        fetch: bool = True) -> list[Path]:
        """Apply one receipt to the ledger and the step. Returns outputs, or raises StepStop."""
        key = receipt.attempt_id
        if wants_ui(receipt) and receipt.phase == SubmitPhase.NOT_SENT:
            raise NeedsUi(receipt.error.message if receipt.error else "adapter needs the UI",
                          details={"code": receipt.error.code if receipt.error else None})
        if receipt.phase == SubmitPhase.NOT_SENT:
            code = receipt.error.code if receipt.error else "not_sent"
            why = "Flow unusual-activity signal; not retried automatically, `resume` after the cooldown — " \
                if looks_abnormal(receipt.model_dump(mode="json")) else ""
            self._block(sid, step, f"{why}not sent ({code}): {receipt.error.message if receipt.error else ''}",
                        status="failed")
        prior_task = self._get(sid, step).ui_task_id
        if receipt.phase in (SubmitPhase.UNKNOWN, SubmitPhase.SENDING):
            task = self.ledger.hold(key, receipt.error.code if receipt.error else "unknown")
            ui_task = self._publish_reconcile(sid, step, receipt)
            self._upd(sid, step, status="unknown", phase=SubmitPhase.UNKNOWN.value, reconcile_task=str(task),
                      ui_task_id=ui_task or prior_task,
                      reason="submit outcome unknown: budget held, reconcile before any retry")
            raise StepStop("unknown")
        # accepted (or completed): the provider took it. Settle only once the take is on disk; until then the
        # reservation is held (unknown) so a manual reconcile can still correct the charge.
        entry_state = self.ledger.entries().get(key, {}).get("state")
        charged = receipt.quoted_credits if receipt.quoted_credits is not None else \
            (self.ledger.entries().get(key, {}).get("amount") or 0)
        outputs = [Path(p) for p in receipt.outputs]
        if fetch and receipt.backend == "upstream" and self.ports.generation is not None:
            try:
                outputs = self.ports.generation.fetch(receipt.model_dump(mode="json"),
                                                      self._shot_dir(sid, step) / receipt.attempt_id)
            except Exception as exc:  # noqa: BLE001 — accepted but unfetched -> reconcile
                outputs = []
                receipt.warnings.append(f"fetch: {exc}")
        if not outputs or not all(p.is_file() for p in outputs):
            task_file = None
            if entry_state in ("reserved", "unknown"):
                task_file = str(self.ledger.hold(key, "accepted without artifact"))
            task = self._publish_reconcile(sid, step, receipt)
            self._upd(sid, step, status="unknown", phase=SubmitPhase.ACCEPTED.value, ui_task_id=task or prior_task,
                      media_ids=receipt.media_ids, reconcile_task=task_file or self._get(sid, step).reconcile_task,
                      reason="accepted but the artifact is not on disk: reconcile/fetch it")
            raise StepStop("accepted without artifact")
        if entry_state in ("reserved", "unknown"):
            self.ledger.settle(key, charged, estimated=receipt.charged != "yes" or receipt.quoted_credits is None)
        if layer is None:
            self._upd(sid, step, status="done", phase=SubmitPhase.COMPLETED.value, outputs=[str(p) for p in outputs],
                      sha256=sha256_file(outputs[0]), media_ids=receipt.media_ids, credits=charged, reason=None)
        return outputs

    # ------------------------------------------------------------------ reconcile / UI
    def _publish_ui(self, sid: str, step: str, *, reason: str, intent: str, phase: str,
                    files: list[Path], prompt: Path | None, settings: dict[str, Any],
                    max_credits: int | None) -> str:
        from ..contracts.ui import UiAuthorization, UiFile, UiInputs, UiScope

        st = self._get(sid, step)
        task_id = f"{sid}-{step}-ui{st.attempt + 1}" if intent != "reconcile" else f"{st.attempt_id}-reconcile"
        ui_files = []
        for f in files:
            if not Path(f).is_file():
                raise ValueError(f"UI task input is missing: {f}")
            sha = sha256_file(Path(f))
            rel = _rel(f, self.root)
            if rel is None:  # outside the CU asset root (e.g. the card library): stage a content-addressed copy
                staged = self.store.dir / "ui_inputs" / f"{sha[:24]}{Path(f).suffix.lower()}"
                if not staged.is_file() or sha256_file(staged) != sha:
                    atomic_copy_file(Path(f), staged)
                rel = _rel(staged, self.root)
            ui_files.append(UiFile(relative_path=rel, sha256=sha, role="reference"))
        submit = intent == "execute"
        actions = (["inspect", "screenshot", "upload", "bind_reference", "set_settings", "submit"] if submit
                   else ["inspect", "screenshot"])
        auth = UiAuthorization(max_submits=1, max_credits=max_credits or 0) if submit else UiAuthorization()
        task = UiTask(
            task_id=task_id, job_id=f"{sid}-{step}", attempt_id=task_id if submit else st.attempt_id,
            run_id=self.config.run_id, reason=reason, intent=intent, phase=phase,
            scope=UiScope(project_id=self.config.project_id or "unbound"),
            inputs=UiInputs(operation=f"{step}:{settings.get('model') or ''}".rstrip(":"),
                            media_ids=list(self._get(sid, "bind").media_ids), files=ui_files,
                            prompt_ref=_rel(prompt, self.root) if prompt else None,
                            settings={k: v for k, v in settings.items() if isinstance(v, (str, int, float, bool))}),
            allowed_actions=actions, authorization=auth,
        )
        self.queue.publish(task)
        return task_id

    def _publish_reconcile(self, sid: str, step: str, receipt: SubmitReceipt) -> str | None:
        try:
            return self._publish_ui(sid, step, reason="reconcile", intent="reconcile", phase="unknown", files=[],
                                    prompt=None, settings={"model": receipt.model_id or "",
                                                           "attempt": receipt.attempt_id,
                                                           "media_ids": ",".join(receipt.media_ids)},
                                    max_credits=None)
        except (ValueError, OSError) as exc:
            self.store.event(shot=sid, step=step, event="reconcile_task_failed", message=str(exc))
            return None

    def _needs_ui(self, sid: str, step: str, exc: NeedsUi, *, files: list[Path], prompt: Path | None,
                  settings: dict[str, Any], amount: int) -> None:
        """Reserve the quote, publish an execute UiTask (one submit, capped) and park the shot."""
        st = self._get(sid, step)
        task_id = f"{sid}-{step}-ui{st.attempt + 1}"
        try:
            self.ledger.reserve(task_id, f"{sid}-{step}", amount)
        except BudgetExceeded as be:
            self._block(sid, step, f"budget: {be}")
        try:
            published = self._publish_ui(sid, step, reason="selector_drift" if exc.details.get("code") else
                                         "capability_discovery", intent="execute", phase="not_sent", files=files,
                                         prompt=prompt, settings=settings, max_credits=amount)
        except BaseException:
            if self.ledger.entries().get(task_id, {}).get("state") == "reserved":
                self.ledger.release(task_id, "UI task not published")
            raise
        self._upd(sid, step, status="waiting_ui", ui_task_id=published, attempt=st.attempt + 1,
                  attempt_id=published, backend="computer_use", reason=f"needs UI: {exc.reason}")
        raise StepStop("waiting_ui")

    def _collect_ui(self, sid: str, step: str, st: StepState) -> bool:
        """True when the CU result completed the step."""
        if not st.ui_task_id:
            return False
        result = self.queue.collect(st.ui_task_id)
        if result is None:
            return False
        key = st.ui_task_id
        entry = self.ledger.entries().get(key)
        if result.status == "completed" and result.artifacts:
            paths = [self.root / a.relative_path for a in result.artifacts]
            # no quote in the result: count the reservation, never 0 (an unpriced take must not free budget)
            charged = result.quote_credits if result.quote_credits is not None else \
                int((entry or {}).get("amount") or 0)
            if entry and entry["state"] in ("reserved", "unknown"):
                self.ledger.settle(key, charged,
                                   estimated=result.charge_state != "confirmed" or result.quote_credits is None)
            media = [e.remote_id for e in result.effects if e.remote_id]
            self._upd(sid, step, status="done", phase=SubmitPhase.COMPLETED.value, outputs=[str(p) for p in paths],
                      sha256=sha256_file(paths[0]), media_ids=media, credits=charged, reason=None)
            return True
        if result.status == "failed_safe":
            if entry and entry["state"] == "reserved":
                self.ledger.release(key, "cu failed_safe")
            self._upd(sid, step, status="failed", reason="CU failed_safe: " + "; ".join(result.observations))
            return False
        if result.phase == "unknown" and entry and entry["state"] == "reserved":
            self.ledger.hold(key, "cu reported unknown")
            self._upd(sid, step, status="unknown", reason="CU outcome unknown")
        return False

    def _reconcile(self, sid: str, step: str, st: StepState) -> None:
        """Re-check an unknown attempt offline (checkpoint / CU result). Never resubmits."""
        key = st.attempt_id or ""
        layer = (st.data.get("layer_inflight") or {}) if step == "keyframe" else {}
        if st.ui_task_id:
            result = self.queue.collect(st.ui_task_id)
            if result is not None and result.status == "completed" and result.artifacts:
                paths = [self.root / a.relative_path for a in result.artifacts]
                entry = self.ledger.entries().get(key, {})
                charged = result.quote_credits if result.quote_credits is not None else int(entry.get("amount") or 0)
                if entry.get("state") in ("reserved", "unknown"):
                    self.ledger.settle(key, charged, estimated=True)
                if layer.get("entity"):
                    self._layer_recovered(sid, layer, paths[0], "computer_use")
                    return
                media = [e.remote_id for e in result.effects if e.remote_id] or st.media_ids
                self._upd(sid, step, status="done", phase=SubmitPhase.COMPLETED.value,
                          outputs=[str(p) for p in paths], sha256=sha256_file(paths[0]), media_ids=media,
                          credits=charged, reason=None)
                return
        if st.data.get("abnormal_hold"):
            return  # only a CU result (above) or `gflow-next reconcile` settles an unusual-activity refusal
        if st.backend == "ego_ui" or not st.checkpoint or self.ports.generation is None:
            ck = Path(st.checkpoint) if st.checkpoint else None
            seen = read_json(ck).get("phase") if ck and ck.exists() else None
            output = Path(str(ck).removesuffix(".flow.json") + ".png") if ck else None
            open_entry = self.ledger.entries().get(key, {}).get("state") in ("reserved", "unknown")
            if seen == "not_sent":
                if open_entry:
                    self.ledger.release(key, "reconciled: not sent")
                self._reset(sid, step, "reconciled: not sent")
            elif seen == "completed" and output is not None and output.is_file():
                if open_entry:
                    self.ledger.settle(key, 0)
                if layer.get("entity"):
                    self._layer_recovered(sid, layer, output, "ego_ui")
                    return
                self._upd(sid, step, status="done", phase=SubmitPhase.COMPLETED.value, outputs=[str(output)],
                          sha256=sha256_file(output), reason=None)
            return
        phase = self.ports.generation.reconcile(Path(st.checkpoint))
        if phase == SubmitPhase.NOT_SENT:
            if self.ledger.entries().get(key, {}).get("state") in ("reserved", "unknown"):
                self.ledger.release(key, "reconciled: not sent")
            self._reset(sid, step, "reconciled: not sent")
        elif phase in (SubmitPhase.ACCEPTED, SubmitPhase.COMPLETED):
            data = read_json(Path(st.checkpoint)).get("receipt") or st.receipt or {}
            receipt = from_mapping(f"{sid}-{step}", key, {**data, "phase": SubmitPhase.ACCEPTED.value})
            try:
                self._settle_receipt(sid, step, receipt)
            except StepStop:
                pass

    def _layer_recovered(self, sid: str, layer: Mapping[str, Any], path: Path, backend: str) -> None:
        """A reconciled layer take: record it as that layer only; the step goes back to pending so the
        remaining layers and the composite still run (never mark the whole keyframe done with one layer)."""
        with self.store.edit() as state:
            st = state.shots[sid].step("keyframe")
            layers = dict(st.data.get("layers") or {})
            layers[layer["entity"]] = {"path": str(path), "sha256": sha256_file(path), "digest": layer.get("digest"),
                                       "backend": backend}
            st.data = {**st.data, "layers": layers, "layer_inflight": None}
            st.status, st.phase, st.reason = "pending", None, f"layer {layer['entity']} reconciled"
            st.updated_at = now()

    def _reset(self, sid: str, step: str, why: str) -> None:
        with self.store.edit() as state:
            state.shots[sid].step(step).reset(why)

    # ------------------------------------------------------------------ layered keyframes
    def _layout(self, sid: str, entities: list[str]) -> list[Layout]:
        path = Path(self.config.library) / "episodes" / self.episode.episode_id / "layouts" / f"{sid}.json"
        if path.exists():
            return [Layout(**item) for item in read_json(path)]
        n = len(entities)
        out = []
        for i, ent in enumerate(entities):
            prop = ent.startswith("prop:")
            out.append(Layout(ent, x=(i + 1) / (n + 1), y=0.92, scale=0.18 if prop else 0.28))
        return out

    def _layer_plate(self, shot: ShotSpec) -> Path | None:
        scene = self.lib.sets.get(shot.set_id)
        setup = scene.setups.get(shot.setup) if scene else None
        plate = self.lib.resolve_ref("set", shot.set_id, setup.plate) if setup else None
        return plate if plate is not None and plate.is_file() else None

    def _layer_jobs(self, shot: ShotSpec, plate: Path | None) -> list[tuple[str, CompiledPrompt, CompiledPrompt]]:
        """(entity, NB3 layer prompt, gpt-image layer prompt) per cast member and prop in frame.

        The gpt-image prompt carries the set plate as its style reference (an approved image of this episode)."""
        style = {"style_ref": str(plate)} if plate is not None else {}
        jobs: list[tuple[str, CompiledPrompt, CompiledPrompt]] = []
        for c in shot.cast:
            opts = {"entity": c.id, "pose": c.action, "expression": c.expression}
            jobs.append((c.id, self.compile("nb3_layer_character", shot, **opts),
                         self.compile("gptimage_layer", shot, **opts, **style)))
        for p in shot.props_in_frame:
            nb3 = self.compile("nb3_layer_prop", shot, entity=f"prop:{p.id}", state=p.state)
            gpt = self.compile("gptimage_layer", shot, entity=f"prop:{p.id}", state=p.state, **style)
            jobs.append((f"prop:{p.id}", nb3, gpt))
        return jobs

    def _layered_keyframe(self, sid: str, shot: ShotSpec) -> None:
        from ..compose import Layer, compose_to_png

        plate = self._layer_plate(shot)
        if plate is None:
            self._block(sid, "keyframe", f"layered keyframe needs the {shot.set_id}/{shot.setup} plate")
        jobs = self._layer_jobs(shot, plate)
        for ent, nb3, _gpt in jobs:
            self._write_prompt(sid, "keyframe", nb3, name=f"layer-{ent.replace(':', '_')}")
            self._lint_gate(sid, "keyframe", nb3, label=ent)
        layout = self._layout(sid, [e for e, _, _ in jobs])
        dg = digest({"plate": sha256_file(plate), "layers": [(e, c.input_digest) for e, c, _ in jobs],
                     "layout": [lay.__dict__ for lay in layout]})
        if self._fresh(sid, "keyframe", dg):
            return
        st = self._get(sid, "keyframe")
        if st.status == "unknown":
            self._reconcile(sid, "keyframe", st)
            if self._get(sid, "keyframe").status != "pending":
                raise StepStop("layer outcome unknown")
        self._upd(sid, "keyframe", digest=dg)
        layers_done: dict[str, Any] = dict(self._get(sid, "keyframe").data.get("layers") or {})
        for ent, nb3, gpt in jobs:
            done = layers_done.get(ent)
            if done and done.get("digest") in (nb3.input_digest, gpt.input_digest) and Path(done["path"]).is_file():
                continue
            paths = self._generate_still(sid, "keyframe", nb3, None, transparent=True, layer=ent)
            backend, layer_digest = "ego_ui", nb3.input_digest
            if not paths:
                paths, backend, layer_digest = self._external_layer(sid, gpt, ent), "codex_gptimage", gpt.input_digest
            layers_done[ent] = {"path": str(paths[0]), "sha256": sha256_file(paths[0]), "digest": layer_digest,
                                "backend": backend}
            self._upd(sid, "keyframe", data={**self._get(sid, "keyframe").data, "layers": layers_done,
                                             "layer_inflight": None})
        out = self._shot_dir(sid, "keyframe") / f"composite-{dg[:12]}.png"
        if not out.exists():
            compose_to_png(plate, [Layer(Path(layers_done[lay.entity]["path"]), lay.x, lay.y, lay.scale)
                                   for lay in layout], out)
        self._upd(sid, "keyframe", status="done", digest=dg, outputs=[str(out)], sha256=sha256_file(out),
                  backend="compose", reason=None)

    @staticmethod
    def _new_dir(base: Path) -> Path:
        """`base-1`, `base-2`, ...: providers never overwrite an earlier take (redo after reject/edit)."""
        i = 1
        while (cand := base.with_name(f"{base.name}-{i}")).exists():
            i += 1
        return cand

    def _external_layer(self, sid: str, cp: CompiledPrompt | None, ent: str) -> list[Path]:
        provider = self.ports.external_image
        if provider is None or cp is None:
            self._block(sid, "keyframe", f"layer {ent}: NB3 transparent unavailable and no gpt-image provider")
        self._lint_gate(sid, "keyframe", cp, label=f"{ent} (gpt-image)")
        out_dir = self._new_dir(self._shot_dir(sid, "keyframe") / f"gptimage-{ent.replace(':', '_')}")
        paths = provider.generate(cp, out_dir, transparent=True, max_usd_micros=0)
        if not paths:
            self._block(sid, "keyframe", f"layer {ent}: gpt-image returned nothing", status="failed")
        return [Path(p) for p in paths]

    def _external_keyframe(self, sid: str, shot: ShotSpec, cp: CompiledPrompt, dg: str) -> None:
        provider = self.ports.external_image
        if provider is None:
            self._block(sid, "keyframe", "route wants gpt-image but no external image provider is configured")
        paths = provider.generate(cp, self._new_dir(self._shot_dir(sid, "keyframe") / "gptimage"), transparent=False,
                                  max_usd_micros=0)
        if not paths:
            self._block(sid, "keyframe", "gpt-image returned nothing", status="failed")
        self._upd(sid, "keyframe", status="done", digest=dg, outputs=[str(p) for p in paths],
                  sha256=sha256_file(Path(paths[0])), backend="external_image", reason=None)

    # ------------------------------------------------------------------ qa
    def _step_qa(self, sid: str, shot: ShotSpec) -> None:
        kf = self._get(sid, "keyframe")
        if shot.keyframe.mode == "reuse":
            self._upd(sid, "qa", status="skipped", digest=kf.sha256, reason="approved plate reused")
            return
        if self._fresh(sid, "qa", kf.sha256 or ""):
            return
        if is_approved(self.store.review_dir, sid, kf.sha256):
            self._upd(sid, "qa", status="done", digest=kf.sha256, reason=None, data={"approved_sha256": kf.sha256})
            return
        self._block(sid, "qa", f"waiting for review: gflow-next review approve {sid} --run {self.config.run_id}",
                    status="waiting_review")

    # ------------------------------------------------------------------ video
    def _step_video(self, sid: str, shot: ShotSpec) -> StepState:
        kf = self._get(sid, "keyframe")
        route = route_video(shot, shot_features(shot, self.lib), self.registry, self.policy)
        if route.model_id is None:
            self._block(sid, "video", "no video route: " + "; ".join(route.warnings))
        duration = int(route.settings.duration_s or shot.duration)
        target = VIDEO_TARGET.get(route.model_id, "omni")
        cp = self.compile(target, preview_shot(shot, duration))
        prompt_file = self._write_prompt(sid, "video", cp)
        self._lint_gate(sid, "video", cp)
        dg = digest({"prompt": cp.input_digest, "keyframe": kf.sha256, "model": route.model_id,
                     "settings": route.settings.model_dump(mode="json")})
        fresh = self._fresh(sid, "video", dg)
        if fresh:
            return fresh
        st = self._get(sid, "video")
        if st.status == "unknown":
            self._reconcile(sid, "video", st)
            st = self._get(sid, "video")
            if st.status == "done":
                return st
            if st.status != "pending":
                raise StepStop("video outcome unknown")
        if st.status == "waiting_ui":
            if self._collect_ui(sid, "video", st):
                return self._get(sid, "video")
            raise StepStop("waiting for CU")
        self._upd(sid, "video", digest=dg, model_id=route.model_id,
                  data={"route": route.model_dump(mode="json"), "target": target, "duration": duration})
        settings = {"model": route.model_id, "duration_s": duration, "resolution": route.settings.resolution,
                    "aspect": route.settings.aspect, "mode": route.settings.mode}
        frame = self._i2v_frame(sid, Path(kf.outputs[0]))
        try:
            if route.backend == "computer_use":
                raise NeedsUi("route needs the Flow UI")
            receipt = self._port_submit(sid, "video", route, {
                "prompt": cp.text, "initial_frame": str(frame), "duration": duration,
                "out_dir": str(self._shot_dir(sid, "video") / "gflow"), "project_id": self.config.project_id,
            }, op="video")
            self._settle_receipt(sid, "video", receipt)
        except NeedsUi as exc:
            self._needs_ui(sid, "video", exc, files=[frame], prompt=prompt_file, settings=settings,
                           amount=route.estimated_cost.amount)
        return self._get(sid, "video")

    def _i2v_frame(self, sid: str, src: Path) -> Path:
        """The first frame Flow accepts: <= 1920x1080 and < 1 MB (Flow #719 refuses 2K NB3 keyframes).

        The approved original stays the keyframe of record; the derived JPEG is content-addressed."""
        from PIL import Image

        if src.stat().st_size < I2V_MAX_BYTES:
            with Image.open(src) as im:
                if im.width <= I2V_MAX_SIZE[0] and im.height <= I2V_MAX_SIZE[1]:
                    return src
        out = self._shot_dir(sid, "video") / f"i2v-{sha256_file(src)[:16]}.jpg"
        if out.is_file():
            return out
        with Image.open(src) as im:
            rgb = im.convert("RGB")
        rgb.thumbnail(I2V_MAX_SIZE, Image.Resampling.LANCZOS)
        data = b""
        for quality in (92, 85, 78, 70, 60, 50, 40):
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) < I2V_MAX_BYTES:
                break
        atomic_write_bytes(out, data)
        return out

    # ------------------------------------------------------------------ upscale
    def _step_upscale(self, sid: str, shot: ShotSpec, video: StepState) -> None:
        if not self.policy.upscale:
            self._upd(sid, "upscale", status="skipped", digest=video.sha256, reason=f"{self.config.tier} tier")
            return
        v_route = route_video(shot, shot_features(shot, self.lib), self.registry, self.policy)
        route = route_upscale(shot, v_route, self.registry, self.policy)
        dg = digest({"video": video.sha256, "scale": route.settings.resolution})
        if self._fresh(sid, "upscale", dg):
            return
        st = self._get(sid, "upscale")
        if st.status == "unknown":
            self._reconcile(sid, "upscale", st)
            status = self._get(sid, "upscale").status
            if status == "done":
                return
            if status != "pending":
                raise StepStop("upscale outcome unknown")
        if not video.media_ids:
            self._block(sid, "upscale", "the video take has no Flow media id to upscale")
        self._upd(sid, "upscale", digest=dg, model_id=route.model_id)
        receipt = self._port_submit(sid, "upscale", route, {
            "media_id": video.media_ids[0], "out_dir": str(self._shot_dir(sid, "upscale") / "gflow"),
            "project_id": self.config.project_id}, op="upscale")
        self._settle_receipt(sid, "upscale", receipt)

    # ------------------------------------------------------------------ register
    def _step_register(self, sid: str) -> None:
        state = self.store.load().shots[sid]
        products = {}
        for name in ("keyframe", "video", "upscale"):
            s = state.step(name)
            if s.outputs:
                products[name] = {"path": s.outputs[0], "sha256": s.sha256, "media_ids": s.media_ids,
                                  "backend": s.backend, "model_id": s.model_id, "credits": s.credits}
        dg = digest(products)
        if self._fresh(sid, "register", dg):
            return
        path = self.store.dir / "artifacts.json"
        with file_lock(self.store.dir / ".artifacts.lock"):
            data = read_json(path) if path.exists() else {"run_id": self.config.run_id,
                                                          "episode_id": self.episode.episode_id,
                                                          "tier": self.config.tier, "shots": {}}
            data["shots"][sid] = {**products, "final": (products.get("upscale") or products.get("video") or {}).get(
                "path"), "registered_at": now()}
            atomic_write_json(path, data)
        self._upd(sid, "register", status="done", digest=dg, outputs=[str(path)], reason=None)

    # ------------------------------------------------------------------ reuse keyframes from another run
    def _reuse_from(self, source: str) -> None:
        from .state import resolve_run_id

        src_id = resolve_run_id(self.root, source)
        if src_id == self.config.run_id:
            return
        src = RunStore(self.root, src_id)
        if not src.exists():
            raise ValueError(f"--reuse-from: run {src_id} has no state")
        src_state = src.load()
        approved: dict[str, str] = {}
        rejected = {(r.get("shot"), r.get("sha256")) for r in
                    (read_json(self.store.review_dir / "reject.json").get("rejected", [])
                     if (self.store.review_dir / "reject.json").exists() else [])}
        with self.store.edit() as state:
            for sid, sh in state.shots.items():
                other = src_state.shots.get(sid)
                kf = sh.step("keyframe")
                # only a keyframe this run never touched: a reset (review reject, inputs changed, reconcile)
                # leaves history, and a take that was rejected here is never brought back on resume
                if other is None or kf.status != "pending" or kf.history or kf.attempt:
                    continue
                okf = other.step("keyframe")
                if okf.status != "done" or not _files_exist(okf.outputs) or (sid, okf.sha256) in rejected:
                    continue
                if not (other.step("qa").status in ("done", "skipped") or
                        is_approved(src.review_dir, sid, okf.sha256)):
                    continue  # only approved keyframes (or approved plates) carry over
                dst_dir = self.store.shot_dir(sid) / "keyframe"
                dst_dir.mkdir(parents=True, exist_ok=True)
                dst = dst_dir / f"from-{src_id}{Path(okf.outputs[0]).suffix}"
                atomic_copy_file(Path(okf.outputs[0]), dst)
                sh.steps["keyframe"] = okf.model_copy(update={"outputs": [str(dst)], "history": [
                    *okf.history, {"at": now(), "event": "reused_from", "run": src_id}]})
                if other.step("qa").status != "skipped" and okf.sha256:
                    approved[sid] = okf.sha256
            state.events.append({"at": now(), "event": "reuse_from", "run": src_id, "shots": sorted(approved)})
        if approved:
            from .review import approve

            approve(self.store.review_dir, list(approved), dict(approved))


# --------------------------------------------------------------------------- summaries


def summarize(state: RunState, ledger: Mapping[str, int]) -> RunResult:
    shots: dict[str, str] = {}
    res = RunResult(run_id=state.run_id, status="done", shots=shots, ledger=dict(ledger))
    paused = pending = False
    for sid, sh in state.shots.items():
        shots[sid] = sh.status
        name = sh.holding_step()
        if name is None:
            continue
        st = sh.step(name)
        if st.status == "waiting_review":
            res.waiting_review.append(sid)
        elif st.status == "waiting_ui":
            res.waiting_ui.append(f"{sid}:{name}")
        elif st.status == "unknown":
            res.unknown.append(f"{sid}:{name}")
        elif st.status in ("blocked", "failed"):
            res.blocked[f"{sid}:{name}"] = f"{st.status}: {st.reason}"
        elif st.status == "paused":
            paused = True
        else:
            pending = True
    if paused:
        res.status = "paused"
    elif res.blocked or res.unknown:
        res.status = "blocked"
    elif res.waiting_review or res.waiting_ui:
        res.status = "waiting"
    elif pending:
        res.status = "incomplete"
    return res


def dry_run(root: Path, config: RunConfig, *, registry: Any = None) -> dict[str, Any]:
    """Validate, compile, lint, route and budget every selected shot; no port is touched, nothing is written."""
    runner = EpisodeRunner.__new__(EpisodeRunner)
    runner.root = Path(root).resolve()
    runner.config = config
    runner.episode = EpisodeSource.load(config.episode)
    runner.lib = CardLibrary.load(Path(config.library))
    runner.registry = registry or load_registry(config.registry)
    pol = RoutingPolicy.load(config.policy)
    runner.policy = replace(pol, quality=config.tier,
                            upscale=None if config.tier == "draft" else (pol.upscale or "1080p"))
    shots = {s.id: s for s in runner.lib.shots.get(runner.episode.episode_id, [])}
    runner.shots = {sid: shots[sid] for sid in config.shots}
    runner._compiler, runner._compile_lock = None, threading.Lock()
    validation = runner._validate_library()
    rows, total = [], 0
    for sid, shot in runner.shots.items():
        f = shot_features(shot, runner.lib)
        kf = route_keyframe(shot, f, runner.registry, runner.policy)
        v = route_video(shot, f, runner.registry, runner.policy)
        row: dict[str, Any] = {"shot": sid, "keyframe": shot.keyframe.mode if shot.keyframe.mode == "reuse" else
                               ("layered" if EpisodeRunner._layered(shot) else kf.model_id),
                               "video": v.model_id, "duration": v.settings.duration_s, "blocked": []}
        if validation.get(sid):
            row["blocked"] += validation[sid]
        if EpisodeRunner._layered(shot):
            plate = runner._layer_plate(shot)
            if plate is None:
                row["blocked"].append(f"layered keyframe needs the {shot.set_id}/{shot.setup} plate")
            for ent, nb3, _gpt in runner._layer_jobs(shot, plate):
                row["blocked"] += [f"keyframe layer {ent} {x.rule_id}" for x in (nb3.lint.errors() if nb3.lint else [])]
        elif shot.keyframe.mode != "reuse":
            target = "gptimage_keyframe" if (kf.model_id or "").startswith(KEYFRAME_EXTERNAL) else "nb3_keyframe"
            cp = runner.compile(target, shot)
            row["keyframe_lint"] = cp.lint.score if cp.lint else None
            row["blocked"] += [f"keyframe {x.rule_id}" for x in (cp.lint.errors() if cp.lint else [])]
        if v.model_id:
            cp = runner.compile(VIDEO_TARGET.get(v.model_id, "omni"),
                                preview_shot(shot, int(v.settings.duration_s or shot.duration)))
            row["video_lint"] = cp.lint.score if cp.lint else None
            row["blocked"] += [f"video {x.rule_id}" for x in (cp.lint.errors() if cp.lint else [])]
        else:
            row["blocked"].append("no video route")
        credits = v.estimated_cost.amount
        if runner.policy.upscale and v.model_id:
            credits += route_upscale(shot, v, runner.registry, runner.policy).estimated_cost.amount
        row["credits"] = credits
        if not row["blocked"]:
            row["within_cap"] = total + credits <= config.max_credits
            if row["within_cap"]:
                total += credits
        rows.append(row)
    return {"run_id": config.run_id, "tier": config.tier, "max_credits": config.max_credits,
            "credits_within_cap": total, "shots": rows}
