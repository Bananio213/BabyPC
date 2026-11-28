"""Higher pose cadence must preserve Liza's timing, registration and identity."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path

from PIL import Image
import pytest


SPEC = importlib.util.spec_from_file_location(
    "prepare_liza_fps", Path(__file__).resolve().parents[1] / "tools/prepare_liza_fps.py")
fps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fps)


def source_data():
    frames = {}
    for prefix, count in (("i", 40), ("g", 16), ("t", 16), ("h", 16)):
        for index in range(count):
            frames[f"{prefix}{index:02d}"] = {
                "atlas": "poses", "rect": [0, 0, 256, 256],
                "face": [120, 90, 160, 130], "sole": [128, 230],
                "face_target": [146, 118.6], "target": [128, 232],
                "scale_mode": "ground_face",
            }
    return {"canvas": [256, 256], "reference_face": [146, 118.6],
            "atlases": {"poses": "poses.png"}, "frames": frames}


def projected(frame, point):
    return [frame["target"][axis] + (point[axis] - frame["anchor"][axis]) * frame["scale"]
            for axis in (0, 1)]


@pytest.mark.parametrize("action", fps.DURATIONS)
def test_all_actions_keep_previously_shipped_duration(action):
    clips = fps.clip_plan()
    for direction in ("left", "right"):
        clip = clips[f"{action}_{direction}"]
        assert len(clip["frames"]) == len(clip["durations"])
        assert all(type(duration) is int and duration > 0 for duration in clip["durations"])
        assert sum(clip["durations"]) == fps.DURATIONS[action]


def test_motion_uses_new_intermediates_and_preserves_deliberate_holds():
    clips = fps.clip_plan()
    idle = clips["idle_right"]
    assert len(idle["frames"]) == 18
    assert len(set(idle["frames"])) == 10
    assert idle["durations"][0] == 300
    assert set(idle["durations"][1:]) == {226, 227}
    assert all(int(key[1:]) < 32 for key in idle["frames"])
    hands = clips["hands_right"]
    assert hands["frames"][5] == "g04" and hands["durations"][5] == 500
    assert set(hands["durations"][1:5] + hands["durations"][6:-1]) == {50}
    hop = clips["hop_right"]
    assert len(hop["frames"]) == 16 and hop["durations"][1:-1] == [50] * 14
    assert hop["frames"][0] == hop["frames"][-1] == "i00"
    turn = clips["turn_left"]
    assert len(turn["frames"]) == 16
    assert turn["durations"][1:-1] == [40] * 14
    assert all(a != b for a, b in zip(idle["frames"], idle["frames"][1:]))


def test_both_directions_share_timing_and_turns_join_canonical_idle():
    clips = fps.clip_plan()
    for action in ("idle", "hands", "hop", "sit", "stand"):
        left, right = clips[f"{action}_left"], clips[f"{action}_right"]
        assert left["frames"] == [f"m_{key}" for key in right["frames"]]
        assert left["durations"] == right["durations"]
    turn = clips["turn_left"]["frames"]
    assert (turn[0], turn[-1]) == ("i00", "m_i00")
    assert clips["turn_right"]["frames"] == list(reversed(turn))
    assert clips["stand_right"]["frames"] == list(reversed(clips["sit_right"]["frames"]))


def test_sit_entry_uses_upright_knee_bends_before_low_seated_poses():
    clips = fps.clip_plan()
    sit = clips["sit_right"]
    assert sit["frames"] == ["i00"] + [f"g{i:02d}" for i in range(5, 16)]
    assert sit["durations"] == [150] + [55] * 10 + [170]
    assert clips["stand_right"]["durations"] == [100] + [50] * 10 + [120]


def test_unused_atlas_endpoints_are_not_registered_or_installed():
    source = source_data()
    unused = ("h00", "h15", "t00", "t15")
    for key in unused:
        source["frames"][key] = {"atlas": "invalid_unused_draft"}
    data = fps.build_data(source)
    assert all(key not in data["frames"] for key in unused)
    for key in unused:
        del source["frames"][key]
    assert fps.build_data(source) == data


def test_new_canonical_face_height_defaults_to_44_pixels():
    source = source_data()
    source["frames"]["h08"]["scale_mode"] = "face_height"
    assert fps.build_data(source)["frames"]["h08"]["scale"] == pytest.approx(44 / 40)


def test_ground_registration_fixes_face_and_floor_without_changing_source():
    source = source_data()
    original = deepcopy(source)
    data = fps.build_data(source)
    assert source == original
    frame = data["frames"]["i00"]
    assert projected(frame, [140, 110]) == pytest.approx([146, 118.6])
    assert projected(frame, [128, 230])[1] == pytest.approx(232)
    mirrored = data["frames"]["m_i00"]
    assert mirrored["flip_x"] and "flip_x" not in frame
    assert mirrored["anchor"] is not frame["anchor"]


def test_airborne_face_height_preserves_head_size_and_intended_lift():
    source = source_data()
    source["reference_face_height"] = 40
    pose = source["frames"]["h08"]
    pose.update(scale_mode="face_height", face_target=[146, 100])
    frame = fps.build_data(source)["frames"]["h08"]
    assert frame["scale"] == 1
    assert projected(frame, [140, 110]) == pytest.approx([146, 100])
    assert projected(frame, [128, 230])[1] == pytest.approx(220)


def test_turn_can_keep_planted_body_axis_instead_of_pinning_nose():
    source = source_data()
    source["frames"]["t08"]["lock_face_x"] = False
    frame = fps.build_data(source)["frames"]["t08"]
    assert frame["anchor"][0] == 128
    assert projected(frame, [128, 230]) == pytest.approx([128, 232])


@pytest.mark.parametrize("field,value", [
    ("face", [150, 90, 120, 130]), ("sole", [128, 100]),
    ("rect", [0, 0, -256, 256]), ("target", [127, 232]),
    ("scale_mode", "automatic_guess"), ("face_target", [146, float("nan")]),
])
def test_invalid_landmarks_fail_before_writing(field, value):
    source = source_data()
    source["frames"]["i00"][field] = value
    with pytest.raises(ValueError):
        fps.build_data(source)


def test_missing_intermediate_is_not_silently_duplicated():
    source = source_data()
    del source["frames"]["h08"]
    with pytest.raises(ValueError, match="Missing authored poses: h08"):
        fps.build_data(source)


def test_preparation_and_check_leave_artwork_bytes_unchanged(tmp_path):
    source = source_data()
    image = Image.new("RGBA", (256, 256))
    image.paste((240, 120, 100, 255), (120, 90, 160, 230))
    path = tmp_path / "poses.png"
    image.save(path)
    before = path.read_bytes()
    definition = tmp_path / "fps-sources.json"
    definition.write_text(json.dumps(source), encoding="utf-8")
    fps.prepare(definition, tmp_path)
    fps.prepare(definition, tmp_path, check=True)
    assert path.read_bytes() == before
    serialized = (tmp_path / "animation.json").read_text(encoding="utf-8").rstrip()
    assert (tmp_path / "animation-data.js").read_text(encoding="utf-8") == "window.LIZA_IDLE = " + serialized + ";\n"
    (tmp_path / "animation.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="differs from measured sources"):
        fps.prepare(definition, tmp_path, check=True)


def test_registered_alpha_cannot_be_clipped_by_canvas(tmp_path):
    source = source_data()
    image = Image.new("RGBA", (256, 256), (255, 0, 0, 255))
    image.save(tmp_path / "poses.png")
    with pytest.raises(ValueError, match="Registered alpha clips canvas"):
        fps.validate(fps.build_data(source), tmp_path)


@pytest.mark.parametrize("defect", [None, "collision", "canvas", "missing_frame", "duration"])
@pytest.mark.parametrize("extension_kind", ["attention", "locomotion", "events"])
def test_extension_adds_clips_without_replacing_base(tmp_path, defect, extension_kind):
    source = source_data()
    image = Image.new("RGBA", (256, 256))
    image.paste((240, 120, 100, 255), (120, 90, 160, 230))
    image.save(tmp_path / "poses.png")
    base = fps.build_data(source)
    name, duration = ({"attention": ("face_user_right", 480), "locomotion": ("walk_right", 960),
                       "events": ("sit_edge", 800)})[extension_kind]
    extension = {"canvas": [256, 256], "atlases": {}, "frames": {}, "clips": {
        name: {"frames": ["i00"], "durations": [duration], "loop": extension_kind == "locomotion"}}}
    if defect == "collision":
        extension["frames"]["i00"] = base["frames"]["i00"]
    elif defect == "canvas":
        extension["canvas"] = [128, 128]
    elif defect == "missing_frame":
        extension["clips"][name]["frames"] = ["unknown"]
    elif defect == "duration":
        extension["clips"][name]["durations"] = [0]
    (tmp_path / "extra.json").write_text(json.dumps(extension), encoding="utf-8")
    source[extension_kind] = "extra.json"
    definition = tmp_path / "sources.json"
    definition.write_text(json.dumps(source), encoding="utf-8")
    if defect:
        with pytest.raises(ValueError):
            fps.prepare(definition, tmp_path)
        assert not (tmp_path / "animation.json").exists()
    else:
        fps.prepare(definition, tmp_path)
        result = json.loads((tmp_path / "animation.json").read_text(encoding="utf-8"))
        assert result["frames"] == base["frames"]
        assert all(result["clips"][name] == clip for name, clip in base["clips"].items())
        assert result["clips"][name] == extension["clips"][name]


@pytest.mark.parametrize("defect", ["contact_count", "contact_bounds", "alias_target", "alias_type"])
def test_event_contact_and_alias_errors_fail_before_publish(tmp_path, defect):
    source = source_data()
    image = Image.new("RGBA", (256, 256))
    image.paste((240, 120, 100, 255), (120, 90, 160, 230))
    image.save(tmp_path / "poses.png")
    extra = {"canvas": [256, 256], "atlases": {}, "frames": {},
             "clips": {"hang": {"frames": ["i00"], "durations": [50], "loop": True,
                                "interaction_contacts": [[128, 80]]}},
             "aliases": {"girl.hang_two_hands": "hang"}}
    if defect == "contact_count":
        extra["clips"]["hang"]["interaction_contacts"] = []
    elif defect == "contact_bounds":
        extra["clips"]["hang"]["interaction_contacts"] = [[128, -1]]
    elif defect == "alias_target":
        extra["aliases"]["girl.hang_two_hands"] = "missing"
    else:
        extra["aliases"]["girl.hang_two_hands"] = []
    (tmp_path / "events.json").write_text(json.dumps(extra), encoding="utf-8")
    source["events"] = "events.json"
    definition = tmp_path / "sources.json"
    definition.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ValueError):
        fps.prepare(definition, tmp_path)
    assert not (tmp_path / "animation.json").exists()
