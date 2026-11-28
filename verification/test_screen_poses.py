"""Edge sitting art contracts and independently distributed character poses."""

import hashlib
import importlib.util
import json
import math
import shutil
import sys
from types import SimpleNamespace

from PIL import Image
import pytest
from PySide6.QtGui import QImage

from test_mouse_hold import QApplication, ROOT


@pytest.fixture(scope="module")
def poses():
    application = QApplication.instance() or QApplication([])
    name = "app.screen_poses"
    spec = importlib.util.spec_from_file_location(name, ROOT / "app/screen_poses.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    yield module
    application.processEvents()


def pixels(frame):
    image = frame.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return image.constBits().tobytes()


class AlphaFrame:
    """Retain an explicit RGBA stride, including nontransparent padding."""

    def __init__(self, rows, padding=0):
        width, height = len(rows[0]), len(rows)
        stride = width * 4 + padding
        self.data = bytearray([255] * (stride * height))
        for y, row in enumerate(rows):
            for x, alpha in enumerate(row):
                self.data[y * stride + x * 4 + 3] = alpha
        self.image = QImage(self.data, width, height, stride, QImage.Format.Format_RGBA8888)

    def toImage(self):
        return self.image

    def width(self):
        return self.image.width()

    def height(self):
        return self.image.height()


def reference_occupancy(frames, contacts):
    extent = above = below = 0.0
    for frame, (cx, cy) in zip(frames, contacts):
        image = frame.toImage()
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixelColor(x, y).alpha() > 20:
                    extent = max(extent, cx - x, x + 1 - cx)
                    above = max(above, cy - y)
                    below = max(below, y + 1 - cy)
    return 2 * extent, above, below


@pytest.mark.parametrize("padding", [0, 4, 12])
def test_visible_occupancy_matches_pixels_with_threshold_padding_and_contacts(poses, padding):
    frames = (AlphaFrame([[0, 20, 21, 0, 0], [0, 0, 0, 255, 0], [20] * 5], padding),
              AlphaFrame([[0] * 5, [21, 0, 0, 0, 21], [0] * 5], padding))
    contacts = ((3.75, .5), (.25, 4.5))
    assert poses._visible_geometry(frames, contacts) == reference_occupancy(frames, contacts)
    cycle = poses.PoseSet(frames, (3.75, .5))
    assert cycle.geometry == (7.5, .5, 1.5)
    assert cycle.frame_geometry(0) == reference_occupancy(frames[:1], (cycle.pelvis,))


def test_empty_and_threshold_only_frames_do_not_add_visible_occupancy(poses):
    frame = AlphaFrame([[0, 1, 7, 20], [20, 0, 20, 0]], padding=8)
    assert poses._visible_geometry((frame,), ((1, 1),)) == (0, 0, 0)
    # Keep the existing whole-cycle empty result; package loading rejects it.
    assert poses.PoseSet((frame,), (1, 1)).geometry == (-2, -1, -1)


@pytest.mark.parametrize("start,end", [(0, .25), (.25, .75), (.5, None), (.6, .6), (100, None)])
def test_transition_ranges_match_pixel_union_with_individual_contacts(poses, start, end):
    frames = tuple(AlphaFrame([[0, 21, 0], [255, 0, 20]], padding=4) for _ in range(4))
    contacts = ((0, 0), (1.25, 1), (2, 2), (3, .5))
    clip = poses.Transition(frames, contacts, 4)
    first = min(3, int(start * 4))
    last = 3 if end is None else min(3, max(first, math.ceil(end * 4) - 1))
    assert clip.geometry_for(start, end) == reference_occupancy(frames[first:last + 1], contacts[first:last + 1])


def test_overlapping_transition_ranges_scan_each_frame_only_once(poses, monkeypatch):
    frames = tuple(AlphaFrame([[0, 21, 0], [255, 0, 20]]) for _ in range(4))
    contacts = ((0, 0), (1.25, 1), (2, 2), (3, .5))
    clip = poses.Transition(frames, contacts, 4)
    scanned = []
    original = poses._alpha_bounds

    def measure(frame):
        scanned.append(frame)
        return original(frame)

    monkeypatch.setattr(poses, '_alpha_bounds', measure)
    assert clip.geometry_for(0, .5) == reference_occupancy(frames[:2], contacts[:2])
    assert clip.geometry_for(.25, .75) == reference_occupancy(frames[1:3], contacts[1:3])
    assert clip.geometry == reference_occupancy(frames, contacts)
    assert clip.geometry_for(.25, .5) == reference_occupancy(frames[1:2], contacts[1:2])
    assert scanned == list(frames)


@pytest.mark.parametrize("identity,preset", [
    ("classic", "default"), ("version2", "default"),
    ("version2", "outfit_03"), ("version2", "outfit_04"),
])
def test_every_shipped_model_and_costume_has_own_leg_cycle(poses, identity, preset):
    loader = SimpleNamespace(character=identity, preset=preset)
    cycle = poses.poses_for(loader)
    assert cycle is not None and len(cycle.frames) == 6
    assert poses.poses_for(loader) is cycle
    hashes = {hashlib.sha256(pixels(cycle.frame((index + .1) / 6))).hexdigest() for index in range(6)}
    assert len(hashes) == 6
    assert cycle.contact(0) == (100, 116)
    assert cycle.contact(.7) == (100, 116)
    width, above, below = cycle.geometry
    assert 45 < width < 100 and 70 < above < 85 and 15 < below < 44
    # Real leg changes beneath a fixed pelvis, not whole-sprite rocking.
    lower = {hashlib.sha256(pixels(frame.copy(0, 116, 200, 44))).hexdigest() for frame in cycle.frames}
    assert len(lower) == 6
    assert pixels(cycle.frame(0)) == pixels(cycle.frame(1))
    assert cycle.frame(.2, 1.25).width() == 250
    assert cycle.contact(.2, 1.25, -1) == (125, 145)
    assert pixels(cycle.frame(.2, facing=-1)) != pixels(cycle.frame(.2))


def test_unknown_costume_does_not_borrow_default_or_foreign_model(poses):
    assert poses.poses_for(SimpleNamespace(character="version2", preset="missing")) is None
    assert poses.poses_for(SimpleNamespace(character="unknown", preset="default")) is None


def test_loader_preset_change_invalidates_pose_cache(poses):
    loader = SimpleNamespace(character="version2", preset="default")
    hoodie = poses.poses_for(loader)
    loader.preset = "outfit_04"
    assert poses.poses_for(loader) is not hoodie
    loader.preset = "uninstalled"
    assert poses.poses_for(loader) is None


@pytest.fixture
def external(tmp_path):
    package = tmp_path / "robot"
    package.mkdir()
    (package / "animations.json").write_text("{}", encoding="utf-8")
    frames = []
    # Independent package fixture pixels are test-only, not production artwork.
    for index, color in enumerate(((255, 0, 0, 255), (0, 0, 255, 255))):
        file = package / f"frame{index}.png"
        image = Image.new("RGBA", (40, 40))
        image.paste(color, (10, 5, 30, 35))
        image.save(file)
        frames.append(file.name)
    definition = {"canvas": [40, 40], "contact": [20, 25], "fps": 4, "frames": frames}
    profile = {"id": "robot", "screen_poses": {"variants": {"default": definition}}}
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    loader = SimpleNamespace(character="robot", preset="default", manifest_path=package / "animations.json")
    return package, definition, profile, loader


def test_external_package_works_without_any_builtin_poses(poses, external, monkeypatch):
    package, definition, profile, loader = external
    monkeypatch.setattr(poses, "resource_path", lambda path: pytest.fail("External model read builtin resource"))
    cycle = poses.poses_for(loader)
    assert cycle is not None and cycle.geometry == (20, 20, 10)
    assert cycle.contact(0) == (20, 25)
    assert pixels(cycle.frame(0)) != pixels(cycle.frame(.3))
    (package / "nested").mkdir()
    (package / "nested/poses.json").write_text(json.dumps(profile["screen_poses"]), encoding="utf-8")
    profile["screen_poses"] = "nested/poses.json"
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    loader._screen_poses_cache = None
    assert poses.poses_for(loader) is not None


@pytest.mark.parametrize("change", [
    {"frames": ["../outside.png", "frame1.png"]}, {"frames": ["frame0.png"]},
    {"canvas": [40, 39]}, {"canvas": [True, 40]}, {"contact": [41, 25]},
    {"fps": float("nan")}, {"fps": 0}, {"fps": 10**400}, {"contact": [float("inf"), 25]},
])
def test_invalid_external_pose_is_unavailable(poses, external, change):
    package, definition, profile, loader = external
    definition.update(change)
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    assert poses.poses_for(loader) is None


def test_empty_png_is_unavailable(poses, external):
    package, definition, profile, loader = external
    Image.new("RGBA", (40, 40)).save(package / "frame0.png")
    assert poses.poses_for(loader) is None


def test_external_manifest_reference_cannot_escape_package(poses, external):
    package, definition, profile, loader = external
    profile["screen_poses"] = "../outside.json"
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    assert poses.poses_for(loader) is None


def test_authored_source_and_packing_provenance_preserved():
    registry = json.loads((ROOT / "_internal/data/screen_poses.json").read_text(encoding="utf-8"))
    for identity, profile in registry["profiles"].items():
        for preset, entry in profile["variants"].items():
            source = ROOT / "_internal/assets/screen_poses" / identity / preset / "authored.png"
            assert hashlib.sha256(source.read_bytes()).hexdigest() == entry["source"]["sha256"]
            assert len(entry["source"]["anchors"]) == 6


@pytest.mark.parametrize("identity,preset", [
    ("classic", "default"), ("version2", "default"),
    ("version2", "outfit_03"), ("version2", "outfit_04"),
])
def test_shipped_authored_transitions_have_own_art_and_contact_phases(poses, identity, preset):
    cycle = poses.poses_for(SimpleNamespace(character=identity, preset=preset))
    hashes = set()
    for kind in ("enter", "exit"):
        assert cycle.has_transition(kind)
        assert cycle.transition_duration(kind) == pytest.approx(4 / 6)
        clip = cycle.transitions[kind]
        assert len(clip.frames) == len(clip.contacts) == 4
        for index in range(4):
            age = (index + .1) / clip.fps
            frame = cycle.transition_frame(kind, age)
            assert (frame.width(), frame.height()) == (240, 240)
            hashes.add(hashlib.sha256(pixels(frame)).hexdigest())
        assert pixels(cycle.transition_frame(kind, -1)) == pixels(clip.frames[0])
        assert pixels(cycle.transition_frame(kind, cycle.transition_duration(kind))) == pixels(clip.frames[-1])
        assert pixels(cycle.transition_frame(kind, 10**308)) == pixels(clip.frames[-1])
        assert cycle.transition_contact(kind, 0) != cycle.transition_contact(kind, 10)
        width, above, below = cycle.transition_geometry(kind)
        assert 40 < width < 110 and 65 < above < 125 and 20 < below < 110
    assert len(hashes) == 8
    # From actual raised hands to the seated pelvis; leave ends on the feet.
    assert cycle.transition_contact("enter", 0)[1] < cycle.transition_contact("enter", 10)[1] - 30
    assert cycle.transition_contact("enter", 10)[1] == 116
    assert cycle.transition_contact("exit", 10)[1] > 140
    last = cycle.transitions["exit"].frames[-1].toImage()
    assert cycle.transition_geometry("exit", 3 / 6)[2] < 2
    assert last.hasAlphaChannel()


def _external_transition(definition):
    return {"canvas": definition["canvas"], "fps": definition["fps"],
            "frames": definition["frames"], "contacts": [[20, 25], [15, 20]]}


def test_external_once_only_contacts_scaled_mirrored_without_advancing(poses, external):
    package, definition, profile, loader = external
    definition["transitions"] = {"enter": _external_transition(definition)}
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    cycle = poses.poses_for(loader)
    assert cycle.has_transition("enter") and not cycle.has_transition("exit")
    assert cycle.transition_geometry("enter") == (30, 20, 15)
    assert cycle.transition_geometry("enter", 0, .25) == (20, 20, 10)
    assert cycle.transition_geometry("enter", .25, .5) == (30, 15, 15)
    assert cycle.transition_geometry("enter", .25) == (30, 15, 15)
    assert cycle.transition_geometry("enter", 10**308) == (30, 15, 15)
    assert cycle.transition_duration("enter") == .5
    first, last = cycle.transition_frame("enter", 0), cycle.transition_frame("enter", .25)
    assert pixels(first) != pixels(last)
    for _ in range(10):
        assert pixels(cycle.transition_frame("enter", 0)) == pixels(first)
        assert pixels(cycle.transition_frame("enter", 100)) == pixels(last)
    scaled = cycle.transition_frame("enter", .25, 1.013, -1)
    assert scaled.width() == 41
    assert cycle.transition_contact("enter", .25, 1.013, -1) == (41 - 15 * 41 / 40, 20 * 41 / 40)
    assert cycle.transition_frame("exit", 0) is None
    assert cycle.transition_contact("exit", 0) is None
    assert cycle.transition_duration("exit") == 0
    assert cycle.transition_geometry("exit") is None


@pytest.mark.parametrize("change", [
    {"contacts": [[20, 25]]}, {"contacts": [[20, 25], [True, 20]]},
    {"contacts": [[20, 25], [41, 20]]}, {"contacts": [[20, 25], [15, float("inf")]]},
    {"frames": ["../outside.png", "frame1.png"]}, {"frames": []},
    {"canvas": [40, 39]}, {"fps": 0}, {"fps": 10**400},
])
def test_bad_external_transition_does_not_discard_valid_cycle_or_other_transition(poses, external, change):
    package, definition, profile, loader = external
    invalid = _external_transition(definition)
    invalid.update(change)
    definition["transitions"] = {"enter": invalid, "exit": _external_transition(definition)}
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    cycle = poses.poses_for(loader)
    assert cycle is not None and len(cycle.frames) == 2
    assert not cycle.has_transition("enter") and cycle.has_transition("exit")


def test_empty_external_transition_does_not_discard_leg_cycle(poses, external):
    package, definition, profile, loader = external
    Image.new("RGBA", (40, 40)).save(package / "empty.png")
    transition = _external_transition(definition)
    transition["frames"] = ["empty.png", "frame1.png"]
    definition["transitions"] = {"enter": transition}
    (package / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
    cycle = poses.poses_for(loader)
    assert cycle is not None and not cycle.has_transition("enter")


def test_legacy_external_cycle_does_not_need_transitions(poses, external):
    cycle = poses.poses_for(external[-1])
    assert cycle is not None and not cycle.has_transition("enter")
    assert cycle.transition_frame("enter", 0) is None


@pytest.mark.parametrize("age,scale", [(float("nan"), 1), (float("inf"), 1), (0, 0), (0, -1), (0, float("nan"))])
def test_transition_rejects_invalid_age_or_scale(poses, age, scale):
    cycle = poses.poses_for(SimpleNamespace(character="version2", preset="default"))
    with pytest.raises(ValueError):
        cycle.transition_frame("enter", age, scale)


def test_transition_range_rejects_invalid_bounds(poses):
    cycle = poses.poses_for(SimpleNamespace(character="version2", preset="default"))
    for start, end in ((float("nan"), None), (0, float("inf")), (1, .5)):
        with pytest.raises(ValueError):
            cycle.transition_geometry("enter", start, end)


def test_authored_transition_sources_and_measurements_are_retained():
    registry = json.loads((ROOT / "_internal/data/screen_poses.json").read_text(encoding="utf-8"))
    for identity, profile in registry["profiles"].items():
        for preset, entry in profile["variants"].items():
            source = ROOT / "_internal/assets/screen_poses" / identity / preset / "transitions"
            provenance = entry["transition_source"]
            assert hashlib.sha256((source / "authored.png").read_bytes()).hexdigest() == provenance["sha256"]
            assert hashlib.sha256((source / "standing_authored.png").read_bytes()).hexdigest() == provenance["standing_sha256"]
            assert len(provenance["authored_anchors"]) == len(provenance["anchors"]) == 8
            assert len(provenance["standing_anchors"]) == 2
            assert provenance["contact_roles"] == ["hands", "hands", "hands", "pelvis", "pelvis", "hands", "feet", "feet"]


# This feature adds clips; the existing leg cycles are deliberately immutable.
ORIGINAL_LEG_FRAME_SHA256 = {
    "_internal/assets/screen_poses/classic/default/frame_00.png": "07dbdca246208d7c17ca08bd3f3fa04cd3454930241fe9e2c84adaddcebbae2f",
    "_internal/assets/screen_poses/classic/default/frame_01.png": "6c819b026496786b3886d388f1fbb8c73dbd5da6e064d7fe107316829474462f",
    "_internal/assets/screen_poses/classic/default/frame_02.png": "581710dfc87e8ea3c9de53029d32025bf962b87fe143ae54346485db397261fc",
    "_internal/assets/screen_poses/classic/default/frame_03.png": "b682c3dbde60d75e908e5cc204792733a77393b7a10b48c9409d05ffdd19d403",
    "_internal/assets/screen_poses/classic/default/frame_04.png": "902c14968622ddbdcd8a0fb81e386cffb8fc77ad67ddff1a3064c1d71ac86a12",
    "_internal/assets/screen_poses/classic/default/frame_05.png": "051068107973f50088d965ece877b6577c246d35caa9d5959e7080570ae27616",
    "_internal/assets/screen_poses/version2/default/frame_00.png": "b3a42d87b58c1ad0b841636720d68773bd0b7f79382098590bfd05bdf24fe30c",
    "_internal/assets/screen_poses/version2/default/frame_01.png": "0a9995f23c9984283717fa775fb3a8fc80a514bad5f6f4bfe6b1e2e4698db958",
    "_internal/assets/screen_poses/version2/default/frame_02.png": "6ecd18a5b68650da9d67a08ef8a557ccbde36a873b43aedb12f7b2172a666abe",
    "_internal/assets/screen_poses/version2/default/frame_03.png": "ff210ac4bff894c525f009197b540b8e92587d944617c15a1f200af5bb7fef4f",
    "_internal/assets/screen_poses/version2/default/frame_04.png": "5678e18f154c39e0a3b74559cb482b37d7803c816e6353a4554d9a680adedb1a",
    "_internal/assets/screen_poses/version2/default/frame_05.png": "ec923e650b62e47af38927440a7873cca0df30da886e03edf59e8f93fd1fad06",
    "_internal/assets/screen_poses/version2/outfit_03/frame_00.png": "a1244b0ffc9d3fd96e4e0613e18cf4051947dc30b6688bfde8510bf59a3dfa6a",
    "_internal/assets/screen_poses/version2/outfit_03/frame_01.png": "655b7a5a58a90f28de934d265f6aec0d7bc5c48fa5dc599c6616497898cd7c12",
    "_internal/assets/screen_poses/version2/outfit_03/frame_02.png": "b27744ddf360fa630fee43ce2a8179215579ce74b8a31ad29630848be2b802a0",
    "_internal/assets/screen_poses/version2/outfit_03/frame_03.png": "c7c490870f5fd9a277791b245a000f91c437155820947a708770cee08eac0438",
    "_internal/assets/screen_poses/version2/outfit_03/frame_04.png": "ad2b420c0819f312100f5d600eae204bb119e3168348d2b82bd62b1b6f46f594",
    "_internal/assets/screen_poses/version2/outfit_03/frame_05.png": "961cc0e995ab5c04e67890239f3d7627ed24642f70ddf4e4e5cefef508009b21",
    "_internal/assets/screen_poses/version2/outfit_04/frame_00.png": "ec70e294a6399e42809da95accd1ef2a9871e56e165eb9eba7567472121baf09",
    "_internal/assets/screen_poses/version2/outfit_04/frame_01.png": "6338a19de0267ec07ef338792d214e85e2f613d4eab9b4218c4b41aa44588f88",
    "_internal/assets/screen_poses/version2/outfit_04/frame_02.png": "b2e71cde2c94490bf0a1c4709dda71f4a9b580d04f75240b1f4f538519f92431",
    "_internal/assets/screen_poses/version2/outfit_04/frame_03.png": "c531a375a14925aa43b094798f2a7fc3ba203ab434f16c35e3d5bc2ba6f7a33e",
    "_internal/assets/screen_poses/version2/outfit_04/frame_04.png": "2ef45c1a698f500b4a7a98ebc0f0b7a72a553e08e0c07547268d110fe694166e",
    "_internal/assets/screen_poses/version2/outfit_04/frame_05.png": "59a6b24c13711f6bac10aab9ba5c6c5dc9523f6d222c990ed531a4f4b6dc5316"
}


def test_existing_twenty_four_leg_frames_remain_byte_identical():
    for path, expected in ORIGINAL_LEG_FRAME_SHA256.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("identity,preset", [
    ("classic", "default"), ("version2", "default"),
    ("version2", "outfit_03"), ("version2", "outfit_04"),
])
def test_transition_packer_reproduces_pngs_and_preserves_leg_cycles(tmp_path, monkeypatch, identity, preset):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    spec = importlib.util.spec_from_file_location("install_screen_poses", ROOT / "tools/install_screen_poses.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source_manifest = ROOT / "_internal/data/screen_poses.json"
    registry = json.loads(source_manifest.read_text(encoding="utf-8"))
    manifest = tmp_path / "_internal/data/screen_poses.json"
    manifest.parent.mkdir(parents=True)
    shutil.copyfile(source_manifest, manifest)
    old = registry["profiles"][identity]["variants"][preset]
    for path in old["frames"]:
        target = tmp_path / "_internal" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "_internal" / path, target)
    source = ROOT / "_internal/assets/screen_poses" / identity / preset / "transitions"
    measurements = old["transition_source"]
    module.install_transitions(source / "authored.png", source / "standing_authored.png", identity, preset,
                               measurements["authored_anchors"], measurements["standing_anchors"],
                               measurements["standing_height"], root=tmp_path)
    rebuilt = json.loads(manifest.read_text(encoding="utf-8"))
    assert rebuilt == registry
    for path in old["frames"] + [p for clip in old["transitions"].values() for p in clip["frames"]]:
        assert (tmp_path / "_internal" / path).read_bytes() == (ROOT / "_internal" / path).read_bytes()

