"""Project-scoped three-way reconciliation between card documents and Flow entities."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ..contracts.ports import FlowProjectPort
from ..jsonio import atomic_write_json, digest, read_json, sha256_file
from ..naming import (
    flow_character_name,
    flow_collection_name,
    flow_identity_line,
    flow_style_name,
    strip_identity_line,
)
from .cards import CardLibrary, FlowBinding, RefImage, _card_refs

ENTITY_KIND = {"character": "character", "set": "collection", "prop": "collection", "style": "style_memory"}
SNAPSHOT_KEY = {"character": "characters", "collection": "collections", "style_memory": "style_memories"}
STYLE_FIELDS = {
    "Palette": "palette_descriptor", "Linework": "line_descriptor", "Lighting": "lighting_default",
    "Video style": "video_style_anchor", "Motion": "motion_descriptor",
}


@dataclass(frozen=True)
class SyncEntry:
    key: str
    action: Literal["push", "pull", "conflict", "skip"]
    reason: str
    entity_id: str | None
    local_digest: str
    remote: dict[str, Any] | None = None


def state_path(root: Path, project_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", project_id):
        raise ValueError("Invalid Flow project ID.")
    return root / ".gflow-next" / "sync" / f"{project_id}.json"


def _entries(library: CardLibrary, only: frozenset[str] | None = None):
    """Every card, or only the card ids in `only` (an episode's cast, sets, props and style)."""
    for kind in ("character", "set", "prop"):
        for card_id, card in sorted(library.table(kind).items()):
            if only is None or card_id in only:
                yield f"{kind}:{card_id}", kind, card_id, card
    if library.style:
        card_id = library.style.id or "style_bible"
        if only is None or card_id in only:
            yield f"style:{card_id}", "style", card_id, library.style


def _ref_shas(library: CardLibrary, kind: str, card_id: str, card: Any) -> set[str]:
    shas = set()
    for ref in _card_refs(kind, card):
        file = library.resolve_ref(kind, card_id, ref)
        if file is not None and file.is_file():
            shas.add(sha256_file(file))
        elif ref.sha256:
            shas.add(ref.sha256)
    return shas


def _set_shas(library: CardLibrary) -> set[str]:
    """References filed in a location collection. A Flow image lives in one collection at a time (P3), so a
    prop that reuses a location plate (L1: the red pail and blank sign cards point at the yard plate) does not
    take it out of the location collection."""
    if not library.series:
        return set()
    return {sha for card_id, card in library.table("set").items() for sha in _ref_shas(library, "set", card_id, card)}


def _local_digest(library: CardLibrary, kind: str, card_id: str, enabled: bool) -> str:
    if kind == "style":
        return digest([library.style_digest(), enabled])
    return library.card_digest(kind, card_id)


def _remote_fields(kind: str, remote: Mapping[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {"id": remote["id"], "name": remote["name"]}
    if kind in {"character", "style_memory"}:
        fields["description"] = remote.get("description") or ""
    if kind == "character":
        fields["voice"] = (remote.get("voice") or "").lower()
        if "portrait_id" in remote:
            fields["portrait_id"] = remote["portrait_id"]
    if kind in {"collection", "style_memory"}:
        fields["media_ids"] = sorted(set(remote.get("media_ids") or []))
    if kind == "style_memory":
        fields["enabled"] = bool(remote.get("enabled"))
    return fields


def _enabled(enable_style: bool | None, base: Mapping[str, Any]) -> bool:
    return bool(base.get("enabled")) if enable_style is None else enable_style


def _name(library: CardLibrary, kind: str, card_id: str, card: Any) -> str:
    if not library.series:
        return "gflow-next Style Bible" if kind == "style" else card.name
    if kind == "style":
        return flow_style_name(card_id, card.revision)
    if kind == "character":
        return flow_character_name(card.name, card.name_zh, card_id)
    return flow_collection_name(library.series, kind)


def plan_sync(
    library: CardLibrary,
    project_id: str,
    snapshot: Mapping[str, Any],
    baseline: Mapping[str, Any],
    *,
    enable_style: bool | None = None,
    only: frozenset[str] | None = None,
) -> list[SyncEntry]:
    if snapshot.get("project_id") != project_id:
        raise ValueError("The Flow snapshot is from a different project.")
    plan = []
    indexed = {
        kind: {item["id"]: item for item in snapshot.get(key, [])}
        for kind, key in SNAPSHOT_KEY.items()
    }
    filed = _set_shas(library)
    for key, kind, card_id, card in _entries(library, only):
        base = baseline.get(key, {})
        binding = getattr(card, "flow_binding", None)
        entity_id = base.get("entity_id") or (binding.entity_id if binding and binding.project_id == project_id else None)
        local = _local_digest(library, kind, card_id, _enabled(enable_style, base))
        remote_kind = ENTITY_KIND[kind]
        observed = indexed[remote_kind].get(entity_id)
        remote = _remote_fields(remote_kind, observed) if observed and not observed.get("partial") else None
        partial = bool(snapshot.get("partial", {}).get(remote_kind))
        if base.get("phase") == "pending":
            # An interrupted upsert that already knows its entity is safe to repeat on that entity.
            if base.get("entity_id") and remote is not None:
                action, reason = "push", "retry_pending_write"
            else:
                action, reason = "conflict", "previous_write_requires_readback"
        elif binding and binding.project_id not in {None, project_id}:
            action, reason = "conflict", "card_bound_to_another_project"
        elif entity_id is None and library.series and kind in {"set", "prop"}:
            known = {item.get("entity_id") for key, item in baseline.items() if key.startswith(f"{kind}:")}
            names = [item for item in indexed[remote_kind].values() if item["name"] == _name(library, kind, card_id, card)]
            if any(item["id"] not in known for item in names):
                action, reason = "conflict", "unbound_name_already_exists"
            else:
                action, reason = "push", "local_only"
        elif entity_id is None:
            name = _name(library, kind, card_id, card)
            if any(item["name"] == name for item in indexed[remote_kind].values()):
                action, reason = "conflict", "unbound_name_already_exists"
            else:
                action, reason = "push", "local_only"
        elif remote is None:
            action, reason = "conflict", "remote_unobserved" if partial or observed else "remote_missing"
        elif not base.get("local_digest") or not base.get("remote_digest"):
            action, reason = "conflict", "baseline_missing"
        else:
            changed_local = local != base["local_digest"]
            changed_remote = digest(remote) != base["remote_digest"]
            if changed_local and changed_remote:
                action, reason = "conflict", "both_sides_changed"
            elif changed_local:
                action, reason = "push", "local_changed"
            elif changed_remote:
                action, reason = "pull", "remote_changed"
            else:
                action, reason = "skip", "unchanged"
        if action == "push" and kind != "style" and not any(
            ref.path or ref.flow_media_id for ref in _card_refs(kind, card)
        ):
            action, reason = "skip", "no_reference_media"
        elif action == "push" and kind == "prop" and (own := _ref_shas(library, kind, card_id, card)) and own <= filed:
            action, reason = "skip", "reference_filed_in_location_collection"
        plan.append(SyncEntry(key, action, reason, entity_id, local, remote))
    return plan


def _style_description(card: Any) -> str:
    lines = [card.medium_descriptor]
    lines.extend(f"{label}: {getattr(card, field)}" for label, field in STYLE_FIELDS.items() if getattr(card, field))
    if card.global_exclusions:
        lines.append("Avoid: " + ", ".join(card.global_exclusions))
    lines.append("Dialogue: " + card.dialogue_policy)
    return "\n".join(lines)


def _media_bindings(
    port: FlowProjectPort, project_id: str, library: CardLibrary, kind: str, card_id: str, card: Any,
) -> dict[str, str]:
    bindings = {}
    refs = sorted(_card_refs(kind, card), key=lambda ref: ref.role != "identity")
    if kind == "character":
        refs = refs[:1]
    filed = _set_shas(library) if kind == "prop" else set()
    for ref in refs:
        file = library.resolve_ref(kind, card_id, ref)
        if file is not None:
            actual = sha256_file(file)
            if actual in filed:
                continue
            if ref.sha256 and ref.sha256 != actual:
                raise ValueError(f"Reference drift in {kind}:{card_id}.")
            bindings[actual] = port.ensure_media(project_id, file, actual, ref.role)
        elif ref.flow_media_id:
            bindings[ref.sha256 or f"flow:{ref.flow_media_id}"] = ref.flow_media_id
    if not bindings:
        raise ValueError(f"{kind}:{card_id} needs a reference image before it can be pushed.")
    return bindings


def _change(
    port: FlowProjectPort, project_id: str, library: CardLibrary, item: SyncEntry, card: Any,
    kind: str, card_id: str, base: Mapping[str, Any], enabled: bool,
) -> tuple[dict[str, Any], dict[str, str]]:
    data = {"kind": ENTITY_KIND[kind], "entity_id": item.entity_id, "name": _name(library, kind, card_id, card)}
    if kind == "style":
        return {**data, "description": _style_description(card),
                "enabled": enabled}, {}
    media = _media_bindings(port, project_id, library, kind, card_id, card)
    data.update(media_ids=list(dict.fromkeys(media.values())),
                previous_media_ids=list(base.get("media_ids", {}).values()))
    if kind == "character":
        desc = card.canonical_descriptor
        if library.series:
            desc += "\n" + flow_identity_line(card_id, card.revision)
        data.update(description=desc,
                    voice=(card.voice or {}).get("preset") or (card.voice or {}).get("name"))
    return data, media


def _apply_pull(kind: str, card: Any, remote: dict[str, Any], base: Mapping[str, Any]) -> None:
    if kind == "style":
        sections = remote["description"].splitlines()
        descriptor = []
        for line in sections:
            label, _, value = line.partition(": ")
            if label in STYLE_FIELDS and value:
                setattr(card, STYLE_FIELDS[label], value)
            elif label == "Avoid" and value:
                card.global_exclusions = [word.strip() for word in value.split(",") if word.strip()]
            elif label == "Dialogue" and value in {"native", "dub_later"}:
                card.dialogue_policy = value
            else:
                descriptor.append(line)
        if descriptor:
            card.medium_descriptor = "\n".join(descriptor)
    else:
        if kind in {"set", "prop"}:
            previous = set(base.get("media_ids", {}).values())
            current = set(remote["media_ids"])
            if kind == "set" and previous != current:
                raise ValueError("Map remote collection membership to local camera setups before pulling this set.")
            if kind == "prop" and previous != current:
                refs = {base.get("media_ids", {}).get(ref.sha256) or ref.flow_media_id: ref for ref in card.refs}
                card.refs = [refs.get(media) or RefImage(flow_media_id=media) for media in remote["media_ids"]]
        elif kind == "character":
            if "portrait_id" in remote and remote["portrait_id"] not in base.get("media_ids", {}).values():
                raise ValueError("Map the changed Flow portrait to the card before pulling this character.")
            card.canonical_descriptor = strip_identity_line(remote["description"])
            card.voice = {**(card.voice or {}), "preset": remote["voice"]} if remote["voice"] else None
        card.name = remote["name"]
    card.revision += 1


def _snapshot(port: FlowProjectPort, project_id: str) -> Mapping[str, Any]:
    """Characters, collections and memories; root-grid images are skipped when the port supports it."""
    import inspect

    if "include_images" in inspect.signature(port.snapshot).parameters:
        return port.snapshot(project_id, include_images=False)
    return port.snapshot(project_id)


def synchronize(
    port: FlowProjectPort,
    root: Path,
    project_id: str,
    direction: Literal["plan", "push", "pull"],
    *,
    enable_style: bool | None = None,
    only: frozenset[str] | None = None,
) -> dict[str, Any]:
    import fcntl

    path = state_path(root, project_id)
    if direction == "plan":
        # A dry run does not create a library state directory.
        baseline = read_json(path) if path.exists() else {}
        entries = plan_sync(CardLibrary.load(root), project_id, _snapshot(port, project_id), baseline,
                            enable_style=enable_style, only=only)
        return {"project_id": project_id, "entries": [asdict(item) for item in entries], "applied": []}

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        library = CardLibrary.load(root)
        baseline = read_json(path) if path.exists() else {}
        snapshot = _snapshot(port, project_id)
        entries = plan_sync(library, project_id, snapshot, baseline, enable_style=enable_style, only=only)
        applied = _apply(port, library, root, project_id, direction, enable_style, entries, baseline, path)
    return {"project_id": project_id, "entries": [asdict(item) for item in entries], "applied": applied}


def _apply(
    port: FlowProjectPort, library: CardLibrary, root: Path, project_id: str, direction: str,
    enable_style: bool | None, entries: list[SyncEntry], baseline: dict[str, Any], path: Path,
) -> list[str]:
    cards = {key: (kind, card_id, card) for key, kind, card_id, card in _entries(library)}
    applied = []
    for item in entries:
        if item.action != direction:
            continue
        kind, card_id, card = cards[item.key]
        base = baseline.get(item.key, {})
        enabled = _enabled(enable_style, base)
        media = base.get("media_ids", {})
        entity_id = item.entity_id
        if direction == "push":
            change, media = _change(port, project_id, library, item, card, kind, card_id, base, enabled)
            related = [v for k, v in baseline.items() if k != item.key and k.startswith(f"{kind}:")
                       and v.get("entity_id")] if library.series and kind in {"set", "prop"} else []
            if related:
                change["entity_id"] = related[0]["entity_id"]
                change["media_ids"] = list(dict.fromkeys([
                    *change["media_ids"], *(mid for row in related for mid in row.get("media_ids", {}).values())
                ]))
            baseline[item.key] = {**base, "phase": "pending"}
            atomic_write_json(path, baseline)
            try:
                receipt = port.apply_entity(project_id, change)
            except Exception as exc:
                # Adapters attach the structured receipt; keep an entity that was created before the failure.
                if created := (getattr(exc, "receipt", None) or {}).get("entity_id"):
                    baseline[item.key] = {**baseline[item.key], "entity_id": created}
                    atomic_write_json(path, baseline)
                raise
            entity_id = receipt["entity_id"]
            remote = _remote_fields(ENTITY_KIND[kind], receipt["entity"])
            for row in related:
                row["remote_digest"] = digest(remote)
        else:
            assert item.remote is not None
            remote = item.remote
            _apply_pull(kind, card, remote, base)
            if kind == "style":
                enabled = remote["enabled"]
        current = CardLibrary.load(root)
        if _local_digest(current, kind, card_id, _enabled(enable_style, base)) != item.local_digest:
            raise ValueError(f"{item.key} changed on disk during synchronization.")
        synced_at = datetime.now(UTC).isoformat()
        if kind == "style":
            card_path = root / "sty" / card_id / "card.json" if library.series else root / "style" / "style_bible.json"
            if library.series:
                card.flow_binding = FlowBinding(project_id=project_id, entity_id=entity_id, name=remote["name"], entity_kind="style_memory",
                                                last_synced_at=synced_at, state="bound", revision=card.revision)
        else:
            card_dir = library.card_dir(kind, card_id)
            assert card_dir is not None
            card_path = card_dir / "card.json"
            card.flow_binding = FlowBinding(
                project_id=project_id, entity_id=entity_id, name=remote["name"],
                entity_kind=ENTITY_KIND[kind] if library.series or kind == "character" else "scene",
                media_ids={sha: mid for sha, mid in media.items() if not sha.startswith("flow:")},
                last_synced_at=synced_at, state="bound", revision=card.revision,
            )
        atomic_write_json(card_path, card.model_dump(mode="json", exclude_none=True))
        baseline[item.key] = {
            "entity_id": entity_id, "local_revision": card.revision, "synced_at": synced_at,
            "local_digest": _local_digest(library, kind, card_id, enabled),
            "remote_digest": digest(remote), "media_ids": media, "enabled": enabled,
        }
        atomic_write_json(path, baseline)
        applied.append(item.key)
    return applied
