"""Run the episode steps serially with a budget, a Flow lane and a review gate."""

from __future__ import annotations

import io
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import Any

from ..assets.cards import load_library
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
from ..naming import TAKE, flow_character_name
from ..routing import (
    KEYFRAME_EXTERNAL,
    VIDEO_TARGET,
    RoutingPolicy,
    episode_video,
    load_registry,
    route_keyframe,
    route_upscale,
    route_video,
    shot_features,
    video_credits,
)
from .backends import NeedsUi, Ports, from_ego, from_mapping, wants_ui
from .lane import FlowLane, LanePaused, acquire_lane, looks_abnormal
from .ledger import BudgetExceeded, CreditLedger
from .locks import exclusive_or_fail
from .review import contact_sheet, legacy_approved
from .state import STEPS, RunConfig, RunState, RunStore, StepState, now
from .takes import approve, approved_take, is_rejected, publish_take, read_meta, reject

SCHEDULER_VERSION = "gflow-next-scheduler/0.1.0"
I2V_MAX_SIZE = (1920, 1080)  # Flow #719: 2K keyframes are refused as i2v first frames
I2V_MAX_BYTES = 1_000_000


class StepStop(Exception):
    """Stop this shot's pipeline here (the step state already says why)."""




def parse_shots(spec: str | None, available: list[str]) -> list[str]:
    """`s01-s05`, `s01,s03,s07-s09` or None (all) -> shot ids in library order."""
    if not available:
        raise ValueError("episode has no shots")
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




#: Ego refusals that mean Flow would charge (or did not show a price). They stop the shot: no fallback.
QUOTE_GUARD_CODES = frozenset({"quote_nonzero", "quote_unknown", "model_not_allowed", "credit_cap_exceeded"})


class EpisodeRunner:
    def __init__(self, root: Path, config: RunConfig, ports: Ports, *, lane: FlowLane | None = None,
                 registry: Any = None, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None, keyframe_resolution: str = "2K"):
        self.root = Path(root).resolve()
        self.config = config
        self.ports = ports
        self.store = RunStore(self.root, config.run_id)
        self.episode = EpisodeSource.load(config.episode)
        self.lib = load_library(Path(config.library), self.episode)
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
        lane_kw: dict[str, Any] = {"interval_s": config.submit_interval_s,
                                   "backoff_base_s": config.abnormal_cooldown_s}
        if clock:
            lane_kw["clock"] = clock
        if sleep:
            lane_kw["sleep"] = sleep
        self.lane = lane or acquire_lane(self.root, **lane_kw)
        self.keyframe_resolution = keyframe_resolution
        self._validation: dict[str, list[str]] | None = None

    @cached_property
    def queue(self):
        from ..adapters.computer_use import UiQueue

        return UiQueue(self.root, self.config.run_id, asset_root=self.root, lane=self.lane)

    @cached_property
    def compiler(self):
        from ..prompts.compiler import Compiler

        return Compiler(self.lib)

    def compile(self, target: str, shot: ShotSpec | None, **opts: Any) -> CompiledPrompt:
        from ..prompts.compiler import CompileOptions

        return self.compiler.compile(target, shot, CompileOptions(**opts), episode_id=self.episode.episode_id)

    def video_route(self, shot: ShotSpec):
        if self._uses_ego_video():
            count = self.config.draft_count if self.config.tier == "draft" else self.config.final_variants
            return episode_video(shot, self.registry, self.policy, count=count)
        return route_video(shot, shot_features(shot, self.lib), self.registry, self.policy)

    def _uses_ego_video(self) -> bool:
        return self.config.episode_workflow or self.ports.generation is None

    @cached_property
    def ledger(self) -> CreditLedger:
        return CreditLedger(self.store.dir / "ledger.json", cap=self.config.max_credits)

    def _upd(self, sid: str, step: str, **fields: Any) -> StepState:
        return self.store.update_step(sid, step, **fields)

    def _get(self, sid: str, step: str) -> StepState:
        return self.store.step(sid, step)

    def _block(self, sid: str, step: str, reason: str, status: str = "blocked") -> None:
        self._upd(sid, step, status=status, reason=reason)
        raise StepStop(reason)

    def _fresh(self, sid: str, step: str, dg: str) -> StepState | None:
        st = self._get(sid, step)
        rejected = step in {"keyframe", "video"} and any(
            is_rejected(self.episode.dir, sid, sha256_file(Path(p))) for p in st.outputs if Path(p).is_file()
        )
        if st.ok() and st.digest == dg and (not st.outputs or _files_exist(st.outputs)):
            if not rejected:
                return st
            options = [p for p in st.outputs if not is_rejected(self.episode.dir, sid, sha256_file(Path(p)))]
            if options:
                chosen = Path(options[0])
                mid = read_meta(chosen).get("flow_media_id")
                return self._upd(sid, step, outputs=options, sha256=sha256_file(chosen),
                                 media_ids=[mid] if mid else [])
        if st.ok():
            with self.store.edit() as state:
                s = state.shots[sid].step(step)
                s.reset("take rejected" if rejected else "inputs changed")
                if step == "keyframe" and rejected:
                    s.data.pop("layers", None)
        return None

    def _shot_dir(self, sid: str, step: str) -> Path:
        d = self.store.shot_dir(sid) / step
        d.mkdir(parents=True, exist_ok=True)
        return d

    def run(self) -> RunResult:
        """Drive the run. Exactly one process may drive a run id at a time (raises LockBusy otherwise)."""
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            return self._run()

    def _run(self) -> RunResult:
        if self.store.config_path.exists():
            previous = self.store.config()
            if (previous.episode, previous.tier, previous.project_id) != (
                self.config.episode, self.config.tier, self.config.project_id
            ):
                raise ValueError(f"run {self.config.run_id} already belongs to a different episode, tier or project")
        self.store.write_config(self.config)
        self.store.init(self.episode.episode_id, self.config.tier, list(self.shots))
        with self.store.edit() as st:
            st.status = "running"
            st.events.append({"at": now(), "event": "run", "version": SCHEDULER_VERSION})
        self._validation = self._validate_library()
        for sid in self.shots:
            self._pipeline(sid)
        return self.finish()

    def finish(self) -> RunResult:
        state = self.store.load()
        pending = {}
        for sid, sh in state.shots.items():
            qa = sh.steps.get("qa")
            if qa and qa.status == "waiting_review":
                kf = sh.steps["keyframe"]
                pending.update({f"{sid}/{Path(path).name}": {"path": path, "sha256": sha256_file(Path(path))}
                                for path in kf.outputs if Path(path).is_file()})
        sheet = contact_sheet(self.store.review_dir, pending)
        result = summarize(state, self.ledger.totals())
        result.contact_sheet = str(sheet) if sheet else None
        with self.store.edit() as st:
            st.status = result.status
        return result

    def _pipeline(self, sid: str) -> None:
        shot = self.shots[sid]
        try:
            self._recover_interrupted(sid)
            self._resume_submit(sid, "keyframe")
            self._step_validate(sid, shot)
            kf_route = route_keyframe(shot, shot_features(shot, self.lib), self.registry, self.policy)
            cp = self._keyframe_prompt(sid, shot, kf_route)
            self._upd(sid, "bind", status="skipped", reason="provider attaches references")
            self._step_keyframe(sid, shot, kf_route, cp)
            self._step_qa(sid, shot)
            v_out = self._step_video(sid, shot)
            self._step_upscale(sid, shot, v_out)
            self._upd(sid, "register", status="done")
        except StepStop:
            return
        except LanePaused as exc:
            st = self.store.load().shots[sid]
            name = next((n for n in STEPS if not st.step(n).ok()), "register")
            self._upd(sid, name, status="paused", reason=str(exc))
        except Exception as exc:  # noqa: BLE001 — one shot's failure never stops the others
            st = self.store.load().shots[sid]
            name = next((n for n in STEPS if not st.step(n).ok()), "register")
            self._upd(sid, name, status="failed", reason=f"{type(exc).__name__}: {exc}")

    def _recover_interrupted(self, sid: str) -> None:
        for step in ("keyframe", "video", "upscale", "fix", "video_edit"):
            st = self._get(sid, step)
            if st.ok() or not st.attempt_id or not st.checkpoint or st.status in ("unknown", "waiting_ui"):
                continue
            ck = Path(st.checkpoint)
            entry = self.ledger.entries().get(st.attempt_id, {})
            journal = read_json(ck) if ck.is_file() else {}
            abnormal = journal.get("phase") == "not_sent" and looks_abnormal(journal.get("receipt") or journal)
            if st.phase in ("sending", "unknown", "accepted") or (
                journal and entry.get("state") in ("reserved", "unknown")
            ):
                self._upd(sid, step, status="unknown", reason="interrupted submit; reconcile before retry",
                          data={**st.data, "abnormal_hold": st.data.get("abnormal_hold") or abnormal})
                if entry.get("state") == "reserved":
                    self.ledger.hold(st.attempt_id, "interrupted submit")
            elif not journal and entry.get("state") == "reserved":
                self._release_attempt(st.attempt_id, "interrupted before sending")
                self._reset(sid, step, "interrupted before sending")
        for step in ("fix", "video_edit"):
            st = self._get(sid, step)
            if st.status == "unknown":
                self._reconcile(sid, step, st)

    def _resume_submit(self, sid: str, step: str) -> None:
        st = self._get(sid, step)
        if st.status == "unknown":
            self._reconcile(sid, step, st)
            if self._get(sid, step).status == "unknown":
                raise StepStop(f"{step} outcome unknown")
        elif st.status == "waiting_ui" and not self._collect_ui(sid, step, st):
            raise StepStop("waiting for CU")

    def fix(self, sid: str, take: Path, object_name: str, color: str | None) -> Path:
        action = "recolor" if color else "remove"
        if not object_name or (color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("provide an object name and, for recolor, a #RRGGBB color")
        ego, project = self.ports.nb3, self.config.project_id
        if not ego or not project:
            raise ValueError("configure a Flow project for Ego object edits")
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            if not self.store.exists():
                raise ValueError("run draft first")
            meta = read_meta(take)
            self._recover_interrupted(sid)
            if self._get(sid, "fix").status == "unknown":
                raise ValueError(f"{sid}: previous fix requires reconciliation")
            self._upd(sid, "fix", digest=meta.get("input_digest"))
            receipt = self._ego_action(
                sid, "fix", ".jpg",
                lambda out, ck: ego.nb3_edit(project, meta.get("flow_media_id") or take,
                                             object_name, action, out, color=color, checkpoint=ck),
                prompt_digest=digest([action, object_name, color]), source_take=take.name,
            )
            try:
                return self._settle_receipt(sid, "fix", receipt)[0]
            except NeedsUi as exc:
                raise ValueError(str(exc)) from exc

    def fix_keyframe(self, sid: str, take: Path, prompt: str) -> Path:
        ego, project = self.ports.nb3, self.config.project_id
        if not ego or not project or not prompt.strip():
            raise ValueError("A Flow project and an image fix instruction are required.")
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            self._recover_interrupted(sid)
            self._resume_submit(sid, "fix")
            meta = read_meta(take)
            self._upd(sid, "fix", digest=meta.get("input_digest"))
            receipt = self._ego_action(sid, "fix", ".jpg", lambda out, ck: ego.nb3_generate(
                project, prompt, out, resolution="2K", thinking="high", count=1, image_refs=[take], checkpoint=ck),
                prompt_digest=digest(prompt), source_take=take.name)
            return self._settle_receipt(sid, "fix", receipt)[0]

    def fix_video(self, sid: str, take: Path, prompt: str) -> Path:
        ego, project = self.ports.nb3, self.config.project_id
        if not ego or not project or not prompt.strip() or self.config.tier != "final" or sid not in self.shots:
            raise ValueError("A final run, Flow project and video edit instruction are required.")
        meta = read_meta(take)
        media = meta.get("flow_media_id")
        if not media or meta.get("flow_project_id", project) != project:
            raise ValueError("The source take needs a media ID in this Flow project.")
        duration = int(meta.get("duration_s") or self.shots[sid].duration)
        model_id = "flow_omni_1_2_flash"
        amount = video_credits(self.registry.models[model_id], duration, "720p")
        if amount is None:
            raise ValueError("The registry does not have an Omni edit price.")
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            self._recover_interrupted(sid)
            self._resume_submit(sid, "video_edit")
            self._upd(sid, "video_edit", digest=digest([sha256_file(take), prompt]), model_id=model_id,
                      data={"keyframe_sha256": meta.get("keyframe_sha256"), "duration_s": duration})
            receipt = self._ego_action(sid, "video_edit", ".mp4", lambda out, ck: ego.video_transform(
                project, media, prompt, out, source_duration=duration, max_credits=amount, checkpoint=ck,
                history_parent=meta.get("history_parent"), history_key=meta.get("history_key")),
                model=model_id, prompt_digest=digest(prompt), source_take=take.name, amount=amount)
            return self._settle_receipt(sid, "video_edit", receipt)[0]

    def retake(self, sid: str, stage: str, source: Path, note: str | None) -> RunResult:
        step = "keyframe" if stage == "kf" else "video"
        with exclusive_or_fail(self.store.dir / ".run.lock", f"run {self.config.run_id}"):
            if sid not in self.shots or sid not in self.store.load().shots:
                raise ValueError(f"{sid}: no matching shot in run {self.config.run_id}")
            self._recover_interrupted(sid)
            self._resume_submit(sid, step)
            reject(self.episode.dir, sid, source, note, stage)
            self._reset(sid, step, "QA requested a retake")
            if step == "keyframe":
                self._upd(sid, step, data={"force_retake": True})
            self._validation = self._validate_library()
            self._pipeline(sid)
            return self.finish()

    def upscale_approved(self, sid: str, take: Path) -> Path | None:
        """Use the final run's cap and lock; the caller holds the run lock."""
        if self.config.tier != "final" or sid not in self.shots:
            return None
        self._recover_interrupted(sid)
        source = self._get(sid, "video")
        if not source.outputs or not self._take_belongs_to_run(sid, take, source):
            return None
        self._step_upscale(sid, self.shots[sid], source)
        self._upd(sid, "register", status="done")
        self.finish()
        outputs = self._get(sid, "upscale").outputs
        return Path(outputs[0]) if outputs else None

    def _take_belongs_to_run(self, sid: str, take: Path, video: StepState) -> bool:
        return read_meta(take).get("run_id") == self.config.run_id or any(
            str(take) in output_paths for output_paths in (video.outputs, self._get(sid, "video_edit").outputs)
        )

    def reconcile_manually(self, sid: str, step: str, artifacts: Path | list[Path] | None,
                           credits: int | None, media: list[str]) -> None:
        st = self._get(sid, step)
        if st.status != "unknown":
            raise ValueError(f"{sid}:{step} is {st.status}, not unknown")
        key = st.attempt_id or ""
        entry = self.ledger.entries().get(key, {})
        if isinstance(artifacts, Path):
            artifacts = [artifacts]
        if not artifacts:
            self._clear_ego_pending(st)
            self._reset_not_sent(sid, step, key, "manual reconcile: not sent")
        else:
            amount = credits if credits is not None else int(entry.get("amount") or 0)
            self._accept(sid, step, list(artifacts), media or st.media_ids, amount, key,
                         estimated=credits is None, recovered=st)

    def _clear_ego_pending(self, st: StepState) -> None:
        if st.backend == "ego_ui" and st.checkpoint and hasattr(self.ports.nb3, "clear_pending"):
            self.ports.nb3.clear_pending(self.config.project_id, Path(st.checkpoint))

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

    def _step_keyframe(self, sid: str, shot: ShotSpec, route, cp: CompiledPrompt | None) -> None:
        if shot.keyframe.mode == "reuse":
            src = (self.episode.dir / shot.keyframe.image) if shot.keyframe.image else None
            if src is None or not src.is_file():
                self._block(sid, "keyframe", f"reuse image missing: {shot.keyframe.image}")
            sha = sha256_file(src)
            dg = digest({"reuse": sha})
            if is_rejected(self.episode.dir, sid, sha):
                self._block(sid, "keyframe", "the reuse plate was rejected; select a new source image")
            if self._adopt_approved(sid, dg) or self._fresh(sid, "keyframe", dg):
                return
            self._upd(sid, "keyframe", digest=dg, model_id="local")
            dst = self._publish(sid, "keyframe", [src], stage="bg")[0]
            self._upd(sid, "keyframe", status="done", digest=dg, outputs=[str(dst)], sha256=sha, backend="local",
                      reason=None, data={"source": str(src)})
            return
        if self._layered(shot):
            self._layered_keyframe(sid, shot)
            return
        assert cp is not None
        dg = digest({"prompt": cp.input_digest, "model": route.model_id, "refs": [r.sha256 for r in cp.refs]})
        st = self._get(sid, "keyframe")
        approval = approved_take(self.episode.dir, sid)
        force_retake = st.data.get("force_retake") and (
            not approval or (str(approval[0]) not in st.outputs and read_meta(approval[0]).get("source_take") is None)
        )
        if (not force_retake and self._adopt_approved(sid, dg)) or self._fresh(sid, "keyframe", dg):
            return
        if self.config.episode_workflow and self.config.tier == "final" and not (self.config.skip_draft or force_retake):
            self._block(sid, "keyframe", "approve a keyframe or run final --skip-draft", status="waiting_review")
        self._upd(sid, "keyframe", digest=dg, model_id=route.model_id,
                  data={"prompt_digest": cp.input_digest, "force_retake": force_retake})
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
        allow_upstream = not self.config.episode_workflow or self.config.upstream_fallback or kb == "upstream"
        if allow_upstream and kb in ("auto", "upstream") and self.ports.generation is not None:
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
                code = receipt.error.code if receipt.error else None
                if receipt.phase == SubmitPhase.NOT_SENT and code in QUOTE_GUARD_CODES:
                    # REVIEW2 F1: Flow wants credits (or hid the price). Never route around the 0-credit gate
                    # through gflow image (no --max-credits) or another provider; a human decides.
                    self._upd(sid, step, data={**self._get(sid, step).data, "layer_inflight": None})
                    self._block(sid, step, f"Flow quote guard ({code}): "
                                f"{receipt.error.message if receipt.error else ''}; not retried elsewhere")
            else:
                receipt = self._port_submit(sid, step, route, {
                    "prompt": cp.text, "refs": [str(p) for p in self._ref_paths(cp)],
                    "out_dir": str(self._shot_dir(sid, step) / "gflow"), "project_id": self.config.project_id,
                    **({"count": 2, "thinking_level": "high"} if self.config.episode_workflow else {}),
                }, op="image", layer=layer)
            last = receipt
            if (receipt.phase == SubmitPhase.NOT_SENT and not wants_ui(receipt)
                    and (not receipt.error or receipt.error.code != "pending_submission")
                    and not looks_abnormal(receipt.model_dump(mode="json"))):
                continue  # safe to try the next backend (never after an unusual-activity signal)
            break
        assert last is not None
        if (layer is not None and last.phase == SubmitPhase.NOT_SENT and not wants_ui(last)
                and (not last.error or last.error.code != "pending_submission")  # L1: a gate, not a refusal
                and not looks_abnormal(last.model_dump(mode="json"))):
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

    def _ego_refs(self, cp: CompiledPrompt, *, cap: int, bind_characters: bool = True) -> tuple[list, list, str]:
        characters = {}
        images = []
        prompt = cp.text
        omitted = []
        for ref in cp.refs:
            cid = ref.source.removeprefix("character:") if ref.source.startswith("character:") else ""
            card = self.lib.characters.get(cid) if bind_characters else None
            binding = card.flow_binding if card else None
            if binding and binding.project_id == self.config.project_id and binding.entity_id:
                name = binding.name or (flow_character_name(card.name, card.name_zh, cid) if self.lib.series else card.name)
                characters.setdefault(cid, {"id": binding.entity_id, "name": name})
                omitted.append((ref.n, characters[cid]["name"]))
            elif ref.path:
                images.append((ref.n, self.episode.dir / ref.path))
        keep = images[:max(0, cap - len(characters))]
        if len(characters) > cap:
            raise ValueError(f"{len(characters)} Flow characters exceed the reference limit ({cap})")
        if omitted or len(images) != len(keep):
            labels = dict(omitted)
            labels.update({n: f"Image {i}" for i, (n, _) in enumerate(keep, 1)})
            prompt = re.sub(r"\bImage (\d+)\b", lambda m: labels.get(int(m[1]), "the described subject"), prompt)
        return list(characters.values()), [path for _, path in keep], prompt

    def _ego_submit(self, sid: str, step: str, cp: CompiledPrompt, *, transparent: bool,
                    layer: str | None) -> SubmitReceipt:
        options = {"aspect": "16:9", "resolution": self.keyframe_resolution, "transparent": transparent}
        prompt = cp.text
        if self.config.episode_workflow:
            chars, images, prompt = self._ego_refs(cp, cap=14, bind_characters=not transparent)
            options.update(thinking="high", count=1 if transparent else 2, character_refs=chars, image_refs=images)
        else:
            options["image_refs"] = self._ref_paths(cp)
        return self._ego_action(
            sid, step, ".png" if transparent or not self.config.episode_workflow else ".jpg",
            lambda out, ck: self.ports.nb3.nb3_generate(
                self.config.project_id, prompt, out, checkpoint=ck, **options),
            layer=layer, prompt_digest=cp.input_digest,
        )

    def _ego_action(self, sid: str, step: str, suffix: str, call: Callable, *,
                    model: str = "flow_nano_banana_3", layer: str | None = None,
                    prompt_digest: str | None = None, source_take: str | None = None,
                    amount: int = 0) -> SubmitReceipt:
        attempt_id, n = self._attempt(sid, step, layer)
        out_dir = self._shot_dir(sid, step)
        output = out_dir / f"{attempt_id}{suffix}"
        checkpoint = out_dir / f"{attempt_id}.flow.json"
        job_id = f"{sid}-{step}"
        data = {**self._get(sid, step).data, "abnormal_hold": None, "provider_output": str(output),
                "source_take": source_take, "prompt_digest": prompt_digest}
        if layer:
            data["layer_inflight"] = {"entity": layer, "digest": prompt_digest}
        self._check_paused()
        self._upd(sid, step, attempt=n, attempt_id=attempt_id, checkpoint=str(checkpoint), backend="ego_ui",
                  phase=SubmitPhase.NOT_SENT.value, status="pending", model_id=model, data=data)
        try:
            self.ledger.reserve(attempt_id, job_id, amount)
        except BudgetExceeded as exc:
            self._block(sid, step, f"budget: {exc}")
        with self._submit_slot(job_id, attempt_id):
            try:
                raw = call(output, checkpoint)
            except ValueError as exc:
                raw = {"status": "error", "code": type(exc).__name__, "message": str(exc),
                       "phase": "unknown" if checkpoint.exists() else "not_sent"}
            except Exception as exc:  # noqa: BLE001 — an unexpected transport failure is uncertain
                raw = {"status": "error", "code": type(exc).__name__, "message": str(exc), "phase": "unknown"}
            receipt = from_ego(job_id, attempt_id, raw, output, op="video" if suffix == ".mp4" else "image",
                               model=model, expected=amount)
            self._report_lane(receipt)
        return self._record_receipt(sid, step, receipt, checkpoint)

    def _report_lane(self, receipt: SubmitReceipt) -> None:
        """Feed the lane's unusual-activity streak. Only a submit Flow actually received may end a streak:
        a local refusal (pending journal, quote guard) says nothing about Flow's risk control (L1 sh070)."""
        abnormal = looks_abnormal(receipt.model_dump(mode="json"))
        if abnormal or receipt.phase != SubmitPhase.NOT_SENT:
            self.lane.report(abnormal)

    def _record_receipt(self, sid: str, step: str, receipt: SubmitReceipt, checkpoint: Path) -> SubmitReceipt:
        abnormal = looks_abnormal(receipt.model_dump(mode="json"))
        if receipt.phase == SubmitPhase.NOT_SENT and abnormal and checkpoint.exists():
            receipt = receipt.model_copy(update={
                "phase": SubmitPhase.UNKNOWN, "charged": "maybe", "next_action": "reconcile",
            })
            self._upd(sid, step, data={**self._get(sid, step).data, "abnormal_hold": True})
        self._upd(sid, step, receipt=receipt.model_dump(mode="json"), phase=receipt.phase.value)
        if receipt.phase == SubmitPhase.NOT_SENT:
            self.ledger.release(receipt.attempt_id, receipt.error.code if receipt.error else "not_sent")
        return receipt

    def _port_submit(self, sid: str, step: str, route, inputs: dict[str, Any], *, op: str,
                     layer: str | None = None, quoted: int | None = None) -> SubmitReceipt:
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
        if quoted is not None:
            prepared = {**prepared, "expected_credits": quoted}
        quote = quoted if quoted is not None else port.quote(prepared)
        amount = int(quote if quote is not None else route.estimated_cost.amount)
        if self.config.tier == "draft":
            # REVIEW2 F1: every draft gflow call carries --max-credits 0; ops without the flag are refused.
            prepared, amount = {**prepared, "require_max_credits": True}, 0
        attempt_id, n = self._attempt(sid, step, layer)
        checkpoint = self._shot_dir(sid, step) / f"{attempt_id}.checkpoint.json"
        self._check_paused()
        self._upd(sid, step, attempt=n, attempt_id=attempt_id, checkpoint=str(checkpoint),
                  backend=port.name, model_id=route.model_id, phase=SubmitPhase.NOT_SENT.value,
                  status="pending", data={**self._get(sid, step).data, "quoted": quote, "reserved": amount,
                                          "abnormal_hold": None})
        try:
            self.ledger.reserve(attempt_id, job_id, amount)
        except BudgetExceeded as exc:
            self._block(sid, step, f"budget: {exc}")
        with self._submit_slot(job_id, attempt_id):
            try:
                raw = port.submit(prepared, max_credits=amount, checkpoint=checkpoint, attempt_id=attempt_id)
            except Exception as exc:  # noqa: BLE001 — the checkpoint decides not_sent vs unknown
                sent = checkpoint.exists() and read_json(checkpoint).get("phase") not in ("not_sent", None)
                raw = {"phase": "unknown" if sent else "not_sent", "charged": "maybe" if sent else "no",
                       "error": {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)},
                       "next_action": "reconcile" if sent else "fix_input"}
            receipt = from_mapping(job_id, attempt_id, raw, backend="upstream", op=op)
            if receipt.attempt_id != attempt_id:
                receipt = receipt.model_copy(update={"attempt_id": attempt_id})
            self._report_lane(receipt)  # inside the lane, before anyone else can submit
        return self._record_receipt(sid, step, receipt, checkpoint)

    def _check_paused(self) -> None:
        if self.lane.paused:
            raise LanePaused("Flow lane is paused; run `gflow-next x resume <run>` after checking the account")

    def _settle_receipt(self, sid: str, step: str, receipt: SubmitReceipt, *, layer: str | None = None,
                        recovered: StepState | None = None) -> list[Path]:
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
                        status="blocked" if code in {"quote_unknown", "quote_nonzero", "quote_mismatch", "credit_cap"}
                        else "failed")
        prior_task = self._get(sid, step).ui_task_id
        if receipt.phase in (SubmitPhase.UNKNOWN, SubmitPhase.SENDING):
            task = self.ledger.hold(key, receipt.error.code if receipt.error else "unknown")
            ui_task = self._publish_reconcile(sid, step, receipt)
            self._upd(sid, step, status="unknown", phase=SubmitPhase.UNKNOWN.value, reconcile_task=str(task),
                      ui_task_id=ui_task or prior_task,
                      reason="submit outcome unknown: budget held, reconcile before any retry")
            raise StepStop("unknown")
        entry = self.ledger.entries().get(key, {})
        charged = receipt.quoted_credits if receipt.quoted_credits is not None else int(entry.get("amount") or 0)
        outputs = [Path(p) for p in receipt.outputs]
        if receipt.backend == "upstream" and self.ports.generation is not None:
            try:
                outputs = self.ports.generation.fetch(receipt.model_dump(mode="json"),
                                                      self._shot_dir(sid, step) / receipt.attempt_id)
            except Exception as exc:  # noqa: BLE001 — accepted but unfetched -> reconcile
                outputs = []
                receipt.warnings.append(f"fetch: {exc}")
        if not outputs or not all(p.is_file() for p in outputs):
            task_file = None
            if entry.get("state") in ("reserved", "unknown"):
                task_file = str(self.ledger.hold(key, "accepted without artifact"))
            task = self._publish_reconcile(sid, step, receipt)
            self._upd(sid, step, status="unknown", phase=SubmitPhase.ACCEPTED.value, ui_task_id=task or prior_task,
                      media_ids=receipt.media_ids, reconcile_task=task_file or self._get(sid, step).reconcile_task,
                      reason="accepted but the artifact is not on disk: reconcile/fetch it")
            raise StepStop("accepted without artifact")
        return self._accept(sid, step, outputs, receipt.media_ids, charged, key, layer=layer,
                            estimated=receipt.charged != "yes" or receipt.quoted_credits is None,
                            recovered=recovered)

    def _accept(self, sid: str, step: str, paths: list[Path], media: list[str], amount: int, key: str, *,
                estimated: bool, layer: str | None = None, recovered: StepState | None = None) -> list[Path]:
        pending_layer = (recovered.data.get("layer_inflight") or {}) if recovered else {}
        layer = layer or pending_layer.get("entity")
        named = self._publish(sid, step, paths, media=media, credits=amount, layer=layer)
        if self.ledger.entries().get(key, {}).get("state") in ("reserved", "unknown"):
            self.ledger.settle(key, amount, estimated=estimated)
        if recovered:
            self._clear_ego_pending(recovered)
        if pending_layer:
            self._layer_recovered(sid, pending_layer, named[0], recovered.backend or "manual")
        elif layer is None:
            self._upd(sid, step, status="done", phase="completed", outputs=[str(p) for p in named],
                      sha256=sha256_file(named[0]), media_ids=media, credits=amount, reason=None)
        return named

    def _publish(self, sid: str, step: str, outputs: list[Path], *, media: list[str] = (),
                 credits: int = 0, layer: str | None = None, stage: str | None = None) -> list[Path]:
        st = self._get(sid, step)
        stage = stage or ("ly" if layer else {"keyframe": "kf", "video": "vd" if self.config.tier == "draft" else "vf",
                                              "fix": "fix", "upscale": "up", "video_edit": "vf"}[step])
        raw = (st.receipt or {}).get("raw") or {}
        return [
            publish_take(self.episode.dir, self.episode.episode_id, sid, stage, path, entity=layer, meta={
                "job_id": f"{sid}-{step}", "attempt_id": st.attempt_id, "input_digest": st.digest,
                "prompt_digest": st.data.get("prompt_digest") or st.digest, "model": st.model_id,
                "flow_media_id": media[i] if i < len(media) else None, "credits": credits // len(outputs),
                "batch_credits": credits, "history_parent": raw.get("history_parent"),
                "history_key": raw.get("history_key"),
                "source_take": st.data.get("source_take"), "keyframe_sha256": st.data.get("keyframe_sha256"),
                "source_sha256": st.data.get("source_sha256"), "duration_s": st.data.get("duration_s"),
                "flow_project_id": self.config.project_id, "run_id": self.config.run_id,
            })
            for i, path in enumerate(outputs)
        ]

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
        result = self.queue.collect(st.ui_task_id) if st.ui_task_id else None
        if result is None:
            return False
        key = st.attempt_id or st.ui_task_id
        entry = self.ledger.entries().get(key, {})
        if result.status == "completed" and result.artifacts:
            paths = [self.root / artifact.relative_path for artifact in result.artifacts]
            charged = result.quote_credits if result.quote_credits is not None else int(entry.get("amount") or 0)
            media = [effect.remote_id for effect in result.effects if effect.remote_id] or st.media_ids
            self._accept(sid, step, paths, media, charged, key, recovered=st,
                         estimated=result.charge_state != "confirmed" or result.quote_credits is None)
            return True
        if st.status == "waiting_ui":
            if result.status == "failed_safe":
                self._release_attempt(key, "CU failed safely")
                self._upd(sid, step, status="failed", reason="; ".join(result.observations))
            elif result.phase == "unknown" and entry.get("state") == "reserved":
                self.ledger.hold(key, "CU reported unknown")
                self._upd(sid, step, status="unknown", reason="CU outcome unknown")
        return False

    def _reconcile(self, sid: str, step: str, st: StepState) -> None:
        """Resolve a journaled attempt from local evidence."""
        if self._collect_ui(sid, step, st) or st.data.get("abnormal_hold") or not st.checkpoint:
            return
        ck = Path(st.checkpoint)
        if not ck.is_file():
            return
        key = st.attempt_id or ""
        job = f"{sid}-{step}"
        raw = read_json(ck)
        if st.backend == "ego_ui":
            phase = raw.get("phase")
            output = Path(st.data.get("provider_output") or ck.with_name(ck.name.removesuffix(".flow.json") + ".png"))
            if phase == "completed":
                amount = self.ledger.entries().get(key, {}).get("amount", 0)
                receipt = from_ego(job, key, raw, output, op="video" if output.suffix == ".mp4" else "image",
                                   model=st.model_id or "flow_nano_banana_3", expected=amount)
                self._settle_receipt(sid, step, receipt, recovered=st)
        elif self.ports.generation is not None:
            phase = self.ports.generation.reconcile(ck)
            if phase in (SubmitPhase.ACCEPTED, SubmitPhase.COMPLETED):
                data = raw.get("receipt") or st.receipt or {}
                receipt = from_mapping(job, key, {**data, "phase": SubmitPhase.ACCEPTED.value})
                self._settle_receipt(sid, step, receipt, recovered=st)
        else:
            return
        if phase == "not_sent":
            self._reset_not_sent(sid, step, key, "reconciled: not sent")

    def _reset_not_sent(self, sid: str, step: str, key: str, reason: str) -> None:
        self._release_attempt(key, reason)
        self._reset(sid, step, reason)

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

    def _release_attempt(self, key: str, reason: str) -> None:
        if self.ledger.entries().get(key, {}).get("state") in ("reserved", "unknown"):
            self.ledger.release(key, reason)

    def _reset(self, sid: str, step: str, why: str) -> None:
        with self.store.edit() as state:
            state.shots[sid].step(step).reset(why)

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
        scene = self.lib.sets.get(shot.set_id)
        setup = scene.setups.get(shot.setup) if scene else None
        in_plate = set(setup.visible_fixed_props) if setup and plate is not None else set()
        for p in shot.props_in_frame:
            if p.id in in_plate:
                continue  # the plate already draws this fixed prop; a layer would duplicate it (L1: two red pails)
            nb3 = self.compile("nb3_layer_prop", shot, entity=f"prop:{p.id}", state=p.state)
            gpt = self.compile("gptimage_layer", shot, entity=f"prop:{p.id}", state=p.state, **style)
            jobs.append((f"prop:{p.id}", nb3, gpt))
        return jobs

    def _library_alpha(self, ent: str) -> Path | None:
        """An approved transparent PNG on a prop card stands in for a freshly generated layer (no Flow submit)."""
        from PIL import Image

        kind, _, card_id = ent.partition(":")
        card = self.lib.props.get(card_id) if kind == "prop" else None
        for ref in card.refs if card else []:
            path = self.lib.resolve_ref("prop", card_id, ref)
            if not (ref.approved and path and path.suffix.lower() == ".png" and path.is_file()):
                continue
            if ref.sha256 and sha256_file(path) != ref.sha256:
                continue
            with Image.open(path) as image:
                if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] < 255:
                    return path
        return None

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
        if self._adopt_approved(sid, dg) or self._fresh(sid, "keyframe", dg):
            return
        if self.config.episode_workflow and self.config.tier == "final":
            self._block(sid, "keyframe", "approve a matching draft composite first", status="waiting_review")
        self._upd(sid, "keyframe", digest=dg, model_id="flow_nano_banana_3")
        layers_done: dict[str, Any] = dict(self._get(sid, "keyframe").data.get("layers") or {})
        for ent, nb3, gpt in jobs:
            done = layers_done.get(ent)
            if done and done.get("digest") in (nb3.input_digest, gpt.input_digest) and Path(done["path"]).is_file():
                continue
            if library_layer := self._library_alpha(ent):
                sha = sha256_file(library_layer)
                layers_done[ent] = {"path": str(library_layer), "sha256": sha, "digest": nb3.input_digest,
                                    "backend": "library"}
                self._upd(sid, "keyframe", data={**self._get(sid, "keyframe").data, "layers": layers_done})
                continue
            paths = self._generate_still(sid, "keyframe", nb3, None, transparent=True, layer=ent)
            backend, layer_digest = "ego_ui", nb3.input_digest
            if not paths:
                paths, backend, layer_digest = self._external_layer(sid, gpt, ent), "codex_gptimage", gpt.input_digest
            layers_done[ent] = {"path": str(paths[0]), "sha256": sha256_file(paths[0]), "digest": layer_digest,
                                "backend": backend}
            self._upd(sid, "keyframe", data={**self._get(sid, "keyframe").data, "layers": layers_done,
                                             "layer_inflight": None})
        pixels = digest([dg, *(layer["sha256"] for layer in layers_done.values())])
        out = self._shot_dir(sid, "keyframe") / f"composite-{pixels[:12]}.png"
        if not out.exists():
            compose_to_png(plate, [Layer(Path(layers_done[lay.entity]["path"]), lay.x, lay.y, lay.scale)
                                   for lay in layout], out)
        st = self._get(sid, "keyframe")
        sources = [plate.name, *(Path(layers_done[lay.entity]["path"]).name for lay in layout)]
        self._upd(sid, "keyframe", model_id="local_composite", data={**st.data, "source_take": sources})
        out = self._publish(sid, "keyframe", [out], stage="cmp")[0]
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
        return self._publish(sid, "keyframe", [Path(p) for p in paths], layer=ent)

    def _external_keyframe(self, sid: str, shot: ShotSpec, cp: CompiledPrompt, dg: str) -> None:
        provider = self.ports.external_image
        if provider is None:
            self._block(sid, "keyframe", "route wants gpt-image but no external image provider is configured")
        paths = provider.generate(cp, self._new_dir(self._shot_dir(sid, "keyframe") / "gptimage"), transparent=False,
                                  max_usd_micros=0)
        if not paths:
            self._block(sid, "keyframe", "gpt-image returned nothing", status="failed")
        paths = self._publish(sid, "keyframe", [Path(p) for p in paths])
        self._upd(sid, "keyframe", status="done", digest=dg, outputs=[str(p) for p in paths],
                  sha256=sha256_file(Path(paths[0])), backend="external_image", reason=None)

    def _adopt_approved(self, sid: str, dg: str) -> bool:
        st = self._get(sid, "keyframe")
        hit = approved_take(self.episode.dir, sid)
        if not hit or st.status in ("unknown", "waiting_ui"):
            return False
        path, sha = hit
        meta = read_meta(path)
        if meta.get("input_digest") != dg:
            return False
        if st.sha256 != sha:
            media = meta.get("flow_media_id")
            self._upd(sid, "keyframe", status="done", digest=dg, sha256=sha,
                      outputs=list(dict.fromkeys([str(path), *st.outputs])),
                      model_id=meta.get("model"), media_ids=[media] if media else [], reason=None)
        return True

    def _step_qa(self, sid: str, shot: ShotSpec) -> None:
        kf = self._get(sid, "keyframe")
        if is_rejected(self.episode.dir, sid, kf.sha256):
            self._block(sid, "qa", "choose a different keyframe take", status="waiting_review")
        hit = approved_take(self.episode.dir, sid)
        plate = shot.keyframe.mode == "reuse"
        if plate or (hit and hit[1] == kf.sha256) or (
            not self.config.episode_workflow and legacy_approved(self.store.review_dir, sid, kf.sha256)
        ):
            if plate and (not hit or hit[1] != kf.sha256):
                approve(self.episode.dir, sid, Path(kf.outputs[0]))
            self._upd(sid, "qa", status="skipped" if plate else "done", digest=kf.sha256, reason=None)
            return
        if self.config.preview_unapproved and self.config.tier == "draft" and kf.outputs:
            self._upd(sid, "qa", status="skipped", digest=kf.sha256,
                      reason=f"preview of unapproved {Path(kf.outputs[0]).name}")
            return
        self._block(sid, "qa", f"waiting for review: gflow-next review approve {sid}", status="waiting_review")

    def _step_video(self, sid: str, shot: ShotSpec) -> StepState:
        self._resume_submit(sid, "video")
        kf = self._get(sid, "keyframe")
        route = self.video_route(shot)
        if route.model_id is None:
            self._block(sid, "video", "no video route: " + "; ".join(route.warnings))
        duration = int(route.settings.duration_s or shot.duration)
        target = VIDEO_TARGET.get(route.model_id, "omni")
        cp = self._video_prompt(shot, route, target)
        prompt_file = self._write_prompt(sid, "video", cp)
        self._lint_gate(sid, "video", cp)
        end = self._end_frame(shot)
        if end and not end.is_file():
            self._block(sid, "video", f"end frame missing: {shot.video.end_frame}")
        dg = digest({"prompt": cp.input_digest, "keyframe": kf.sha256, "model": route.model_id,
                     "end_frame": sha256_file(end) if end else None,
                     "settings": route.settings.model_dump(mode="json")})
        fresh = self._fresh(sid, "video", dg)
        if fresh:
            return fresh
        self._upd(sid, "video", digest=dg, model_id=route.model_id,
                  data={"keyframe_sha256": kf.sha256, "source_take": Path(kf.outputs[0]).name,
                        "prompt_digest": cp.input_digest, "duration_s": duration})
        settings = {"model": route.model_id, "duration_s": duration, "resolution": route.settings.resolution,
                    "aspect": route.settings.aspect, "mode": route.settings.mode}
        frame = self._i2v_frame(sid, Path(kf.outputs[0]))
        tail = self._i2v_frame(sid, end) if end else None
        inputs = {"prompt": cp.text, "initial_frame": str(frame), "end_frame": str(tail) if tail else None,
                  "duration": duration, "out_dir": str(self._shot_dir(sid, "video") / "gflow"),
                  "project_id": self.config.project_id}
        if self._uses_ego_video():
            try:
                receipt = self._episode_video_submit(sid, cp, route, frame, tail)
                self._settle_receipt(sid, "video", receipt)
            except NeedsUi as exc:
                self._block(sid, "video", str(exc))
        else:
            try:
                if route.backend == "computer_use":
                    raise NeedsUi("route needs the Flow UI")
                self._settle_receipt(sid, "video", self._port_submit(sid, "video", route, inputs, op="video"))
            except NeedsUi as exc:
                self._needs_ui(sid, "video", exc, files=[frame, *([tail] if tail else [])], prompt=prompt_file,
                               settings=settings, amount=route.estimated_cost.amount)
        return self._get(sid, "video")

    def _video_prompt(self, shot: ShotSpec, route, target: str) -> CompiledPrompt:
        preview = preview_shot(shot, int(route.settings.duration_s or shot.duration))
        if self._uses_ego_video():
            preview = preview.model_copy(update={"video": preview.video.model_copy(
                update={"mode": route.settings.mode})})
        return self.compile(target, preview)

    def _end_frame(self, shot: ShotSpec) -> Path | None:
        return self.episode.dir / shot.video.end_frame if shot.video.end_frame else None

    def _episode_video_submit(self, sid: str, cp: CompiledPrompt, route, frame: Path,
                              tail: Path | None) -> SubmitReceipt:
        ego, project = self.ports.nb3, self.config.project_id
        if ego is None or project is None:
            self._block(sid, "video", "configure a Flow project for Ego video")
        draft = self.config.tier == "draft"
        amount = int(route.estimated_cost.amount)
        options = {"model": "lp" if draft else "omni", "resolution": "720p", "aspect": "16:9",
                   "duration": int(route.settings.duration_s), "count": route.settings.count,
                   "expected_credits": amount, "max_credits": amount}
        if route.settings.mode == "r2v":
            chars, refs, prompt = self._ego_refs(cp, cap=3 if draft else 7)
            action = ego.video_ingredients
            options.update(character_refs=chars, image_refs=refs)
        else:
            action, prompt = ego.video_frames, cp.text
            options.update(start=frame, end=tail)
        return self._ego_action(sid, "video", ".mp4", lambda out, ck: action(
            project, prompt, out, checkpoint=ck, **options), model=route.model_id,
            prompt_digest=cp.input_digest, source_take=self._get(sid, "video").data["source_take"],
            amount=amount)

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

    def _step_upscale(self, sid: str, shot: ShotSpec, video: StepState) -> None:
        self._resume_submit(sid, "upscale")
        if not self.policy.upscale:
            self._upd(sid, "upscale", status="skipped", digest=video.sha256, reason=f"{self.config.tier} tier")
            return
        v_route = self.video_route(shot)
        route = route_upscale(shot, v_route, self.registry, self.policy)
        source = Path(video.outputs[0])
        if self._uses_ego_video():
            selected = approved_take(self.episode.dir, sid, "vf")
            if not selected or not self._take_belongs_to_run(sid, selected[0], video):
                self._block(sid, "upscale", f"choose a final take: gflow-next review approve {sid} --stage vf",
                            status="waiting_review")
            source = selected[0]
            if (name := TAKE.fullmatch(source.name)) and name["stage"] == "up":
                return
        meta = read_meta(source)
        dg = digest({"video": sha256_file(source), "scale": route.settings.resolution})
        if self._fresh(sid, "upscale", dg):
            return
        self._upd(sid, "upscale", digest=dg, model_id=route.model_id,
                  data={"source_take": source.name, "keyframe_sha256": meta.get("keyframe_sha256"),
                        "source_sha256": sha256_file(source), "duration_s": int(v_route.settings.duration_s)})
        if self._uses_ego_video():
            amount = int(route.estimated_cost.amount)
            media = meta.get("flow_media_id")
            if not media or not self.ports.nb3:
                self._block(sid, "upscale", "approved take needs a Flow media ID and Ego")
            receipt = self._ego_action(sid, "upscale", ".mp4", lambda out, ck: self.ports.nb3.upscale(
                self.config.project_id, media, out, resolution=route.settings.resolution,
                source_duration=int(v_route.settings.duration_s), expected_credits=amount, max_credits=amount,
                checkpoint=ck, history_parent=meta.get("history_parent"), history_key=meta.get("history_key")),
                model=route.model_id, amount=amount, source_take=source.name)
        else:
            receipt = self._port_submit(sid, "upscale", route, {
                "media_id": video.media_ids[0], "out_dir": str(self._shot_dir(sid, "upscale") / "gflow"),
                "project_id": self.config.project_id}, op="upscale")
        self._settle_receipt(sid, "upscale", receipt)


def summarize(state: RunState, ledger: Mapping[str, int]) -> RunResult:
    shots: dict[str, str] = {}
    res = RunResult(run_id=state.run_id, status="done", shots=shots, ledger=dict(ledger))
    paused = pending = False
    for sid, sh in state.shots.items():
        shots[sid] = sh.status
        for extra in ("fix", "video_edit"):
            if sh.step(extra).status == "unknown":
                res.unknown.append(f"{sid}:{extra}")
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
    runner = EpisodeRunner(root, config, Ports(), registry=registry)
    validation = runner._validate_library()
    rows, total = [], 0
    for sid, shot in runner.shots.items():
        f = shot_features(shot, runner.lib)
        kf = route_keyframe(shot, f, runner.registry, runner.policy)
        v = runner.video_route(shot)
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
            cp = runner._video_prompt(shot, v, VIDEO_TARGET.get(v.model_id, "omni"))
            row["video_lint"] = cp.lint.score if cp.lint else None
            row["blocked"] += [f"video {x.rule_id}" for x in (cp.lint.errors() if cp.lint else [])]
        else:
            row["blocked"].append("no video route")
        credits = v.estimated_cost.amount
        if runner.policy.upscale and v.model_id:
            credits += route_upscale(shot, v, runner.registry, runner.policy).estimated_cost.amount
        end = runner._end_frame(shot)
        row["warnings"] = [f"end frame needed before submission: {shot.video.end_frame}"] if end and not end.is_file() else []
        row["mode"] = v.settings.mode
        row["count"] = v.settings.count or 1
        row["credits"] = credits
        if not row["blocked"]:
            row["within_cap"] = total + credits <= config.max_credits
            if row["within_cap"]:
                total += credits
        rows.append(row)
    return {"run_id": config.run_id, "tier": config.tier, "max_credits": config.max_credits,
            "credits_within_cap": total, "estimated_credits": sum(row["credits"] for row in rows), "shots": rows}
