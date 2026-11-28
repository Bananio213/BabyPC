"""Finite activities must be accessible, continuous and physically cancellable."""

import importlib.util
import sys

import pytest
from PIL import Image
from PySide6.QtGui import QImage

from test_movement import assert_continuous_step, prepare, step
from test_reactions import (
    State,
    CharacterLoader,
    QApplication,
    companion as companion,
    install_reactions as install_reactions,
    pixels,
)
from test_mouse_hold import ROOT


@pytest.fixture(scope="session", autouse=True)
def install_activities(install_reactions):
    if "activity_extension" not in sys.modules:
        path = ROOT / "app" / "activities.py"
        spec = importlib.util.spec_from_file_location("activity_extension", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        module.install()
    module = sys.modules["activity_extension"]
    from app.simulation import Simulation

    command = Simulation.command
    module.install()
    assert Simulation.command is command
    return module


COMMANDS = (
    "activity_sit", "activity_phone", "activity_draw", "activity_read",
    "activity_yawn", "activity_dance", "activity_eat_snow",
    "activity_snowball", "activity_snow_fall",
)


@pytest.mark.parametrize("name", [
    "sit_edge", "phone", "draw", "read", "yawn", "celebrate",
    "eat_snow", "make_snowball", "throw_snowball", "scoop_snow",
    "play_in_snow", "pancake", "broom_swing_1", "broom_swing_2", "broom_swing_3",
])
@pytest.mark.parametrize("scale,facing", [(1, 1), (.75, -1), (1.25, 1)])
def test_every_native_move_uses_the_frame_anchor(
    companion, install_activities, install_reactions, monkeypatch, name, scale, facing,
):
    _, pet = companion
    if pet.config.character != "version2":
        pytest.skip("New padded artwork belongs to character 2")
    sim = pet.simulation
    girl = sim.girl
    pet.config.scale = scale
    girl.facing = facing
    girl.animation = "girl." + name
    sim.reaction.motion = install_reactions.Motion(
        [(girl.x, girl.y, girl.animation, 0, 20)], State.IDLE, 2,
    )
    pet.render(0)
    assert pet.players[id(girl)].name == girl.animation
    window = pet.windows[id(girl)]
    original_move = window.move
    moves = []

    def record_move(*position):
        moves.append(position)
        original_move(*position)

    monkeypatch.setattr(window, "move", record_move)
    before = girl.x, girl.y
    for _ in range(12):
        moves.clear()
        pet.render(1 / 60)
        clip = pet.players[id(girl)].clip
        anchor_x, anchor_y = clip.anchor
        if girl.facing < 0:
            anchor_x = clip.canvas[0] - anchor_x
        expected = (round(girl.x) - round(anchor_x * pet.config.scale),
                    round(girl.y) - round(anchor_y * pet.config.scale))
        assert moves and all(position == expected for position in moves), moves
        assert (girl.x, girl.y) == before, "Rendering must not move the physics actor"


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("elevated", [False, True])
def test_activity_plays_in_place_after_landing_and_finishes_standing(
    companion, install_activities, command, elevated,
):
    _, pet = companion
    sim = prepare(pet, elevated)
    origin = sim.girl.x, sim.girl.y
    if sim.config.character == "classic":
        assert not sim.command(command)
        assert (sim.girl.x, sim.girl.y) == origin
        return
    assert sim.command(command)
    assert (sim.girl.x, sim.girl.y) == origin
    poses = {name for name, _ in install_activities.ACTIVITIES[command][1]}
    seen = set()
    for _ in range(60 * 30):
        previous = sim.girl.x, sim.girl.y, sim.girl.vy
        step(pet)
        assert_continuous_step(sim, previous)
        assert sim.girl.x == origin[0], "Activities use her current location"
        seen.add(sim.girl.animation)
        if sim.girl.animation in poses:
            assert sim.girl.y == sim.bounds.bottom, "Land before playing a floor activity"
        if sim.reaction.motion is None:
            break
    else:
        pytest.fail("A finite activity must release the character")
    assert poses <= seen
    if elevated:
        assert "girl.fall_loop" in seen and "girl.get_up" in seen
    if command in install_activities.SEATED or command == "activity_snow_fall":
        assert "girl.get_up" in seen
    assert sim.state == State.IDLE
    assert sim.scene is None
    assert sim.girl.animation == "girl.idle_front"
    assert not sim.physical_busy
    assert not sim._scene_actors


@pytest.mark.parametrize("suspended", ["paused", "hidden"])
def test_activity_clock_and_pose_freeze_when_suspended(companion, suspended):
    controller, pet = companion
    sim = prepare(pet)
    if sim.config.character == "classic":
        return
    assert sim.command("activity_read")
    for _ in range(90):
        step(pet)
    motion = sim.reaction.motion
    before = motion.age, list(motion.segments), sim.elapsed
    if suspended == "paused":
        controller.paused = sim.paused = True
    else:
        controller.visible = False
    for _ in range(30):
        step(pet)
    assert (motion.age, motion.segments, sim.elapsed) == before
    if suspended == "paused":
        controller.paused = sim.paused = False
    else:
        controller.visible = True
    step(pet)
    assert motion.age > before[0]


def test_activity_respects_drag_priority_and_reset(companion):
    _, pet = companion
    sim = prepare(pet)
    if sim.config.character == "classic":
        return
    assert sim.command("activity_draw")
    motion = sim.reaction.motion
    assert sim.physical_busy
    assert not sim.command("activity_phone")
    assert not sim.command("run")
    assert sim.reaction.motion is motion
    pet.begin_drag(sim.girl.x, sim.girl.y - 40)
    assert sim.state == State.DRAGGED
    assert sim.reaction.motion is None
    assert not sim.command("activity_read")
    assert sim.command("reset")
    assert sim.state == State.IDLE
    assert not sim.physical_busy


def test_v2_snow_scene_approaches_and_uses_all_authored_poses(companion, install_activities):
    _, pet = companion
    sim = prepare(pet, elevated=True)
    if sim.config.character == "classic":
        return
    origin = sim.girl.x, sim.girl.y
    assert sim.command("snow")
    assert (sim.girl.x, sim.girl.y) == origin
    seen = set()
    for _ in range(60 * 35):
        previous = sim.girl.x, sim.girl.y, sim.girl.vy
        step(pet)
        assert_continuous_step(sim, previous)
        seen.add(sim.girl.animation)
        if sim.scene is None and sim.reaction.motion is None:
            break
    else:
        pytest.fail("Snow play must finish with a recovery")
    assert "girl.approach_snow" in seen
    assert {name for name, _ in install_activities.SNOW_SEQUENCE} <= seen
    assert not sim._scene_actors
    assert sim.state == State.IDLE


def test_activity_menu_commands_target_the_selected_character(companion):
    controller, pet = companion
    prepare(pet)
    menu = controller.create_menu(pet.slot)
    try:
        activities = [action.menu() for action in menu.actions() if action.text() == "Занятия"]
        if pet.config.character == "classic":
            assert not activities
            return
        assert len(activities) == 1
        submenu = activities[0]
        action = next(action for action in submenu.actions() if action.text() == "Почитать")
        action.trigger()
        assert pet.simulation.reaction.motion is not None
        assert any(segment[2] == "girl.read" for segment in pet.simulation.reaction.motion.segments)
    finally:
        menu.deleteLater()


def test_disabled_snow_blocks_individual_snow_activities(companion):
    _, pet = companion
    sim = prepare(pet)
    sim.config.enable_snow = False
    for command in ("activity_eat_snow", "activity_snowball", "activity_snow_fall"):
        assert not sim.command(command)
    assert sim.reaction.motion is None


def test_second_character_menu_does_not_change_first_character(companion):
    controller, first = companion
    prepare(first)
    second = controller.ensure_second()
    prepare(second)
    menu = controller.create_menu(1)
    try:
        activities = next(action.menu() for action in menu.actions() if action.text() == "Занятия")
        action = next(action for action in activities.actions() if action.text() == "Посмотреть телефон")
        origin = second.simulation.girl.x, second.simulation.girl.y
        action.trigger()
        assert first.simulation.reaction.motion is None
        assert second.simulation.reaction.motion is not None
        assert (second.simulation.girl.x, second.simulation.girl.y) == origin
        assert any(segment[2] == "girl.phone" for segment in second.simulation.reaction.motion.segments)
    finally:
        menu.deleteLater()


class ActivityRandom:
    """Force one passive choice without changing the preserved director RNG."""

    def random(self):
        return 0

    def choice(self, candidates):
        assert "activity_read" in candidates
        return "activity_read"

    def uniform(self, lower, upper):
        assert (lower, upper) == (20, 40)
        return 30


def test_autonomous_idle_can_start_reading_without_menu_and_obeys_cooldown(companion):
    _, pet = companion
    sim = prepare(pet)
    if sim.config.character == "classic":
        return
    director = sim.director
    director._activity_rng = ActivityRandom()
    director.rng.choices = lambda *args, **kwargs: ["idle"]
    director.remaining = 0
    step(pet)
    assert sim.reaction.motion is not None
    assert any(segment[2] == "girl.read" for segment in sim.reaction.motion.segments)
    next_at = director._activity_next_at
    assert next_at == sim.elapsed + 30
    elapsed = sim.elapsed
    for _ in range(60 * 20):
        step(pet)
        if sim.reaction.motion is None:
            break
    assert sim.reaction.motion is None
    assert elapsed < sim.elapsed < next_at
    sim._set(State.IDLE, 10000)
    director.remaining = 0
    assert director.update(0, sim) == "idle"


@pytest.mark.parametrize("choice", ["guards", "cling_left", "cling_right", "hang", "walk"])
def test_passive_routing_preserves_original_physical_and_event_choices(companion, choice):
    _, pet = companion
    sim = prepare(pet)
    director = sim.director
    director.rng.choices = lambda *args, **kwargs: [choice]
    director.remaining = 0
    assert director.update(0, sim) == choice
    assert not hasattr(director, "_activity_rng")


def test_classic_idle_and_sit_choices_remain_unchanged(companion):
    _, pet = companion
    sim = prepare(pet)
    if sim.config.character != "classic":
        return
    for choice in ("idle", "sit"):
        sim.director.rng.choices = lambda *args, choice=choice, **kwargs: [choice]
        sim.director.cooldowns.clear()
        sim.director.remaining = 0
        assert sim.director.update(0, sim) == choice
        assert not hasattr(sim.director, "_activity_rng")


def test_passive_rng_is_deterministic_and_does_not_consume_original_rng(companion):
    import random

    _, pet = companion
    sim = prepare(pet)
    if sim.config.character == "classic":
        return
    rng = sim.director.rng
    rng.choices = lambda *args, **kwargs: ["idle"]
    rng.uniform = lambda *args: 1
    expected_state = rng.getstate()
    sim.director.remaining = 0
    sim.director.update(0, sim)
    assert rng.getstate() == expected_state
    expected = random.Random()
    expected.setstate(expected_state)
    if expected.random() < .45:
        selected = expected.choice(list(sys.modules["activity_extension"].PASSIVE_ACTIVITIES))
        assert sim.director._last_activity == selected
        assert sim.director._activity_next_at == sim.elapsed + expected.uniform(20, 40)
    else:
        assert not hasattr(sim.director, "_last_activity")


def test_autonomous_director_does_not_interrupt_an_activity(companion):
    _, pet = companion
    sim = prepare(pet)
    if sim.config.character != "version2":
        return
    assert sim.command("activity_phone")
    sim.director.remaining = 0
    sim.director.rng.choices = lambda *args, **kwargs: ["guards"]
    motion = sim.reaction.motion
    assert sim.director.update(1, sim) is None
    assert sim.reaction.motion is motion
    assert sim.director.remaining == 0


AUTHORED_ACTIVITIES = (
    "eat_snow", "make_snowball", "throw_snowball", "scoop_snow",
    "phone", "draw", "read", "yawn", "sit_edge", "play_in_snow",
    "pancake", "celebrate",
)


@pytest.mark.parametrize("pose", AUTHORED_ACTIVITIES)
def test_new_activity_art_has_distinct_complete_frames_and_transparent_gutters(pose):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader("version2")
    name = f"girl.{pose}"
    clip = loader.clip(name)
    assert len(clip.frames) >= 4
    assert len({frame.image for frame in clip.frames}) >= 4
    assert all("assets/activities_v2/" in frame.image for frame in clip.frames)
    assert clip.anchor == (160, 224)
    assert clip.canvas == (320, 240)
    for scale in (.7, 1, 1.6):
        for facing in (-1, 1):
            hashes = set()
            for index in range(len(clip.frames)):
                pixmap = loader.frame(name, index=index, scale=scale, facing=facing)
                hashes.add(pixels(pixmap))
                image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                rgba = Image.frombytes("RGBA", (image.width(), image.height()),
                                       image.constBits().tobytes())
                bounds = rgba.getchannel("A").getbbox()
                assert bounds is not None
                left, top, right, bottom = bounds
                assert 0 < left < right < pixmap.width(), f"{name}: side clipping"
                assert 0 < top < bottom < pixmap.height(), f"{name}: vertical clipping"
            assert len(hashes) >= 3, f"{name}: motion must change actual artwork"
    application.processEvents()


@pytest.mark.parametrize("command", COMMANDS + ("snow",))
def test_actual_menu_activity_playback_reaches_all_distinct_body_poses(
    companion, install_activities, command,
):
    controller, pet = companion
    sim = prepare(pet)
    if sim.config.character != "version2":
        return
    if command == "snow":
        title = "Снежные игры"
        expected = {name for name, _ in install_activities.SNOW_SEQUENCE
                    if name.removeprefix("girl.") in AUTHORED_ACTIVITIES}
    else:
        title, poses = install_activities.ACTIVITIES[command]
        expected = {name for name, _ in poses if name != "girl.ready_throw_snowball"}
    frames = {name: set() for name in expected}
    menu = controller.create_menu(pet.slot)
    origin = sim.girl.x, sim.girl.y
    try:
        activities = next(action.menu() for action in menu.actions() if action.text() == "Занятия")
        action = next(action for action in activities.actions() if action.text() == title)
        action.trigger()
        assert (sim.girl.x, sim.girl.y) == origin
        for _ in range(60 * 35):
            previous = sim.girl.x, sim.girl.y, sim.girl.vy
            step(pet)
            assert_continuous_step(sim, previous)
            player = pet.players[id(sim.girl)]
            if player.name in frames:
                frames[player.name].add(pixels(pet.windows[id(sim.girl)]._pixmap))
            if sim.scene is None and sim.reaction.motion is None:
                break
        else:
            pytest.fail("Menu activity must logically finish")
        assert all(len(found) >= 3 for found in frames.values()), frames
        assert sim.state == State.IDLE
        assert sim.girl.animation == "girl.idle_front"
        assert not sim.physical_busy
        assert not sim._scene_actors
    finally:
        menu.deleteLater()
