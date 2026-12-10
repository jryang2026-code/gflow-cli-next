from __future__ import annotations

import copy
from pathlib import Path

from gflow_next.assets.cards import CardLibrary, CharacterCard, RefImage, StyleBible
from gflow_next.assets.sync import plan_sync, state_path, synchronize
from gflow_next.jsonio import read_json

PROJECT = "12345678-1234-1234-1234-123456789012"
MEDIA = "aaaaaaaa-1234-1234-1234-123456789012"


class FakeProject:
    def __init__(self):
        self.snapshot_value = {"project_id": PROJECT, "characters": [], "collections": [], "style_memories": []}
        self.writes = []
        self.uploads = []

    def snapshot(self, project_id):
        assert project_id == PROJECT
        return copy.deepcopy(self.snapshot_value)

    def ensure_media(self, project_id, file, sha256, role):
        assert project_id == PROJECT and file.is_file() and len(sha256) == 64
        self.uploads.append((file, role))
        return MEDIA

    def apply_entity(self, project_id, change):
        assert project_id == PROJECT
        self.writes.append(change)
        target = {"character": "characters", "style_memory": "style_memories"}[change["kind"]]
        items = self.snapshot_value[target]
        identity = change["entity_id"] or f"id-{change['kind']}"
        entity = {"id": identity, "name": change["name"], "description": change["description"]}
        if change["kind"] == "character":
            entity.update(voice=change["voice"])
        else:
            entity.update(enabled=change["enabled"], media_ids=[])
        items[:] = [item for item in items if item["id"] != identity] + [entity]
        return {"entity_id": identity, "entity": entity}


def make_library(tmp_path):
    image = tmp_path / "ben-fixture.png"
    image.write_bytes(b"content")
    character = CharacterCard(
        id="ben", name="Ben", canonical_descriptor="A small yellow digger.", short_descriptor="yellow digger",
        refs=[RefImage(path=str(image), role="identity")],
    )
    library = CardLibrary(root=tmp_path, characters={"ben": character},
                          style=StyleBible(medium_descriptor="Colored pencil."))
    library.save()
    return library


def test_sync_push_and_pull_write_binding_revisions_and_preserve_local_fields(tmp_path):
    make_library(tmp_path)
    port = FakeProject()
    assert synchronize(port, tmp_path, PROJECT, "plan")["applied"] == []
    assert not state_path(tmp_path, PROJECT).exists()
    assert synchronize(port, tmp_path, PROJECT, "push")["applied"] == ["character:ben", "style:style_bible"]
    card = CardLibrary.load(tmp_path).characters["ben"]
    assert card.flow_binding.project_id == PROJECT
    assert card.flow_binding.last_synced_at
    state = read_json(state_path(tmp_path, PROJECT))
    assert state["character:ben"]["local_revision"] == 1
    assert port.writes[-1]["enabled"] is False
    assert [entry["action"] for entry in synchronize(port, tmp_path, PROJECT, "plan")["entries"]] == ["skip", "skip"]
    port.snapshot_value["characters"][0].update(name="Benjamin", description="A careful digger.", voice="Charon")
    assert synchronize(port, tmp_path, PROJECT, "pull")["applied"] == ["character:ben"]
    card = CardLibrary.load(tmp_path).characters["ben"]
    assert card.name == "Benjamin"
    assert card.canonical_descriptor == "A careful digger."
    assert card.short_descriptor == "yellow digger"
    assert card.voice == {"preset": "charon"}
    assert card.revision == 2
    assert len(port.writes) == 2


def test_local_change_pushes_same_entity_both_changed_conflict(tmp_path):
    make_library(tmp_path)
    port = FakeProject()
    synchronize(port, tmp_path, PROJECT, "push")
    local = CardLibrary.load(tmp_path)
    local.characters["ben"].canonical_descriptor = "Local revision."
    local.save()
    snapshot = port.snapshot(PROJECT)
    baseline = read_json(state_path(tmp_path, PROJECT))
    assert plan_sync(local, PROJECT, snapshot, baseline)[0].action == "push"
    snapshot["characters"][0]["name"] = "Remote name"
    assert plan_sync(local, PROJECT, snapshot, baseline)[0].reason == "both_sides_changed"
    port.snapshot_value = snapshot
    assert synchronize(port, tmp_path, PROJECT, "push")["applied"] == []
    assert len(port.writes) == 2


def test_missing_remote_never_recreates_or_deletes(tmp_path):
    make_library(tmp_path)
    port = FakeProject()
    synchronize(port, tmp_path, PROJECT, "push")
    port.snapshot_value["characters"].clear()
    plan = synchronize(port, tmp_path, PROJECT, "push")
    assert plan["entries"][0]["reason"] == "remote_missing"
    assert not plan["applied"]
    port.snapshot_value["partial"] = {"character": True}
    assert synchronize(port, tmp_path, PROJECT, "plan")["entries"][0]["reason"] == "remote_unobserved"


def test_failed_write_keeps_created_entity_and_retries_it(tmp_path):
    make_library(tmp_path)
    port = FakeProject()

    class Failure(RuntimeError):
        def __init__(self, receipt):
            super().__init__("readback")
            self.receipt = receipt

    original = port.apply_entity
    calls = []

    def flaky(project_id, change):
        calls.append(change["entity_id"])
        if len(calls) == 1:
            port.snapshot_value["characters"].append(
                {"id": "id-character", "name": change["name"], "description": "", "voice": None})
            raise Failure({"status": "error", "code": "character_readback", "entity_id": "id-character"})
        return original(project_id, change)

    port.apply_entity = flaky
    try:
        synchronize(port, tmp_path, PROJECT, "push")
    except Failure:
        pass
    state = read_json(state_path(tmp_path, PROJECT))
    assert state["character:ben"] == {"phase": "pending", "entity_id": "id-character"}
    entry = synchronize(port, tmp_path, PROJECT, "plan")["entries"][0]
    assert (entry["action"], entry["reason"], entry["entity_id"]) == ("push", "retry_pending_write", "id-character")
    assert "character:ben" in synchronize(port, tmp_path, PROJECT, "push")["applied"]
    assert calls[:2] == [None, "id-character"]  # the style memory follows as a new entity
    assert CardLibrary.load(tmp_path).characters["ben"].flow_binding.entity_id == "id-character"
    port.snapshot_value["characters"].clear()
    state = read_json(state_path(tmp_path, PROJECT))
    state["character:ben"] = {"phase": "pending"}
    from gflow_next.jsonio import atomic_write_json
    atomic_write_json(state_path(tmp_path, PROJECT), state)
    assert synchronize(port, tmp_path, PROJECT, "plan")["entries"][0]["reason"] == "previous_write_requires_readback"


def test_sync_can_be_limited_to_an_episodes_cards(tmp_path):
    """L1: `gflow-next sync` pushes only the episode's cards, not every character in the series library."""
    library = make_library(tmp_path)
    other = library.characters["ben"].model_copy(update={"id": "felix", "name": "Felix"})
    library.characters["felix"] = other
    library.save()
    port = FakeProject()
    result = synchronize(port, tmp_path, PROJECT, "push", only=frozenset({"ben"}))
    assert result["applied"] == ["character:ben"]
    assert [entry["key"] for entry in result["entries"]] == ["character:ben"]
    assert [write["name"] for write in port.writes] == ["Ben"]


def test_episode_cards_cover_cast_sets_props_and_style():
    from types import SimpleNamespace

    from gflow_next.cli_episode import episode_cards

    ep = SimpleNamespace(
        data={"style_bible_ref": "sty-pencil-book"},
        shots=[{"entities": {"location": "loc-yard", "characters": ["chr-ben"], "props": ["prp-pail"]},
                "cast": [{"id": "chr-mice"}], "props_in_frame": [{"id": "prp-pinwheel"}], "set": "loc-yard"}],
    )
    assert episode_cards(ep) == {"sty-pencil-book", "loc-yard", "chr-ben", "chr-mice", "prp-pail", "prp-pinwheel"}


def test_sync_snapshot_skips_root_grid_images_when_supported(tmp_path):
    """L1: opening every root-grid image of a production project timed out the snapshot round."""
    make_library(tmp_path)
    seen = {}

    class Port(FakeProject):
        def snapshot(self, project_id, *, include_images=True):
            seen["include_images"] = include_images
            return super().snapshot(project_id)

    synchronize(Port(), tmp_path, PROJECT, "plan")
    assert seen == {"include_images": False}
    source = (Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts/project_snapshot.js").read_text()
    assert 'row.kind === "image" && params.include_images === false' in source


def test_prop_sharing_a_location_plate_is_not_refiled(tmp_path):
    """L1: prp-red-pail's only ref is the yard plate; pushing it would pull the plate out of 'ben · 地点'."""
    from gflow_next.assets.cards import PropCard, SceneCard, Setup
    from gflow_next.assets.sync import _set_shas

    plate = tmp_path / "plate.png"
    plate.write_bytes(b"yard plate")
    own = tmp_path / "pinwheel.png"
    own.write_bytes(b"pinwheel")

    def prop(card_id, *refs):
        return PropCard(id=card_id, name=card_id, canonical_descriptor=card_id, short_descriptor=card_id,
                        refs=[RefImage(path=str(ref), role="identity") for ref in refs])

    yard = SceneCard(id="loc-yard", name="yard", canonical_descriptor="yard", geometry_paragraph="open yard",
                     setups={"A_WIDE": Setup(plate=RefImage(path=str(plate), role="geometry"))})
    library = CardLibrary(root=tmp_path / "ben", layout="naming",
                          style=StyleBible(medium_descriptor="pencil", series_id="ben"),
                          sets={"loc-yard": yard},
                          props={"prp-pail": prop("prp-pail", plate), "prp-pinwheel": prop("prp-pinwheel", plate, own)})
    snapshot = {"project_id": PROJECT, "characters": [], "collections": [], "style_memories": []}
    plan = {entry.key: entry for entry in plan_sync(library, PROJECT, snapshot, {})}
    assert (plan["prop:prp-pail"].action, plan["prop:prp-pail"].reason) == (
        "skip", "reference_filed_in_location_collection")
    assert plan["prop:prp-pinwheel"].action == "push"
    assert len(_set_shas(library)) == 1
