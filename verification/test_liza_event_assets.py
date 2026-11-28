"""Event assembly keeps authored pixels, measured contacts and package isolation."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("prepare_liza_events", ROOT / "tools/prepare_liza_events.py")
events = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(events)


@pytest.fixture
def source(tmp_path):
    image = QImage(256, 256, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.fillRect(105, 90, 44, 44, QColor(240, 170, 140))
    painter.fillRect(100, 134, 55, 98, QColor(50, 20, 40))
    painter.end()
    assert image.save(str(tmp_path / "source.png"))
    definition = {"source": "own", "rect": [0, 0, 256, 256], "face": [105, 90, 149, 134],
                  "contact": [128, 232], "target": [128, 232]}
    registration = {"sources": {"own": "source.png"}, "poses": {"stand": definition},
                    "motions": {"dance": {"pose": "stand", "angle": 3,
                                             "aliases": ["girl.celebrate"]}}}
    return tmp_path, image, registration


def test_registration_preserves_source_face_size_and_floor(source):
    directory, image, registration = source
    pose = events.load_poses(registration, directory)["stand"]
    assert events._occupied(pose)[3] == 232
    assert pose.pixelColor(146, 111) == QColor(240, 170, 140)
    assert pose.pixelColor(146, 90) == QColor(240, 170, 140)
    assert events._rgba(image) == events._rgba(QImage(str(directory / "source.png")))


def test_geometric_cycle_moves_in_both_directions_without_redrawing(source):
    directory, _, registration = source
    before = (directory / "source.png").read_bytes()
    images, data, screen = events.assemble(registration, directory)
    assert len(images) == 16
    assert screen is None
    assert events._rgba(images["ev_dance_04"]) != events._rgba(images["ev_dance_12"])
    assert data["aliases"] == {"girl.celebrate": "dance"}
    assert sum(data["clips"]["dance"]["durations"]) == 800
    assert (directory / "source.png").read_bytes() == before


def test_native_frames_are_distinct_cells_with_identity_registration(source):
    directory, _, registration = source
    _, data, _ = events.assemble(registration, directory)
    rectangles = [frame["rect"] for frame in data["frames"].values()]
    assert len({tuple(rect) for rect in rectangles}) == len(rectangles)
    for frame in data["frames"].values():
        assert frame["scale"] == 1
        assert frame["anchor"] == frame["target"] == [128, 232]


def test_hand_contact_uses_same_rotation_translation_as_authored_pixels(source):
    directory, _, registration = source
    recipe = registration["motions"]["dance"]
    recipe.update({"interaction_contact": [138, 180], "pivot": [128, 180],
                   "angle": 90, "dx": 3, "dy": -2})
    # Smaller angle keeps this fixture image within its canvas; the point helper
    # verifies a right angle independently of raster clipping.
    assert events.move_contact([138, 180], angle=90, dx=3, dy=-2) == pytest.approx([131, 188])
    recipe["angle"] = 3
    _, data, _ = events.assemble(registration, directory)
    contacts = data["clips"]["dance"]["interaction_contacts"]
    assert len(contacts) == len(data["clips"]["dance"]["frames"])
    assert contacts[0] == [138, 180]
    assert contacts[4] == pytest.approx(events.move_contact([138, 180], angle=3, dx=3, dy=-2))
    assert contacts[12] == pytest.approx(events.move_contact([138, 180], angle=-3, dx=-3, dy=2))


def test_leg_swing_keeps_head_torso_and_contact_pixels_exact(source):
    _, image, _ = source
    left = events.swing_legs(image, [[100, 204, 24, 28], [131, 204, 24, 28]], .8)
    right = events.swing_legs(image, [[100, 204, 24, 28], [131, 204, 24, 28]], -.8)
    assert events._rgba(left.copy(0, 0, 256, 204)) == events._rgba(image.copy(0, 0, 256, 204))
    assert events._rgba(right.copy(0, 0, 256, 204)) == events._rgba(image.copy(0, 0, 256, 204))
    assert events._rgba(left) != events._rgba(right)


def test_all_49_user_expressions_receive_own_full_body_and_portrait(source):
    directory, _, registration = source
    for index in range(49):
        definition = deepcopy(registration["poses"]["stand"])
        registration["poses"][f"expression_{index:02d}"] = definition
    registration["expressions"] = {"body": "stand"}
    images, data, _ = events.assemble(registration, directory)
    for index in range(49):
        assert f"ev_emotion_{index:02d}" in images
        assert f"ev_portrait_{index:02d}" in images
        assert data["clips"][f"emotion_{index:02d}"]["frames"] == [f"ev_emotion_{index:02d}"]
    assert data["aliases"]["girl.cry"] == "emotion_18"
    assert data["aliases"]["girl.portrait_angry"] == "portrait_23"
    assert data["aliases"]["girl.portrait_talk"] == "portrait_00"


def test_surface_requires_authored_entry_and_reverses_exit_contacts(source):
    directory, _, registration = source
    registration["poses"]["seat"] = deepcopy(registration["poses"]["stand"])
    registration["poses"]["stand"]["seat_contact"] = [128, 180]
    registration["poses"]["seat"]["seat_contact"] = [128, 184]
    registration["screen"] = {"pose": "seat", "legs": [[100, 204, 24, 28], [131, 204, 24, 28]],
                              "contact": [128, 184], "entry": ["stand", "seat"]}
    images, data, screen = events.assemble(registration, directory)
    variant = screen["variants"]["default"]
    assert len(variant["frames"]) == 24
    assert variant["contact"] == [128, 184]
    enter, exit_clip = [variant["transitions"][name] for name in ("enter", "exit")]
    assert enter["frames"] == exit_clip["frames"][::-1]
    assert enter["contacts"] == exit_clip["contacts"][::-1]
    assert data["aliases"]["girl.edge_sit"] == "surface_seated"
    assert len(images) == 42
    registration["screen"]["entry"] = ["seat"]
    with pytest.raises(ValueError, match="transition"):
        events.assemble(registration, directory)


@pytest.mark.parametrize("change,match", [
    ({"rect": [-1, 0, 256, 256]}, "rectangle"),
    ({"rect": [0, 0, 257, 256]}, "rectangle"),
    ({"face": [0, 0, 0, 40]}, "Face"),
    ({"face_height": -1}, "scale"),
    ({"target": [128, 300]}, "clips"),
])
def test_invalid_registration_rejected(source, change, match):
    directory, _, registration = source
    registration["poses"]["stand"].update(change)
    with pytest.raises(ValueError, match=match):
        events.load_poses(registration, directory)


def test_package_cannot_reach_outside_own_event_sources(source):
    directory, _, registration = source
    registration["sources"]["own"] = "../foreign.png"
    with pytest.raises(ValueError, match="inside"):
        events.load_poses(registration, directory)


def test_alpha_cleanup_removes_only_approved_dust_threshold():
    image = QImage(4, 1, QImage.Format.Format_RGBA8888)
    for x, alpha in enumerate((0, 7, 8, 255)):
        image.setPixelColor(x, 0, QColor(200, 20, 30, alpha))
    cleaned = events.clean_alpha(image)
    assert [cleaned.pixelColor(x, 0).alpha() for x in range(4)] == [0, 0, 8, 255]
    assert cleaned.pixelColor(2, 0) == image.pixelColor(2, 0)
    assert cleaned.pixelColor(3, 0) == image.pixelColor(3, 0)
    assert image.pixelColor(1, 0).alpha() == 7


def test_measured_exclusion_removes_neighbor_without_dropping_own_icon(source):
    directory, image, registration = source
    painter = QPainter(image)
    painter.fillRect(2, 10, 3, 8, QColor("red"))
    painter.fillRect(190, 14, 9, 9, QColor("yellow"))
    painter.end()
    assert image.save(str(directory / "source.png"))
    definition = registration["poses"]["stand"]
    definition["lock_face_x"] = False
    definition["exclude"] = [[2, 10, 3, 8]]
    result = events.load_poses(registration, directory)["stand"]
    assert result.pixelColor(3, 12).alpha() == 0
    assert result.pixelColor(194, 18) == QColor("yellow")
    assert QImage(str(directory / "source.png")).pixelColor(3, 12) == QColor("red")


@pytest.mark.parametrize("exclusion", [[-1, 0, 2, 3], [255, 0, 2, 3],
                                       [0, 0, 0, 2], [0, 0, 2.5, 2]])
def test_exclusions_cannot_overrun_measured_cell(source, exclusion):
    directory, _, registration = source
    registration["poses"]["stand"]["exclude"] = [exclusion]
    with pytest.raises(ValueError, match="Exclusion rectangle"):
        events.load_poses(registration, directory)


def test_authored_getup_sequence_preserves_order_and_timing(source):
    directory, _, registration = source
    registration["poses"]["seated"] = deepcopy(registration["poses"]["stand"])
    registration["motions"]["getup"] = {
        "pose": "seated", "sequence": ["seated", "stand"], "durations": [200, 140],
        "aliases": ["girl.get_up"]}
    images, data, _ = events.assemble(registration, directory)
    clip = data["clips"]["getup"]
    assert clip["loop"] is False
    assert clip["durations"] == [200, 140]
    assert len(clip["frames"]) == 2
    assert data["aliases"]["girl.get_up"] == "getup"
    assert all(key in images for key in clip["frames"])


def test_rebuild_is_deterministic_and_validate_detects_stale_data(source):
    directory, _, registration = source
    (directory / "registration.json").write_text(json.dumps(registration), encoding="utf-8")
    events.prepare(directory)
    expected = (directory / "poses.png").read_bytes()
    events.prepare(directory, check=True)
    events.prepare(directory)
    assert (directory / "poses.png").read_bytes() == expected
    (directory / "animation.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Stale"):
        events.prepare(directory, check=True)
