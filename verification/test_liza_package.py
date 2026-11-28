"""Native Liza package retains reviewed frames, timing and independent resources."""

import importlib.util
import json
import sys

from PIL import Image
import pytest

from test_mouse_hold import ROOT
from test_character_profiles import _profiles


spec = importlib.util.spec_from_file_location("install_liza", ROOT / "tools/install_liza.py")
installer = importlib.util.module_from_spec(spec)
# The script's sibling registration helper is also used by existing installers.
sys.path.insert(0, str(ROOT / "tools"))
spec.loader.exec_module(installer)


REQUIRED_EVENTS = {
    'girl.sit_edge', 'girl.phone', 'girl.draw', 'girl.read', 'girl.yawn',
    'girl.celebrate', 'girl.climb_wall', 'girl.hang_two_hands', 'girl.hang_one_hand',
    'girl.cling_left', 'girl.cling_right', 'girl.peek_top', 'girl.hide', 'girl.drag_surprise',
    'girl.dragged_by_cursor', 'girl.fall_loop', 'girl.hard_land', 'girl.pancake',
    'girl.get_up', 'girl.dizzy_recover', 'girl.edge_sit', 'girl.sleep_edge',
    'girl.wake_edge', 'girl.wave', 'girl.greet', 'girl.drink', 'girl.cry',
    'girl.angry', 'girl.happy', 'girl.shy', 'girl.love',
    'girl.slide_down', 'girl.lie_edge', 'girl.reach_for_cursor', 'girl.grab_cursor',
    'girl.spin_on_cursor', 'girl.swing_left', 'girl.swing_right', 'girl.crouch',
    'girl.run_to_cursor', 'girl.sneak', 'girl.wall_hit', 'girl.wall_punch',
    'girl.stop_skid', 'girl.talk_start', 'girl.talk_loop', 'girl.talk_end',
}


def resolve(clips, aliases, name):
    """Demand an explicit package clip/alias; never accept idle fallback."""
    seen = set()
    while name not in clips:
        assert name in aliases and name not in seen, f'Missing own Liza clip: {name}'
        seen.add(name)
        name = aliases[name]
    return name, clips[name]


def test_liza_is_discoverable_and_independent_without_builtin_models(tmp_path):
    package = tmp_path / "characters/liza"
    installer.install(package)
    installed = _profiles().discover_characters(tmp_path)
    assert set(installed) == {"liza"}
    assert installed["liza"]["package_path"] == package
    from app.animation_manifest import read_manifest
    clips, aliases = read_manifest(package / "animations.json")
    source = installer.read_json(installer.SOURCE / 'animation.json')
    assert set(clips) == {f'girl.{name}' for name in source['clips']}
    assert {f"girl.{name}_{side}" for name in ("face_user", "return_user", "user_tilt")
            for side in ("left", "right")} <= clips.keys()
    for alias, target in {"girl.idle_front": "girl.idle_right",
                          "girl.walk_loop": "girl.walk_right",
                          "girl.run_loop": "girl.run_right"}.items():
        assert aliases[alias] == target
    for clip in clips.values():
        assert clip.canvas == (256, 256) and clip.anchor == (128, 232)
        assert clip.normalized_images
        for frame in clip.frames:
            assert (package / frame.image).is_file()
            assert (package / frame.image).resolve().is_relative_to(package.resolve())
            assert frame.duration_ms > 0
    assert not any((package / "profile.json").read_text(encoding="utf-8").find(key) >= 0
                   for key in ("version2", "classic"))
    idle_name, _ = resolve(clips, aliases, 'girl.idle_front')
    for name in REQUIRED_EVENTS:
        resolved, clip = resolve(clips, aliases, name)
        assert resolved != idle_name and 'idle' not in resolved, name
        assert clip.frames, name
    for index in range(49):
        for prefix in ('emotion', 'portrait'):
            name = f'girl.{prefix}_{index:02}'
            assert name in clips, f'Every supplied expression requires its own clip: {name}'
            assert clips[name].frames
    profile = installer.read_json(package / 'profile.json')
    assert profile['dialogue'] == 'dialogue.json'
    dialogue_path = package / profile['dialogue']
    dialogue = installer.read_json(dialogue_path)
    assert dialogue == installer.read_json(installer.DIALOGUE_SOURCE)
    assert dialogue['speaker'] == 'Лиза'
    assert set(dialogue['lines']) == installer.DIALOGUE_GROUPS
    assert all(3 <= len(lines) <= 4 for lines in dialogue['lines'].values())
    assert dialogue_path.resolve().is_relative_to(package.resolve())
    declaration = profile['screen_poses']
    screen = (installer.read_json(package / declaration)
              if isinstance(declaration, str) else declaration)
    sitting = screen['variants']['default']
    assert sitting['canvas'] == [256, 256]
    assert len(sitting['contact']) == 2 and len(sitting['frames']) >= 2
    assert set(sitting['transitions']) == {'enter', 'exit'}
    sequences = [sitting, *sitting['transitions'].values()]
    for sequence in sequences:
        assert sequence['fps'] > 0 and len(sequence['frames']) >= 2
        for image in sequence['frames']:
            path = package / image
            assert path.resolve().is_relative_to(package.resolve()) and path.is_file()
    for transition in sitting['transitions'].values():
        assert len(transition['contacts']) == len(transition['frames'])


def test_installed_liza_matches_reviewed_frames_and_timing():
    source = json.loads((installer.SOURCE / "animation.json").read_text(encoding="utf-8"))
    assert f"{len(source['frames'])} RGBA frames" in installer.validate()
    manifest = json.loads((installer.PACKAGE / "animations.json").read_text(encoding="utf-8"))
    for name, authoring in source["clips"].items():
        clip = manifest["animations"][f"girl.{name}"]
        assert [frame["duration_ms"] for frame in clip["frames"]] == authoring["durations"]
        assert clip["loop"] == authoring["loop"]
        assert clip["fps"] == 20
    assert manifest["animations"]["girl.turn_left"]["frames"] == list(reversed(
        manifest["animations"]["girl.turn_right"]["frames"]))


def test_left_frames_are_exact_reflection_and_jump_retains_height():
    package = installer.PACKAGE / "frames"
    source = installer.read_json(installer.SOURCE / "animation.json")
    frames = source["frames"]
    checked = 0
    for name, definition in frames.items():
        if not definition.get("flip_x"):
            continue
        original = {key: value for key, value in definition.items() if key != "flip_x"}
        matches = [key for key, value in frames.items() if value == original]
        assert matches, f"Reflected frame lacks an original: {name}"
        with Image.open(package / f"{matches[0]}.png") as right:
            with Image.open(package / f"{name}.png") as left:
                assert right.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes() == left.tobytes()
        checked += 1
    assert checked > 0
    with Image.open(package / "h07.png") as airborne:
        assert airborne.getchannel("A").point(lambda a: 255 if a > 100 else 0).getbbox()[3] < 224


def test_reinstall_prunes_only_previously_referenced_direct_local_pngs(tmp_path):
    package = tmp_path / "characters/liza"
    frame_root = package / "frames"
    frame_root.mkdir(parents=True)
    obsolete = frame_root / "previous-generated.png"
    unknown = frame_root / "user-resource.png"
    nested = frame_root / "nested/previous-generated.png"
    nested.parent.mkdir()
    outside = tmp_path / "external.png"
    traversal = package / "traversal.png"
    for path in (obsolete, unknown, nested, outside, traversal):
        path.write_bytes(b"preserve except explicit obsolete direct PNG")
    sentinel = outside.read_bytes()
    installer.write_json(package / "animations.json", {
        "animations": {"old": {"frames": [
            {"image": "frames/previous-generated.png"},
            {"image": "frames/nested/previous-generated.png"},
            {"image": str(outside.resolve())},
            {"image": "frames/../traversal.png"},
        ]}},
    })
    installer.install(package)
    assert not obsolete.exists()
    assert unknown.is_file() and nested.is_file() and traversal.is_file()
    assert outside.read_bytes() == sentinel
    assert installer.validate(package)
    dialogue_bytes = (package / 'dialogue.json').read_bytes()
    installer.install(package)
    assert (package / 'dialogue.json').read_bytes() == dialogue_bytes
    assert unknown.is_file() and outside.read_bytes() == sentinel


def test_failed_validation_does_not_prune_previous_resources(tmp_path, monkeypatch):
    package = tmp_path / "characters/liza"
    (package / "frames").mkdir(parents=True)
    obsolete = package / "frames/old.png"
    obsolete.write_bytes(b"keep until successful validation")
    installer.write_json(package / "animations.json", {
        "animations": {"old": {"frames": [{"image": "frames/old.png"}]}},
    })

    def fail(*args):
        raise ValueError("Simulated failed validation")

    monkeypatch.setattr(installer, "validate", fail)
    with pytest.raises(ValueError, match="Simulated failed validation"):
        installer.install(package)
    assert obsolete.read_bytes() == b"keep until successful validation"


def test_liza_defaults_exclude_legacy_scenes():
    profile = json.loads((installer.PACKAGE / "profile.json").read_text(encoding="utf-8"))
    defaults = profile["defaults"]
    assert profile["id"] == "liza" and profile["label"] == "Лиза"
    for name in ("enable_pigeons", "enable_snow", "enable_npc_chase", "enable_guard_event", "enable_boss_cameo"):
        assert defaults[name] is False
    assert defaults["allow_monitor_crossing"] is True


@pytest.mark.parametrize('version', [0, 2, True, '1', None])
def test_dialogue_rejects_unsupported_versions(version):
    dialogue = installer.read_json(installer.DIALOGUE_SOURCE)
    dialogue['version'] = version
    with pytest.raises(ValueError, match='version or speaker'):
        installer.validate_dialogue(dialogue)


@pytest.mark.parametrize('lines', [None, [], [''], ['  '], [7], ['<b>Привет</b>'],
                                  ['Привет\nПока'], [' Привет'], ['я' * 81]])
def test_dialogue_rejects_invalid_phrase_groups(lines):
    dialogue = installer.read_json(installer.DIALOGUE_SOURCE)
    dialogue['lines']['talk'] = lines
    with pytest.raises(ValueError, match='lines: talk'):
        installer.validate_dialogue(dialogue)


def test_dialogue_requires_all_authored_groups_and_own_speaker():
    dialogue = installer.read_json(installer.DIALOGUE_SOURCE)
    dialogue['lines'].pop('hold')
    with pytest.raises(ValueError, match='groups'):
        installer.validate_dialogue(dialogue)
    dialogue = installer.read_json(installer.DIALOGUE_SOURCE)
    dialogue['speaker'] = 'Someone else'
    with pytest.raises(ValueError, match='speaker'):
        installer.validate_dialogue(dialogue)


@pytest.mark.parametrize('relative', ['../dialogue.json', 'frames/../../dialogue.json', '', None])
def test_dialogue_resource_cannot_escape_package(tmp_path, relative):
    with pytest.raises(ValueError, match='dialogue'):
        installer._dialogue_path(tmp_path / 'liza', {'dialogue': relative})


def test_package_validation_detects_changed_dialogue(tmp_path):
    package = tmp_path / 'characters/liza'
    installer.install(package)
    dialogue_path = package / 'dialogue.json'
    dialogue = installer.read_json(dialogue_path)
    dialogue['lines']['talk'][0] = 'Подменённая реплика'
    installer.write_json(dialogue_path, dialogue)
    with pytest.raises(ValueError, match='differs from authored'):
        installer.validate(package)
