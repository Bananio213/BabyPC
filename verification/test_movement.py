"""Continuous scene travel and screen-edge reactions in the shipped runtime."""

import math

import pytest

from test_reactions import (
    State,
    companion as companion,
    install_reactions as install_reactions,
    pixels,
)
from app.physics import limits


DT = 1 / 60
SPATIAL_COMMANDS = (
    "cling_left", "cling_right", "hang", "peek", "sit", "sleep", "hide"
)


def prepare(pet, elevated=False):
    sim = pet.simulation
    sim.director.remaining = 10000
    sim._set(State.IDLE, 10000)
    sim.girl.x = (sim.bounds.left + sim.bounds.right) / 2
    sim.girl.y = sim.bounds.bottom - (180 if elevated else 0)
    sim.girl.vx = sim.girl.vy = 0
    return sim


def step(pet):
    sim = pet.simulation
    cursor = (sim.bounds.right, sim.bounds.top)
    pet.tick(DT, cursor)
    pet.render(DT)


def assert_continuous_step(sim, previous):
    previous_x, previous_y, previous_vy = previous
    travel_speed = max(2 * sim.config.pet_speed, abs(previous_vy))
    allowed = (travel_speed + sim.config.gravity * DT) * DT + 0.01
    assert abs(sim.girl.x - previous_x) <= allowed, "Travel must not jump horizontally"
    assert abs(sim.girl.y - previous_y) <= allowed, "Travel must not jump vertically"


@pytest.mark.parametrize("command", SPATIAL_COMMANDS)
@pytest.mark.parametrize("elevated", [False, True])
def test_scene_requests_preserve_position_then_move_continuously(
    companion, command, elevated
):
    _, pet = companion
    sim = prepare(pet, elevated)
    origin = (sim.girl.x, sim.girl.y)
    assert sim.command(command)
    assert (sim.girl.x, sim.girl.y) == origin, (
        "Requesting an animation must preserve the character's current position"
    )
    for _ in range(120):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)


@pytest.mark.parametrize(
    "command",
    ["idle", "walk", "run", "wave", "drink", "cry", "angry", "blink",
     "pigeon", "snow", "broom", "chase", "guards", "boss"],
)
def test_ground_actions_from_elevation_land_before_starting(companion, command):
    _, pet = companion
    sim = prepare(pet, elevated=True)
    origin = (sim.girl.x, sim.girl.y)
    assert sim.command(command)
    assert (sim.girl.x, sim.girl.y) == origin
    for _ in range(30):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)


@pytest.mark.parametrize(
    "command, target_state, direction",
    [("cling_left", State.CLING_LEFT, -1),
     ("cling_right", State.CLING_RIGHT, 1)],
)
def test_wall_action_runs_to_wall_climbs_then_slides_and_falls(
    companion, command, target_state, direction
):
    _, pet = companion
    sim = prepare(pet)
    left, right, _, _ = limits(sim.bounds, sim.geometry)
    wall_x = left if direction < 0 else right
    assert sim.command(command)
    seen = set()
    reached = False
    fell = False
    for _ in range(60 * 35):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)
        seen.add(sim.girl.animation)
        if sim.state == target_state:
            reached = True
            assert sim.girl.x == pytest.approx(wall_x)
            assert sim.girl.facing == direction
        if reached and sim.state == State.FALL:
            fell = True
            break
    assert "girl.run_loop" in seen, "The character must run to the selected wall"
    assert "girl.climb_wall" in seen, "The character must climb to her grip"
    assert "girl.slide_down" in seen
    assert reached and fell, "The grip must end with a physical fall"


@pytest.mark.parametrize("command, target_state", [("hang", State.HANG), ("peek", State.PEEK)])
def test_top_actions_reach_ceiling_by_climbing_from_a_side(
    companion, command, target_state
):
    _, pet = companion
    sim = prepare(pet)
    left, right, top, bottom = limits(sim.bounds, sim.geometry)
    assert sim.command(command)
    seen = set()
    previous_y = bottom
    for _ in range(60 * 35):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)
        seen.add(sim.girl.animation)
        if sim.girl.animation == "girl.climb_wall" and sim.girl.y < previous_y:
            assert min(abs(sim.girl.x - left), abs(sim.girl.x - right)) < 1
        previous_y = sim.girl.y
        if sim.state == target_state:
            assert sim.girl.y == pytest.approx(top)
            break
    else:
        pytest.fail("The character must reach the requested top action")
    assert "girl.run_loop" in seen and "girl.climb_wall" in seen


def test_sitting_crouches_and_gets_up_in_place(companion):
    _, pet = companion
    sim = prepare(pet)
    origin = (sim.girl.x, sim.girl.y)
    assert sim.command("sit")
    seen = set()
    for _ in range(60 * 12):
        step(pet)
        assert (sim.girl.x, sim.girl.y) == origin
        seen.add(sim.girl.animation)
        if "girl.get_up" in seen and sim.state == State.IDLE:
            break
    assert "girl.crouch" in seen
    assert "girl.sit_edge" in seen
    assert "girl.get_up" in seen, "Sitting must finish by standing up"


@pytest.mark.parametrize("direction", [-1, 1])
def test_running_impact_punches_wall_then_walks_away(companion, direction):
    _, pet = companion
    sim = prepare(pet)
    left, right, _, _ = limits(sim.bounds, sim.geometry)
    wall_x = left if direction < 0 else right
    sim.girl.x = wall_x - direction * 8
    assert sim.command("run")
    sim._walk_direction = direction
    seen = set()
    punch_frames = set()
    reacted = False
    walked_away = False
    for _ in range(60 * 10):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)
        animation = sim.girl.animation
        seen.add(animation)
        if animation in ("girl.wall_hit", "girl.wall_punch"):
            reacted = True
            assert sim.girl.x == pytest.approx(wall_x)
            assert sim.girl.facing == direction
            assert sim.state != State.FALL, "A running wall hit must not tumble"
            if animation == "girl.wall_punch":
                punch_frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
        elif reacted and sim.state == State.WALK:
            assert sim.girl.facing == -direction
            walked_away = True
            break
    assert "girl.wall_hit" in seen and "girl.wall_punch" in seen
    assert len(punch_frames) >= 4, "Wall punches must visibly articulate the body"
    assert walked_away, "The character must finish her outburst and walk away"


@pytest.mark.parametrize("suspended", ["paused", "hidden"])
def test_scene_travel_freezes_while_paused_or_hidden(companion, suspended):
    controller, pet = companion
    sim = prepare(pet)
    assert sim.command("hang")
    for _ in range(20):
        step(pet)
    assert sim.girl.animation in ("girl.run_loop", "girl.climb_wall")
    player = pet.players[id(sim.girl)]
    frozen = (sim.girl.x, sim.girl.y, sim.elapsed, player.elapsed)
    if suspended == "paused":
        controller.paused = sim.paused = True
    else:
        controller.visible = False
    for _ in range(40):
        step(pet)
    assert (sim.girl.x, sim.girl.y, sim.elapsed, player.elapsed) == frozen
    if suspended == "paused":
        controller.paused = sim.paused = False
    else:
        controller.visible = True
    for _ in range(20):
        step(pet)
    assert math.hypot(sim.girl.x - frozen[0], sim.girl.y - frozen[1]) > 0


def test_drag_interrupts_pending_travel(companion):
    _, pet = companion
    sim = prepare(pet)
    assert sim.command("hang")
    for _ in range(20):
        step(pet)
    assert sim.reaction.motion is not None
    cursor = (sim.girl.x, sim.girl.y - 60)
    pet.begin_drag(*cursor)
    assert sim.reaction.motion is None
    assert sim.state == State.DRAGGED
    for _ in range(20):
        pet.tick(DT, cursor)
        pet.render(DT)
        assert sim.state == State.DRAGGED
        assert sim.girl.animation == "girl.dragged_by_cursor"


@pytest.mark.parametrize("posture", ["sit", "sleep", "hide"])
def test_new_command_gets_up_before_starting_a_run(companion, posture):
    _, pet = companion
    sim = prepare(pet)
    assert sim.command(posture)
    for _ in range(120):
        step(pet)
        if sim.reaction.motion is None:
            break
    origin = sim.girl.x, sim.girl.y
    assert sim.command("run")
    assert (sim.girl.x, sim.girl.y) == origin
    seen = set()
    for _ in range(180):
        step(pet)
        seen.add(sim.girl.animation)
        if sim.reaction.motion is None:
            assert sim.state == State.RUN
            break
        assert (sim.girl.x, sim.girl.y) == origin
    assert "girl.get_up" in seen
    if posture == "sleep":
        assert "girl.wake_edge" in seen


@pytest.mark.parametrize("command", ["chase", "guards"])
@pytest.mark.parametrize("direction", [-1, 1])
def test_pursuit_wall_impact_punches_and_resumes_chase(companion, command, direction):
    _, pet = companion
    sim = prepare(pet)
    left, right, _, _ = limits(sim.bounds, sim.geometry)
    wall_x = left if direction < 0 else right
    sim.girl.x = wall_x - direction * 8
    assert sim.command(command)
    scene = sim.scene
    scene["direction"] = direction
    sim.girl.facing = direction
    scene["duration"] = 20
    frames = set()
    seen = set()
    reaction_scene_age = None
    resumed = False
    for _ in range(60 * 6):
        step(pet)
        animation = sim.girl.animation
        seen.add(animation)
        if animation in ("girl.wall_hit", "girl.wall_punch"):
            assert sim.girl.x == pytest.approx(wall_x)
            assert sim.girl.facing == direction
            assert sim.physical_busy
            if reaction_scene_age is None:
                reaction_scene_age = scene["age"]
            assert scene["age"] == reaction_scene_age, (
                "The interrupted pursuit must wait through the wall reaction"
            )
            if animation == "girl.wall_punch":
                frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
        elif reaction_scene_age is not None and sim.scene is scene:
            if scene["age"] > reaction_scene_age:
                assert sim.girl.facing == -direction
                assert (sim.girl.x - wall_x) * direction < 0
                resumed = True
                break
    assert "girl.wall_hit" in seen and "girl.wall_punch" in seen, (
        "Running from a pursuer must still collide with the screen edge"
    )
    assert len(frames) >= 4
    assert resumed, "The pursuit must resume moving away from the struck wall"


def test_director_generated_wall_action_preserves_position(companion, monkeypatch):
    _, pet = companion
    sim = prepare(pet)
    sim.director.remaining = 0
    monkeypatch.setattr(sim.director.rng, "choices", lambda *args, **kwargs: ["cling_left"])
    origin = (sim.girl.x, sim.girl.y)
    step(pet)
    assert (sim.girl.x, sim.girl.y) == origin
    assert sim.reaction.motion is not None
    step(pet)
    assert sim.girl.x < origin[0]
    assert sim.girl.animation == "girl.run_loop"


@pytest.mark.parametrize("command, target", [("sleep", State.SLEEP), ("hide", State.HIDE)])
def test_sleep_and_hide_finish_with_visible_get_up(companion, command, target):
    _, pet = companion
    sim = prepare(pet)
    origin = (sim.girl.x, sim.girl.y)
    assert sim.command(command)
    seen = set()
    shortened = False
    completed = False
    for _ in range(60 * 8):
        step(pet)
        seen.add(sim.girl.animation)
        assert (sim.girl.x, sim.girl.y) == origin
        if sim.state == target and sim.reaction.motion is None and not shortened:
            sim.machine.duration = .4
            shortened = True
        if shortened and "girl.get_up" in seen and sim.state == State.IDLE:
            completed = True
            break
    assert "girl.crouch" in seen
    if command == "sleep":
        assert "girl.sleep_edge" in seen and "girl.wake_edge" in seen
    else:
        assert "girl.hide" in seen
    assert completed, "The action must visibly finish and return to standing"


@pytest.mark.parametrize(
    "command, target, scene_name",
    [("walk", State.WALK, None), ("run", State.RUN, None),
     ("wave", State.WAVE, None), ("drink", State.DRINK, None),
     ("cry", State.CRY, None), ("angry", State.ANGRY, None),
     ("pigeon", State.PIGEON_CHASE, "pigeon"),
     ("snow", State.EAT_SNOW, "snow"), ("broom", State.HOLD_BROOM, "broom"),
     ("chase", State.FLEE_FROM_NPC, "chase"),
     ("guards", State.FLEE_FROM_NPC, "guards"), ("boss", State.ANGRY, "boss")],
)
def test_elevated_request_lands_gets_up_then_resumes_requested_action(
    companion, command, target, scene_name
):
    _, pet = companion
    sim = prepare(pet, elevated=True)
    assert sim.command(command)
    seen = set()
    resumed = False
    for _ in range(60 * 5):
        previous = (sim.girl.x, sim.girl.y, sim.girl.vy)
        step(pet)
        assert_continuous_step(sim, previous)
        seen.add(sim.girl.animation)
        if sim.reaction.motion is None:
            assert sim.girl.y == sim.bounds.bottom
            assert sim.state == target
            if scene_name is not None:
                assert sim.scene["name"] == scene_name
                assert sim.scene["age"] == 0, "The requested scene starts after arrival"
                scene = sim.scene
                step(pet)
                assert sim.scene is scene and scene["age"] > 0
            resumed = True
            break
    assert "girl.fall_loop" in seen
    assert "girl.get_up" in seen
    assert resumed, "The requested action must resume after landing and getting up"
