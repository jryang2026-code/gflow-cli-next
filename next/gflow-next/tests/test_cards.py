from __future__ import annotations

import json

from gflow_next.assets.cards import CardLibrary
from gflow_next.assets.importer import import_episode
from gflow_next.jsonio import sha256_file

from .conftest import EPISODE_ID


def test_import_episode_cards(episode):
    lib = import_episode(episode)
    assert set(lib.characters) == {"ben", "karla", "willi", "kiki", "rudi", "felix", "mice"}
    ben = lib.characters["ben"]
    assert ben.name == "Ben" and ben.draft
    assert "exactly four wheels" in ben.canonical_descriptor
    assert [i.phrase for i in ben.invariants] == ["exactly four wheels", "exactly one digger arm"]
    assert ben.part_lexicon == {"bucket": "digger scoop"}
    assert [r.role for r in ben.refs] == ["identity", "turnaround"]
    mice = lib.characters["mice"]
    assert mice.count == 2 and mice.invariants[0].feature == "count"
    kiki = lib.characters["kiki"]
    assert "no ladder" not in kiki.canonical_descriptor and any("no ladder" in n for n in kiki.notes)
    assert "red_bucket" in lib.props
    bucket = lib.props["red_bucket"]
    assert bucket.canonical_descriptor.startswith("one big red bucket")
    assert bucket.behaviour_in_video == "static"
    assert lib.props["red_bundle"].behaviour_in_video in {"static", "carried"}
    assert lib.props["candle"].count == 5
    assert set(lib.sets) == {"birthday", "goodnight", "ben_mice_clue"}
    birthday = lib.sets["birthday"]
    assert set(birthday.setups) == {"birthday_empty", "all_six", "ben_mice_same_cam"}
    assert [f.prop for f in birthday.fixed_props] == ["red_bucket", "sign"]
    assert lib.style.dialogue_policy == "dub_later" and len(lib.style.global_exclusions) <= 8
    assert "photographic look" in lib.style.global_exclusions


def test_import_episode_shots(episode):
    shots = import_episode(episode).episode_shots(EPISODE_ID)
    assert len(shots) == 28
    assert sum(s.keyframe.mode == "reuse" for s in shots.values()) == 6
    for s in shots.values():
        assert s.draft and s.beats[0].t0 == 0 and s.beats[-1].t1 == s.duration
        assert "camera_zh" in s.source
    s09 = shots["s09"]
    assert (s09.angle, s09.camera_move.type) == ("low", "tilt_down")
    assert [c.id for c in s09.cast] == ["karla", "ben"]
    s18 = shots["s18"]
    assert [c.id for c in s18.cast] == ["ben", "mice"]
    assert [p.id for p in s18.props_in_frame] == ["red_bucket"]
    assert s18.setup == "ben_mice_same_cam" and s18.keyframe.image == "refs/scene_25.jpg"
    assert shots["s01"].camera_move.type == "push_in" and shots["s01"].shot_size == "extreme_wide"
    s08 = " ".join(b.action for b in shots["s08"].beats)
    assert "digger scoop" in s08 and "bucket" not in s08  # Ben's part renamed, never 'bucket'
    assert len(shots["s19"].cast) == 6  # "all the vehicle friends"


def test_library_save_load_content_addressed(episode_with_images, tmp_path):
    lib = import_episode(episode_with_images)
    root = lib.save(tmp_path / "lib")
    ben_dir = root / "characters" / "ben"
    assert (ben_dir / "card.json").exists() and (ben_dir / "refs" / "char_ben_34.jpg").exists()
    loaded = CardLibrary.load(root)
    ref = loaded.characters["ben"].refs[0]
    assert ref.path == "refs/char_ben_34.jpg"
    assert ref.sha256 == sha256_file(ben_dir / "refs" / "char_ben_34.jpg")
    assert len(loaded.shots[EPISODE_ID]) == 28
    assert not [i for i in loaded.validate() if "sha256" in i.message]
    (ben_dir / "refs" / "char_ben_34.jpg").write_bytes(b"edited")
    drift = [i for i in loaded.validate() if "drift" in i.message]
    assert drift and drift[0].level == "error"


def test_curated_library_validates(curated):
    issues = curated.validate(check_files=False)
    assert [i for i in issues if i.level == "error"] == []


def test_validate_reports_bad_references(curated):
    curated.sets["birthday_yard"].fixed_props[0].prop = "nope"
    curated.style.chroma_key_hex = "#3F9B3F"  # green key vs the striped ribbon
    msgs = [str(i) for i in curated.validate(check_files=False)]
    assert any("'nope' has no prop card" in m for m in msgs)
    assert any("chroma key clashes" in m and "red_pail" in m for m in msgs)


def test_r4_roundtrip_and_merge(curated, episode, tmp_path):
    doc = curated.to_r4(EPISODE_ID)
    again = CardLibrary.from_r4(doc, episode_id=EPISODE_ID)
    assert again.to_r4(EPISODE_ID) == doc
    drafted = import_episode(episode)
    target = CardLibrary(root=tmp_path / "lib")
    target.merge(curated)
    before = target.characters["ben"].canonical_descriptor
    target.merge(drafted, overwrite=False)
    assert target.characters["ben"].canonical_descriptor == before  # curated card kept
    assert "kiki" in target.characters  # new draft card added
    assert len(target.shots[EPISODE_ID]) == 28
    assert target.episode_shots(EPISODE_ID)["s18"].draft is False  # curated shot kept
    target.save()
    assert json.loads((tmp_path / "lib" / "characters" / "kiki" / "card.json").read_text())["draft"] is True


def test_find(curated):
    assert curated.find("ben")[0] == "character"
    assert curated.find("prop:red_pail")[1].name == "giant red pail"
    assert curated.find("scene:birthday_yard")[0] == "set"
