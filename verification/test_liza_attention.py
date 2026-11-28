"""Liza's attention pose uses one head rig and leaves her body planted."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
import pytest


SPEC = importlib.util.spec_from_file_location(
    "prepare_liza_attention", Path(__file__).resolve().parents[1] / "tools/prepare_liza_attention.py")
attention = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(attention)


@pytest.fixture
def rig_source(tmp_path):
    atlas = QImage(768, 256, QImage.Format.Format_ARGB32_Premultiplied)
    atlas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(atlas)
    painter.fillRect(90, 70, 80, 100, QColor(80, 0, 100))
    painter.fillRect(256 + 100, 150, 56, 82, QColor(0, 30, 255))
    painter.fillRect(512 + 110, 90, 38, 55, QColor(255, 130, 0))
    painter.end()
    assert atlas.save(str(tmp_path / "rig.png"))
    rig = {"canvas": [256, 256], "pivot": [129, 145], "steps": 32, "max_angle": 9,
           "layers": [
               {"name": name, "atlas": "rig.png", "rect": [index * 256, 0, 256, 256],
                "anchor": [129, 145], "target": [129, 145], "scale": 1,
                "rotate": name != "body"}
               for index, name in enumerate(("rear", "body", "head"))]}
    return tmp_path, rig


def _orange_x(image):
    pixels = attention._rgba_bytes(image)
    coordinates = [index % 256 for index in range(256 * 256)
                   if pixels[index * 4] > 240 and 100 < pixels[index * 4 + 1] < 160
                   and pixels[index * 4 + 2] < 20 and pixels[index * 4 + 3] > 240]
    return sum(coordinates) / len(coordinates)


def test_all_poses_keep_visible_body_and_ground_contact_exactly(rig_source):
    directory, rig = rig_source
    before = (directory / "rig.png").read_bytes()
    poses, _ = attention.assemble(rig, directory)
    expected = attention._rgba_bytes(poses["u00"].copy(0, 185, 256, 71))
    assert len(poses) == 65
    for pose in poses.values():
        assert attention._rgba_bytes(pose.copy(0, 185, 256, 71)) == expected
        assert pose.pixelColor(110, 231).alpha() == 255
        assert pose.pixelColor(110, 232).alpha() == 0
    assert (directory / "rig.png").read_bytes() == before


def test_tilts_move_only_head_to_both_sides(rig_source):
    directory, rig = rig_source
    poses, _ = attention.assemble(rig, directory)
    neutral = _orange_x(poses["u00"])
    assert _orange_x(poses["uL32"]) < neutral - 3
    assert _orange_x(poses["uR32"]) > neutral + 3
    assert attention._rgba_bytes(poses["uL32"]) != attention._rgba_bytes(poses["uR32"])


def test_complete_head_layer_needs_no_duplicated_rear_hair(rig_source):
    directory, rig = rig_source
    rig["layers"] = rig["layers"][1:]
    poses, _ = attention.assemble(rig, directory)
    assert len(poses) == 65
    expected = attention._rgba_bytes(poses["u00"].copy(0, 185, 256, 71))
    assert _orange_x(poses["uL32"]) < _orange_x(poses["u00"]) < _orange_x(poses["uR32"])
    assert all(attention._rgba_bytes(pose.copy(0, 185, 256, 71)) == expected
               for pose in poses.values())


def test_angles_have_eased_start_stop_and_exact_extremes(rig_source, monkeypatch):
    directory, rig = rig_source
    angles = []
    monkeypatch.setattr(attention, "_render", lambda _rig, _layers, angle: angles.append(angle))
    attention.assemble(rig, directory)
    assert angles[0] == 0
    assert angles[32] == -9 and angles[64] == 9
    assert all(left > right for left, right in zip(angles[1:32], angles[2:33]))
    assert all(left < right for left, right in zip(angles[33:64], angles[34:65]))
    assert abs(angles[1]) < abs(angles[16] - angles[15]) / 5
    assert abs(angles[32] - angles[31]) < abs(angles[16] - angles[15]) / 5


def test_metadata_has_65_unique_cells_and_native_registration():
    data = attention.build_data()
    assert len(data["frames"]) == 65
    assert len({tuple(frame["rect"]) for frame in data["frames"].values()}) == 65
    for frame in data["frames"].values():
        assert frame["anchor"] == frame["target"] == [128, 232]
        assert frame["scale"] == 1
        x, y, width, height = frame["rect"]
        assert 0 <= x <= 7 * 256 and 0 <= y <= 8 * 256
        assert width == height == 256


def test_entries_and_returns_are_exact_reverses():
    clips = attention.clip_plan()
    for direction, first in (("left", "m_i00"), ("right", "i00")):
        entry = clips[f"face_user_{direction}"]
        reverse = clips[f"return_user_{direction}"]
        assert entry["frames"][0] == first and entry["frames"][-1] == "u00"
        assert reverse["frames"] == entry["frames"][::-1]
        assert reverse["durations"] == entry["durations"][::-1]
        assert sum(entry["durations"]) == sum(reverse["durations"]) == 480
        assert max(entry["durations"]) - min(entry["durations"]) <= 1


@pytest.mark.parametrize("direction,prefix", [("left", "uL"), ("right", "uR")])
def test_tilt_keeps_deliberate_holds_and_retraces_same_poses(direction, prefix):
    clip = attention.clip_plan()[f"user_tilt_{direction}"]
    assert len(clip["frames"]) == len(clip["durations"]) == 65
    assert clip["frames"][0] == clip["frames"][-1] == "u00"
    assert clip["frames"][32] == f"{prefix}32" and clip["durations"][32] == 600
    assert clip["frames"][1:32] == clip["frames"][33:-1][::-1]
    assert sum(clip["durations"]) == 1992
    assert set(clip["durations"][1:32] + clip["durations"][33:-1]) == {16}


def test_all_clip_references_are_owned_or_existing_idle_turn_poses():
    data = attention.build_data()
    external = {"i00", "m_i00"} | {f"t{index:02d}" for index in range(1, 15)}
    assert len(data["clips"]) == 6
    for clip in data["clips"].values():
        assert set(clip["frames"]) <= data["frames"].keys() | external
        assert len(clip["frames"]) == len(clip["durations"])
        assert all(type(duration) is int and duration > 0 for duration in clip["durations"])
        assert clip["loop"] is False


@pytest.mark.parametrize("field,value", [("canvas", [128, 256]), ("steps", 16),
                                        ("max_angle", 0), ("max_angle", float("nan")),
                                        ("pivot", [129])])
def test_invalid_rig_contract_is_rejected(rig_source, field, value):
    directory, rig = rig_source
    rig[field] = value
    with pytest.raises(ValueError):
        attention.assemble(rig, directory)


def test_body_cannot_rotate_and_sources_cannot_escape_directory(rig_source):
    directory, rig = rig_source
    invalid = deepcopy(rig)
    invalid["layers"][1]["rotate"] = True
    with pytest.raises(ValueError, match="Only rear and head"):
        attention.assemble(invalid, directory)
    rig["layers"][0]["atlas"] = "../rig.png"
    with pytest.raises(ValueError, match="inside attention"):
        attention.assemble(rig, directory)


@pytest.mark.parametrize("target", [[250, 145], [1000, 145], [129, -1000]])
def test_registered_head_cannot_clip_canvas(rig_source, target):
    directory, rig = rig_source
    rig["layers"][2]["target"] = target
    with pytest.raises(ValueError, match="clips native canvas"):
        attention.assemble(rig, directory)


def test_save_validate_and_detect_modified_pixels_metadata(rig_source):
    directory, rig = rig_source
    path = directory / "rig.json"
    path.write_text(json.dumps(rig), encoding="utf-8")
    assert "65" in attention.prepare(path, directory)
    assert "6 clips" in attention.prepare(path, directory, check=True)
    atlas = QImage(str(directory / "poses.png"))
    assert atlas.width() == 2048 and atlas.height() == 2304
    atlas.setPixelColor(0, 0, QColor(0, 0, 0, 255))
    assert atlas.save(str(directory / "poses.png"))
    with pytest.raises(ValueError, match="pixels differ"):
        attention.prepare(path, directory, check=True)
    attention.prepare(path, directory)
    (directory / "animation.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="metadata differs"):
        attention.prepare(path, directory, check=True)
