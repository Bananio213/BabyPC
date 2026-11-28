"""Expanded Liza actions use her package while the core keeps physical ownership."""

from pathlib import Path

import pytest

from test_liza_runtime import (
    advance,
    liza_runtime as liza_runtime,
    liza_scene as liza_scene,
    scene as scene,
)
from test_message_events import assert_presented, message
from test_mouse_hold import State
from test_screen_runtime import step


EXCLUDED = (
    "snow", "snow_pile", "pigeon", "chase", "boss", "broom", "guards",
    "activity_eat_snow", "activity_snowball", "activity_snow_fall",
    "liza_snow", "liza_broom", "liza_pigeon", "liza_chase", "sparrow",
    "liza_emotion_49", "liza_emotion_-1", "liza_emotion_000",
    "liza_emotion_٠١",
)
ACTIVITIES = (
    ("activity_sit", "girl.sit_edge"),
    ("activity_phone", "girl.phone"),
    ("activity_draw", "girl.draw"),
    ("activity_read", "girl.read"),
    ("activity_yawn", "girl.yawn"),
    ("activity_dance", "girl.celebrate"),
)


def resolve(loader, name):
    """Resolve explicitly, without the optional-package idle fallback."""
    seen = set()
    while name not in loader.clips:
        assert name not in seen and name in loader.aliases, f"Missing Liza artwork: {name}"
        seen.add(name)
        name = loader.aliases[name]
    clip = loader.clips[name]
    assert clip.frames
    for frame in clip.frames:
        assert frame.image
        path = Path(loader.manifest_path).parent / frame.image
        assert path.resolve().is_relative_to(Path(loader.manifest_path).parent.resolve())
        assert path.is_file()
    return name, clip


def test_excluded_scenes_remain_impossible_even_when_all_flags_enabled(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    for flag in ("enable_snow", "enable_pigeons", "enable_npc_chase",
                 "enable_guard_event", "enable_boss_cameo"):
        setattr(sim.config, flag, True)
    before = sim.girl.x, sim.girl.y, sim.state, tuple(sim.actors)
    for name in EXCLUDED:
        assert not sim.command(name), name
        assert (sim.girl.x, sim.girl.y, sim.state, tuple(sim.actors)) == before
        assert sim.scene is None and sim.reaction.motion is None


@pytest.mark.parametrize("command,clip", ACTIVITIES)
def test_activities_reach_own_body_and_finish_without_moving(liza_scene, command, clip):
    _, pet = liza_scene
    sim = pet.simulation
    origin = sim.girl.x, sim.girl.y
    assert sim.command(command)
    assert sim.physical_busy
    names = set()
    for _ in range(60 * 15):
        step(pet)
        names.add(sim.girl.animation)
        if sim.girl.animation == clip:
            resolved, _ = resolve(pet.loader, clip)
            assert "idle" not in resolved
            assert pet.players[id(sim.girl)].name == clip
        assert (sim.girl.x, sim.girl.y) == origin
        if sim.reaction.motion is None:
            break
    assert clip in names
    assert sim.state == State.IDLE and not sim.physical_busy
    assert not sim._scene_actors


@pytest.mark.parametrize("command,state", [
    ("blink", State.BLINK), ("sleep", State.SLEEP), ("wake", State.WAKE),
    ("wave", State.WAVE), ("greet", State.WAVE), ("drink", State.DRINK),
    ("cry", State.CRY), ("angry", State.ANGRY), ("call", State.CHASE_CURSOR),
])
def test_native_commands_keep_their_own_state_and_body(liza_scene, command, state):
    _, pet = liza_scene
    sim = pet.simulation
    assert sim.command(command)
    if sim.reaction.motion is not None:
        # Sleeping deliberately crouches before entering its resting state.
        advance(pet, .6)
    assert sim.state == state
    step(pet, cursor=(400, 100))
    assert sim.state == state
    name, _ = resolve(pet.loader, sim.girl.animation)
    assert "idle" not in name or command == "blink"
    assert sim.girl.animation not in ("girl.idle_left", "girl.idle_right")


@pytest.mark.parametrize("command", ["hang", "cling_left", "cling_right", "peek"])
def test_edge_commands_use_continuous_core_routes_and_own_climbing(liza_scene, command):
    _, pet = liza_scene
    sim = pet.simulation
    sim.girl.x = (sim.bounds.left + sim.bounds.right) / 2
    origin = sim.girl.x, sim.girl.y
    assert sim.command(command)
    assert (sim.girl.x, sim.girl.y) == origin
    assert sim.reaction.motion is not None
    assert "girl.climb_wall" in {entry[2] for entry in sim.reaction.motion.segments}
    saw_climbing = False
    for _ in range(60 * 20):
        previous = sim.girl.x, sim.girl.y
        step(pet)
        assert abs(sim.girl.x - previous[0]) <= sim.config.pet_speed * 1.8 / 60 + .01
        assert abs(sim.girl.y - previous[1]) <= sim.config.pet_speed / 60 + .01
        if sim.girl.animation == "girl.climb_wall":
            saw_climbing = True
            resolved, _ = resolve(pet.loader, sim.girl.animation)
            assert "idle" not in resolved
        if sim.reaction.motion is None:
            break
    assert saw_climbing
    assert sim.state in (State.HANG, State.CLING_LEFT, State.CLING_RIGHT, State.PEEK)


def test_all_emotion_choices_are_finite_and_the_pet_uses_love(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    origin = sim.girl.x, sim.girl.y
    for index in range(49):
        assert sim.command(f"liza_emotion_{index:02}")
        assert sim.girl.animation == f"girl.emotion_{index:02}"
        resolved, _ = resolve(pet.loader, sim.girl.animation)
        assert "idle" not in resolved
        duration = sim._liza_pose.segments[0][1]
        advance(pet, duration + .05)
        assert sim._liza_pose is None
        assert (sim.girl.x, sim.girl.y) == origin
    assert sim.command("liza_sit")
    assert sim.command("pet"), "A click can interrupt a voluntary idle gesture"
    assert sim.girl.animation == "girl.love"
    assert sim.scene is None and not sim._scene_actors


def test_director_contains_safe_activities_and_cursor_not_npc_chase(liza_scene, liza_runtime):
    _, pet = liza_scene
    sim = pet.simulation
    choices = set()
    sim.cursor.position = (400, 100)
    for _ in range(2000):
        sim.director.remaining = 0
        choices.add(sim.director.update(.1, sim))
    assert choices == set(liza_runtime.DIRECTOR_ACTIONS) | {"call"}
    assert choices.isdisjoint(EXCLUDED)


def test_drag_reaction_cancels_activity_and_preserves_position(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    assert sim.command("activity_read")
    pet.begin_drag(100, sim.girl.y - 60)
    pet.drag_to(300, 100)
    origin = sim.girl.x, sim.girl.y
    assert sim.reaction.motion is None and sim._liza_pose is None
    assert sim.girl.animation == "girl.drag_surprise"
    advance(pet, .2)
    assert sim.girl.animation == "girl.drag_surprise"
    advance(pet, .2)
    assert sim.girl.animation == "girl.dragged_by_cursor"
    assert (sim.girl.x, sim.girl.y) == origin
    for name in ("girl.drag_surprise", "girl.dragged_by_cursor", "girl.fall_loop",
                 "girl.hard_land", "girl.pancake", "girl.get_up", "girl.dizzy_recover"):
        resolved, _ = resolve(pet.loader, name)
        assert "idle" not in resolved
    sim.reaction.last_motion = 0
    sim.cursor.velocity = (0, 0)
    sim.end_drag()
    assert sim.state == State.FALL
    step(pet)
    assert sim.girl.y > origin[1]


def test_core_wall_cling_names_still_mirror_their_shared_own_pose(liza_scene):
    from PySide6.QtGui import QTransform

    _, pet = liza_scene
    for name in ("girl.cling_left", "girl.cling_right"):
        right = pet.loader.frame(name, 0, 1, 1)
        left = pet.loader.frame(name, 0, 1, -1)
        assert left.toImage() == right.transformed(QTransform().scale(-1, 1)).toImage()
        assert left.toImage() != right.toImage()


@pytest.mark.parametrize("command", ["activity_read", "activity_dance", "liza_emotion_16"])
def test_actions_pause_and_messages_keep_independent_clocks(liza_scene, command):
    controller, pet = liza_scene
    sim = pet.simulation
    assert sim.command(command)
    advance(pet, .2)
    player = pet.players[id(sim.girl)]
    position, elapsed, age = (sim.girl.x, sim.girl.y), sim.elapsed, player.elapsed
    for _ in range(10):
        pet.render(0)
    assert player.elapsed == age
    controller.paused = sim.paused = True
    advance(pet, .3)
    assert sim.elapsed == elapsed and player.elapsed == age
    assert not sim.command("activity_phone")
    controller.paused = sim.paused = False
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .2)
    assert_presented(pet, incoming)
    assert pet.speech._engine.lines == [incoming.text]
    assert (sim.girl.x, sim.girl.y) == position


def test_action_menu_exposes_only_allowed_new_choices(liza_scene, liza_runtime):
    controller, _ = liza_scene
    menu = controller.create_menu(0)
    try:
        assert not {action.text() for action in menu.actions()} & liza_runtime.EXCLUDED_MENU_TITLES
        activity = next(action.menu() for action in menu.actions()
                        if action.text() == "Действия Лизы")
        commands = {action.data() for action in activity.actions() if action.data()}
        assert {name for name, _ in ACTIVITIES} <= commands
        assert commands.isdisjoint(EXCLUDED)
        emotions = next(action.menu() for action in activity.actions() if action.text() == "Эмоции")
        assert {action.data() for action in emotions.actions()} == {
            f"liza_emotion_{index:02}" for index in range(49)}
    finally:
        menu.deleteLater()
