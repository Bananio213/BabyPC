"""Approved Liza motions run through the actual shipped simulation/rendering."""

import importlib.util
import gc
import sys

import pytest

from test_message_events import SilentEngine, assert_presented, message
from test_mouse_hold import ROOT, State
from test_reactions import companion as companion
from test_screen_runtime import runtime, scene as scene, step


@pytest.fixture(scope="module")
def liza_runtime():
    runtime()
    name = "app.liza_runtime"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "app/liza_runtime.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    module = sys.modules[name]
    module.install()
    from app.simulation import Simulation

    update = Simulation.update
    module.install()
    assert Simulation.update is update
    return module


@pytest.fixture
def liza_scene(liza_runtime, request, monkeypatch):
    gc.collect()
    import app.speech as speech

    monkeypatch.setattr(speech, "QTextToSpeech", SilentEngine)
    _, controller, _, _, _ = request.getfixturevalue("scene")
    from app.character_profiles import coerce_config

    selected = coerce_config(controller.config)
    selected.assign(0, "liza")
    selected.set_profile("liza", {"speech_enabled": True, "mute": True}, enabled=True)
    assert controller.update_config(selected)
    pet = controller.companions[0]
    pet._screen_next_visit = 10000
    sim = pet.simulation
    sim.director.remaining = 10000
    sim._set(State.IDLE, 10000)
    sim.girl.x, sim.girl.y = 100, sim.bounds.bottom
    sim.girl.facing = 1
    sim._liza_pose = None
    pet.render(0)
    return controller, pet


def advance(pet, seconds):
    for _ in range(round(seconds * 60)):
        step(pet)


@pytest.mark.parametrize("name", ["broom", "snow", "snow_pile", "pigeon", "guards", "boss",
                                      "chase", "sparrow", "bird", "pigeons",
                                      "activity_eat_snow", "activity_snowball", "activity_snow_fall",
                                      "liza_snow", "liza_broom", "liza_pigeon", "liza_chase",
                                      "liza_emotion_49", "liza_emotion_-1", "liza_emotion_000"])
def test_unapproved_commands_cannot_start_old_scenes(liza_scene, name):
    _, pet = liza_scene
    sim = pet.simulation
    for flag in ("enable_snow", "enable_pigeons", "enable_npc_chase",
                 "enable_guard_event", "enable_boss_cameo"):
        setattr(sim.config, flag, True)
    assert not sim.command(name)
    assert sim.scene is None
    assert not sim._scene_actors
    assert sim.girl.visible


def test_director_uses_only_approved_reference_motions(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    sim.cursor.position = None
    choices = set()
    for _ in range(500):
        sim.director.remaining = 0
        choices.add(sim.director.update(.1, sim))
    assert choices == {"liza_talk", "liza_turn", "liza_hands", "liza_hop", "liza_sit",
                       "liza_look_user", "liza_walk", "liza_run", "blink", "sleep",
                       "drink", "hang", "cling_left", "cling_right", "peek",
                       "liza_happy", "liza_shy", "activity_sit", "activity_phone",
                       "activity_draw", "activity_read", "activity_yawn", "activity_dance"}


@pytest.mark.parametrize("facing,side", [(-1, "left"), (1, "right")])
@pytest.mark.parametrize("tilt", ["left", "right"])
def test_viewer_glance_tilts_then_returns_to_original_facing(liza_scene, facing, side, tilt):
    _, pet = liza_scene
    sim = pet.simulation
    sim.girl.facing = facing
    origin = sim.girl.x, sim.girl.y
    assert sim.command(f"liza_look_user_{tilt}")
    names = [f"girl.face_user_{side}", f"girl.user_tilt_{tilt}",
             f"girl.return_user_{side}"]
    sequence = sim._liza_pose
    assert [name for name, _ in sequence.segments] == names
    durations = [duration for _, duration in sequence.segments]
    assert sim.girl.animation == names[0]
    advance(pet, durations[0] + .03)
    assert sim.girl.animation == names[1]
    assert pet.players[id(sim.girl)].name == names[1]
    advance(pet, durations[1])
    assert sim.girl.animation == names[2]
    advance(pet, durations[2] + .03)
    assert sim._liza_pose is None
    assert sim.girl.animation == f"girl.idle_{side}"
    assert sim.girl.facing == facing
    assert (sim.girl.x, sim.girl.y) == origin


def test_random_viewer_glance_chooses_one_tilt_for_the_whole_sequence(liza_scene, monkeypatch):
    _, pet = liza_scene
    sim = pet.simulation
    choices = []

    def choose(values):
        choices.append(values)
        return "left"

    monkeypatch.setattr(sim.director.rng, "choice", choose)
    assert sim.command("liza_look_user")
    assert choices == [("left", "right")]
    assert sim._liza_pose.segments[1][0] == "girl.user_tilt_left"
    advance(pet, 4)
    assert choices == [("left", "right")]
    assert sim._liza_pose is None


def test_viewer_glance_pause_redraw_and_message_preserve_motion(liza_scene):
    controller, pet = liza_scene
    sim = pet.simulation
    assert sim.command("liza_look_user_right")
    advance(pet, .7)
    assert sim.girl.animation == "girl.user_tilt_right"
    sequence = sim._liza_pose
    player = pet.players[id(sim.girl)]
    before = sequence.age, player.elapsed
    for _ in range(10):
        pet.render(0)
    assert (sequence.age, player.elapsed) == before
    controller.paused = sim.paused = True
    advance(pet, .5)
    assert sequence.age == before[0]
    assert not sim.command("liza_look_user_left")
    controller.paused = sim.paused = False
    advance(pet, .2)
    assert sequence.age > before[0]
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .2)
    assert_presented(pet, incoming)
    assert pet.speech._engine.lines == [incoming.text]
    assert sim._liza_pose is sequence


def test_turn_runs_once_and_finishes_in_the_opposite_idle(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    origin = sim.girl.x, sim.girl.y
    for facing, direction in [(-1, "left"), (1, "right")]:
        assert sim.command("liza_turn")
        advance(pet, .3)
        assert sim.girl.animation == f"girl.turn_{direction}"
        assert pet.players[id(sim.girl)].name == sim.girl.animation
        assert not pet.players[id(sim.girl)].finished
        advance(pet, .7)
        assert sim.girl.animation == f"girl.idle_{direction}"
        assert sim.girl.facing == facing
        assert (sim.girl.x, sim.girl.y) == origin


def test_directional_art_is_not_mirrored_twice(liza_scene):
    _, pet = liza_scene
    for name in ("girl.idle_left", "girl.turn_left", "girl.idle_right",
                 "girl.user_tilt_left", "girl.user_tilt_right", "girl.face_user_left"):
        assert pet.loader.frame(name, facing=-1).toImage() == pet.loader.frame(name, facing=1).toImage()


def test_pause_and_zero_delta_redraws_do_not_consume_the_turn(liza_scene):
    controller, pet = liza_scene
    sim = pet.simulation
    assert sim.command("liza_turn")
    advance(pet, .2)
    sequence = sim._liza_pose
    player = pet.players[id(sim.girl)]
    before = sequence.age, player.elapsed
    for _ in range(10):
        pet.render(0)
    assert (sequence.age, player.elapsed) == before
    controller.paused = sim.paused = True
    advance(pet, .5)
    assert sequence.age == before[0]
    controller.paused = sim.paused = False
    advance(pet, .6)
    assert sim.girl.animation == "girl.idle_left"


def test_sit_holds_then_uses_own_stand_without_world_position_change(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    origin = sim.girl.x, sim.girl.y
    assert sim.command("liza_sit")
    advance(pet, 5)
    assert sim.girl.animation == "girl.sit_right"
    advance(pet, 5.2)
    assert sim.girl.animation == "girl.stand_right"
    advance(pet, 1)
    assert sim.girl.animation == "girl.idle_right"
    assert (sim.girl.x, sim.girl.y) == origin


@pytest.mark.parametrize("command", ["liza_sit", "liza_look_user"])
def test_drag_cancels_own_pose_and_fall_keeps_only_own_body(liza_scene, command):
    _, pet = liza_scene
    sim = pet.simulation
    assert sim.command(command)
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(100, 100)
    advance(pet, .3)
    assert sim.state == State.DRAGGED
    assert sim._liza_pose is None
    assert not hasattr(pet, "_reaction_voice")
    assert pet._reaction_bubble.isVisible()
    assert pet._reaction_bubble.sender_name == "Лиза"
    assert pet._reaction_bubble.page_text in pet._liza_lines["hold"]
    sim.reaction.last_motion = 0
    sim.cursor.velocity = (0, 0)
    sim.end_drag()
    assert sim.state == State.FALL
    advance(pet, .1)
    assert all(frame.image.startswith("frames/") for frame in pet.players[id(sim.girl)].clip.frames)
    assert not hasattr(pet, "_reaction_effect") or not pet._reaction_effect.isVisible()


@pytest.mark.parametrize("falling", [False, True])
def test_incoming_message_speaks_during_drag_or_fall(liza_scene, falling):
    _, pet = liza_scene
    sim = pet.simulation
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(100, 100)
    if falling:
        sim.reaction.last_motion = 0
        sim.cursor.velocity = (0, 0)
        sim.end_drag()
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .2)
    assert_presented(pet, incoming)
    assert pet.speech._engine.lines == [incoming.text]


def test_existing_profiles_keep_their_commands(liza_runtime, companion):
    _, pet = companion
    sim = pet.simulation
    sim._set(State.IDLE, 10000)
    sim.director.remaining = 10000
    assert sim.command("drink")
    assert sim.state == State.DRINK
