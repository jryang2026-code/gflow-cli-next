from __future__ import annotations

import copy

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
