"""Liza's own cycles ride the shipped movement, monitor and speech paths."""

import pytest

from test_liza_runtime import (
    advance,
    liza_runtime as liza_runtime,
    liza_scene as liza_scene,
    scene as scene,
)
from test_message_events import assert_presented, message
from test_mouse_hold import State
from test_reactions import companion as companion
from test_screen_runtime import step


def center(pet):
    sim = pet.simulation
    sim.girl.x = (sim.bounds.left + sim.bounds.right) / 2
    sim.girl.y = sim.bounds.bottom
    return sim.girl.x, sim.girl.y


@pytest.mark.parametrize("kind,state", [("walk", State.WALK), ("run", State.RUN)])
@pytest.mark.parametrize("facing,side", [(-1, "left"), (1, "right")])
def test_cycles_move_in_the_requested_direction_with_own_art(liza_scene, kind, state,
                                                            facing, side):
    _, pet = liza_scene
    sim = pet.simulation
    x, floor = center(pet)
    sim.girl.facing = -facing
    assert sim.command(f"liza_{kind}_{side}")
    assert sim.state == state
    assert sim.girl.facing == facing
    keys = set()
    for _ in range(30):
        step(pet)
        assert sim.girl.animation == f"girl.{kind}_{side}"
        player = pet.players[id(sim.girl)]
        assert player.name == sim.girl.animation
        assert player.clip.loop
        assert all(frame.image.startswith("frames/") for frame in player.clip.frames)
        keys.add(player.pixmap().cacheKey())
    assert len(keys) >= 5
    assert (sim.girl.x - x) * facing > 1
    assert sim.girl.y == floor
    assert sim._liza_pose is None
    assert pet.loader.frame(sim.girl.animation, facing=-1).toImage() == (
        pet.loader.frame(sim.girl.animation, facing=1).toImage())


@pytest.mark.parametrize("kind", ["walk", "run"])
@pytest.mark.parametrize("facing", [-1, 1])
def test_generic_and_autonomous_commands_keep_the_chosen_facing(liza_scene, kind, facing):
    _, pet = liza_scene
    sim = pet.simulation
    center(pet)
    for prefix in ("", "liza_"):
        sim.girl.facing = facing
        assert sim.command(prefix + kind)
        assert sim._walk_direction == facing
        advance(pet, .1)
        assert sim.girl.facing == facing
        assert sim.command("idle")


def test_running_uses_the_existing_core_speed_multiplier(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    deltas = []
    for kind in ("walk", "run"):
        x, _ = center(pet)
        assert sim.command(f"liza_{kind}_right")
        advance(pet, .3)
        deltas.append(sim.girl.x - x)
        assert sim.command("idle")
    assert deltas[1] == pytest.approx(deltas[0] * 1.8)


@pytest.mark.parametrize("kind,seconds", [("walk", 4.3), ("run", 3.3)])
def test_motion_finishes_in_idle_and_stops_world_movement(liza_scene, kind, seconds):
    _, pet = liza_scene
    sim = pet.simulation
    from app.models import Bounds

    sim.set_bounds(Bounds(sim.bounds.left, sim.bounds.top, sim.bounds.left + 4000, sim.bounds.bottom))
    center(pet)
    assert sim.command(f"liza_{kind}_right")
    advance(pet, seconds)
    assert sim.state == State.IDLE
    assert sim.girl.animation == "girl.idle_right"
    position = sim.girl.x, sim.girl.y
    advance(pet, .3)
    assert (sim.girl.x, sim.girl.y) == position


@pytest.mark.parametrize("kind", ["walk", "run"])
@pytest.mark.parametrize("facing", [-1, 1])
def test_closed_wall_uses_own_collision_and_recovery(liza_scene, kind, facing):
    _, pet = liza_scene
    sim = pet.simulation
    from app.physics import limits

    left, right, _, bottom = limits(sim.bounds, sim.geometry)
    sim.girl.x = right - 1 if facing > 0 else left + 1
    sim.girl.y = bottom
    side = "right" if facing > 0 else "left"
    assert sim.command(f"liza_{kind}_{side}")
    seen = set()
    for _ in range(60 * 12):
        step(pet)
        assert sim.scene is None
        assert left <= sim.girl.x <= right
        seen.add(sim.girl.animation)
        name = sim.girl.animation
        visited = set()
        while name not in pet.loader.clips:
            assert name in pet.loader.aliases and name not in visited, name
            visited.add(name)
            name = pet.loader.aliases[name]
        if sim.state == State.IDLE and sim._turn is None and not sim.physical_busy:
            break
    assert seen & {'girl.stop_skid', 'girl.turnaround', 'girl.wall_hit', 'girl.wall_punch'}
    assert sim.state == State.IDLE
    assert sim._turn is None


@pytest.mark.parametrize("kind", ["walk", "run"])
def test_pause_redraw_and_incoming_speech_do_not_replace_movement(liza_scene, kind):
    controller, pet = liza_scene
    sim = pet.simulation
    center(pet)
    assert sim.command(f"liza_{kind}_right")
    advance(pet, .2)
    player = pet.players[id(sim.girl)]
    position, age = (sim.girl.x, sim.girl.y), player.elapsed
    for _ in range(10):
        pet.render(0)
    assert player.elapsed == age
    assert (sim.girl.x, sim.girl.y) == position
    controller.paused = sim.paused = True
    advance(pet, .3)
    assert player.elapsed == age
    assert (sim.girl.x, sim.girl.y) == position
    assert not sim.command(f"liza_{kind}_left")
    controller.paused = sim.paused = False
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .2)
    assert_presented(pet, incoming)
    assert pet.speech._engine.lines == [incoming.text]
    assert sim.girl.x > position[0]
    assert sim.girl.animation == f"girl.{kind}_right"


@pytest.mark.parametrize("kind", ["walk", "run"])
def test_pickup_cancels_locomotion_and_release_keeps_core_fall(liza_scene, kind):
    _, pet = liza_scene
    sim = pet.simulation
    center(pet)
    assert sim.command(f"liza_{kind}_right")
    advance(pet, .1)
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(400, 100)
    advance(pet, .1)
    assert sim.state == State.DRAGGED
    assert sim._liza_pose is None
    assert sim.girl.animation not in ("girl.walk_right", "girl.run_right")
    assert not sim.command(f"liza_{kind}_left")
    sim.reaction.last_motion = 0
    sim.cursor.velocity = (0, 0)
    sim.end_drag()
    assert sim.state == State.FALL


@pytest.mark.parametrize("kind", ["walk", "run"])
@pytest.mark.parametrize("facing", [-1, 1])
def test_open_monitor_seam_keeps_continuous_own_locomotion(liza_scene, kind, facing):
    controller, pet = liza_scene
    sim = pet.simulation
    from app.monitor_topology import Monitor, MonitorTopology, Rect
    from app.monitor_runtime import _bounds

    monitors = (Monitor("left", "Left", Rect(0, 0, 800, 600), Rect(0, 0, 800, 560)),
                Monitor("right", "Right", Rect(800, 0, 1600, 600),
                        Rect(800, 0, 1600, 560), True))
    controller._monitor_topology = MonitorTopology(monitors)
    start, target = (monitors[0], monitors[1]) if facing > 0 else (monitors[1], monitors[0])
    pet._monitor_key = start.key
    pet._monitor_crossing_allowed = True
    sim.set_bounds(_bounds(start))
    sim.girl.x = (sim.bounds.right - sim.geometry.width / 2 - 1 if facing > 0
                  else sim.bounds.left + sim.geometry.width / 2 + 1)
    sim.girl.y = sim.bounds.bottom
    side = "right" if facing > 0 else "left"
    assert sim.command(f"liza_{kind}_{side}")
    for _ in range(180):
        x = sim.girl.x
        step(pet)
        assert 0 <= (sim.girl.x - x) * facing <= sim.config.pet_speed * 1.8 / 60 + .01
        assert sim.reaction.motion is None
        assert sim.girl.animation in (f"girl.walk_{side}", f"girl.run_{side}")
        if pet._monitor_key == target.key and pet._monitor_transfer is None:
            break
    else:
        pytest.fail("Liza did not complete the core's open monitor seam")
    assert sim.bounds.left == target.work_area.left


@pytest.mark.parametrize("kind,state", [("walk", State.WALK), ("run", State.RUN)])
def test_other_profiles_keep_generic_movement_and_art(liza_runtime, companion, kind, state):
    _, pet = companion
    sim = pet.simulation
    sim.director.remaining = 10000
    sim._set(State.IDLE, 10000)
    center(pet)
    assert sim.command(kind)
    advance(pet, .1)
    assert sim.state == state
    assert sim.girl.animation == f"girl.{kind}_loop"
