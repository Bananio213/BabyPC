"""Liza's own edge art opts into direct placement without changing classic."""

import gc

import pytest

from test_message_events import SilentEngine, assert_presented, message
from test_liza_runtime import liza_runtime as liza_runtime
from test_mouse_hold import State
from test_screen_manual_drop import assert_manual_seat, hold_over
from test_screen_runtime import scene as scene, step, visit


@pytest.fixture
def liza_surface(liza_runtime, request, monkeypatch):
    gc.collect()
    import app.speech as speech
    monkeypatch.setattr(speech, 'QTextToSpeech', SilentEngine)
    selected_scene = request.getfixturevalue('scene')
    module, controller, _, _, _ = selected_scene
    from app.character_profiles import coerce_config

    selected = coerce_config(controller.config)
    selected.assign(0, 'liza')
    selected.set_profile('liza', {'speech_enabled': True, 'mute': True}, enabled=True)
    assert controller.update_config(selected)
    pet = controller.companions[0]
    pet.simulation.director.remaining = 10000
    pet.simulation._set(State.IDLE, 10000)
    pet.simulation.girl.x, pet.simulation.girl.y = 100, pet.simulation.bounds.bottom
    pet._screen_next_visit = 10000
    # Exercise the production package, including its actual own edge artwork.
    assert pet._screen_poses is not None
    assert module._clip(pet, 'girl.climb_wall') is not None
    yield selected_scene, pet


@pytest.mark.parametrize('point', [(400, 255), (400, 172), (180, 220)])
def test_liza_easy_placement_preview_matches_short_manual_seat(liza_surface, point):
    (module, controller, _, _, _), pet = liza_surface
    hold_over(pet, point)
    pet._screen_preview_at = float('-inf')
    pet.render(0)
    assert pet._screen_drop_hint.isVisible()
    assert pet._screen_preview is not None
    monitor, surface, x = pet._screen_preview
    assert surface.id == 'window:1' and monitor.key == 'test'
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    pet.simulation.end_drag()
    current = assert_manual_seat(pet, 'window:1')
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == (x, surface.y)
    pet.render(0)
    window = pet.windows[id(pet.simulation.girl)]
    cx, cy = pet._screen_poses.contact(current.age, pet.config.scale,
                                     pet.simulation.girl.facing)
    assert window.x() + cx == pytest.approx(x, abs=1)
    assert window.y() + cy == pytest.approx(surface.y, abs=1)
    assert not pet._screen_drop_hint.isVisible()


def test_liza_drag_pins_target_owner_for_nested_ui_geometry(liza_surface):
    (module, _, _, provider, _), pet = liza_surface
    hold_over(pet, (400, 255))
    module.refresh(pet.controller)
    assert provider.pinned == ('window:1',)


def test_liza_automatic_visit_climbs_enters_and_remains_pickable_near_cursor(liza_surface):
    (module, controller, _, _, _), pet = liza_surface
    pet._screen_next_visit = 0
    step(pet)
    assert pet._screen_visit is not None
    stages, animations = set(), set()
    for _ in range(2000):
        current = pet._screen_visit
        assert current is not None
        stages.add(current.stage)
        animations.add(pet.simulation.girl.animation)
        if current.seated:
            break
        step(pet)
    assert current.seated
    assert {'approach', 'enter'} <= stages
    assert 'girl.climb_wall' in animations
    assert {'girl.walk_left', 'girl.walk_right'} & animations
    for _ in range(12):
        step(pet, cursor=(pet.simulation.girl.x, pet.simulation.girl.y))
    assert pet._screen_visit is current
    assert pet.windows[id(pet.simulation.girl)]._interactive
    pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 15)
    assert pet.simulation.state == State.DRAGGED
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('name', ['activity_sit', 'activity_phone', 'activity_draw',
                                 'activity_read', 'activity_yawn', 'activity_dance',
                                 'call', 'walk', 'hang', 'cling_left', 'cling_right',
                                 'liza_walk', 'liza_run', 'liza_walk_left', 'liza_run_right',
                                 'liza_turn', 'liza_hands', 'liza_hop', 'liza_sit',
                                 'liza_look_user', 'liza_look_user_left', 'liza_look_user_right',
                                 'liza_happy', 'liza_love', 'liza_emotion_00', 'liza_emotion_48'])
def test_liza_allowed_commands_wait_for_own_exit_land_and_really_resume(liza_surface, name):
    (module, _, _, _, _), pet = liza_surface
    visit(module, pet)
    assert pet.command(name)
    current = pet._screen_visit
    assert current.stage == 'exit' and current.resume == ('command', name)
    saw_falling = False
    for _ in range(1200):
        if pet._screen_visit is None and pet._screen_pending_command is None:
            break
        previous = pet.simulation.girl.x, pet.simulation.girl.y
        if pet._screen_pending_command is not None:
            # A due autonomous action must not steal the user's queued action.
            pet.simulation.director.remaining = 0
        step(pet)
        saw_falling |= pet.simulation.state == State.FALL
        # The descent must use physics, never teleport to the monitor floor.
        assert abs(pet.simulation.girl.y - previous[1]) < 80
    assert pet._screen_visit is None
    assert pet._screen_pending_command is None
    assert saw_falling
    sim = pet.simulation
    if name.startswith('activity_') or name in ('hang', 'cling_left', 'cling_right'):
        assert sim.reaction.motion is not None, name
    elif name == 'call':
        assert sim.state == State.CHASE_CURSOR
    elif 'walk' in name or 'run' in name:
        assert sim.state == (State.RUN if 'run' in name else State.WALK)
    else:
        assert sim._liza_pose is not None, name
        if name.startswith('liza_emotion_'):
            assert sim.girl.animation == 'girl.' + name.removeprefix('liza_')


@pytest.mark.parametrize('cancel', ['pickup', 'disable', 'reset'])
def test_pending_ground_action_is_cancelled_before_it_can_fire(liza_surface, cancel):
    (module, controller, _, _, _), pet = liza_surface
    visit(module, pet)
    assert pet.command('liza_emotion_48')
    for _ in range(120):
        step(pet)
        if pet._screen_pending_command is not None:
            break
    assert pet._screen_pending_command == 'liza_emotion_48'
    if cancel == 'pickup':
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 15)
    elif cancel == 'disable':
        assert controller.set_profile_enabled('liza', False)
    else:
        assert pet.command('reset')
    assert pet._screen_pending_command is None
    assert pet.simulation._liza_pose is None


@pytest.mark.parametrize('name', ['snow', 'snow_pile', 'activity_eat_snow', 'activity_snowball',
                                 'activity_snow_fall', 'pigeon', 'pigeons', 'sparrow',
                                 'bird', 'chase', 'boss', 'guards', 'broom', 'unknown',
                                 'liza_snow', 'liza_chase', 'liza_broom', 'liza_pigeon',
                                 'liza_walk_up', 'liza_look_user_middle', 'liza_emotion_49',
                                 'liza_emotion_-1', 'liza_emotion_000', 'liza_emotion_٠١'])
def test_excluded_liza_events_never_leave_seat_even_with_enabled_flags(liza_surface, name):
    (module, _, _, _, _), pet = liza_surface
    for flag in ('enable_snow', 'enable_pigeons', 'enable_npc_chase',
                 'enable_boss_cameo', 'enable_guard_event'):
        setattr(pet.config, flag, True)
    visit(module, pet)
    current = pet._screen_visit
    assert not module._queueable(pet, name)
    assert not pet.command(name)
    assert pet._screen_visit is current and current.stage == 'seated'
    assert current.resume is None


def test_liza_seated_message_keeps_support_and_voice(liza_surface):
    (module, _, _, _, _), pet = liza_surface
    visit(module, pet)
    current = pet._screen_visit
    incoming = message()
    assert pet.speech.enqueue(incoming)
    for _ in range(20):
        step(pet)
    assert_presented(pet, incoming)
    assert pet._screen_visit is current and current.seated


def test_liza_without_validated_own_poses_cannot_offer_or_start_a_perch(liza_surface, monkeypatch):
    (module, _, _, _, _), pet = liza_surface
    monkeypatch.setattr(pet, '_screen_poses', None)
    assert not module.request_perch(pet, 'window:1', 400)
    hold_over(pet, (400, 255))
    assert not module._manual_drop_enabled(pet)
    pet.simulation.end_drag()
    assert pet._screen_visit is None


def test_classic_manual_drop_policy_is_unchanged(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[0]
    hold_over(pet, (400, 255))
    assert not module._manual_drop_enabled(pet)
    pet.simulation.end_drag()
    assert pet._screen_visit is None
