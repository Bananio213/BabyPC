"""Character-owned autonomous visits, independent of drawing and physics RNG."""
import random

import pytest

from test_mouse_hold import State
from test_screen_runtime import scene as scene, step


def natural(pet, mode='balanced', low=25, high=60):
    pet.config.screen_activity = mode
    pet.config.screen_sit_min, pet.config.screen_sit_max = low, high


class MidpointRng(random.Random):
    def __init__(self):
        super().__init__(314159)
        self.samples = []

    def uniform(self, low, high):
        self.samples.append((low, high))
        return (low + high) / 2


@pytest.mark.parametrize('mode,start,cooldown', [
    ('calm', (60, 120), (120, 240)),
    ('balanced', (30, 60), (60, 120)),
    ('lively', (15, 30), (30, 60)),
])
def test_activity_schedules_use_dedicated_rng_without_changing_director(scene, mode, start, cooldown):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet, mode)
    rng = pet._screen_rng = MidpointRng()
    before = pet.simulation.rng.getstate()
    for reason, limits in [('startup', start), ('cooldown', cooldown), ('retry', (20, 35))]:
        module._schedule_visit(pet, reason)
        assert rng.samples[-1] == limits
        assert pet._screen_next_visit == pytest.approx(pet.simulation.elapsed + sum(limits) / 2)
    assert pet.simulation.rng.getstate() == before


@pytest.mark.parametrize('slot', [0, 1])
def test_legacy_retains_fixed_slot_timings_and_fifteen_second_seat(scene, slot):
    module, controller, _, _, _ = scene
    pet = controller.companions[slot]
    pet.config.screen_activity = 'legacy'
    for reason, delay in [('startup', 12 + slot * 7), ('cooldown', 30 + slot * 7), ('retry', 20)]:
        module._schedule_visit(pet, reason)
        assert pet._screen_next_visit == pytest.approx(pet.simulation.elapsed + delay)
    module._seat(pet, controller.screen_world.get('window:1'), 400)
    pet._screen_visit.age = 14.99
    step(pet)
    assert pet._screen_visit.stage == 'exit'


def test_seated_duration_is_sampled_once_after_entry_not_during_climb(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet, low=26, high=34)
    rng = pet._screen_rng = MidpointRng()
    surface = controller.screen_world.get('window:1')
    module._seat(pet, surface, 400, enter=True)
    assert pet._screen_visit.stage == 'enter'
    assert rng.samples == []
    pet._screen_visit.age = pet._screen_visit.duration - 1 / 120
    step(pet)
    current = pet._screen_visit
    assert current.stage == 'seated' and current.age == 0
    assert current.dwell == 30 and rng.samples == [(26, 34)]
    # Editing future duration preferences must not shorten this actual visit.
    pet.config.screen_sit_min = pet.config.screen_sit_max = 10
    current.age = 20
    for _ in range(8):
        pet.render(1)
    assert current.age == 20 and current.dwell == 30
    step(pet)
    assert current.stage == 'seated' and rng.samples == [(26, 34)]
    current.age = 30 - 1 / 120
    step(pet)
    assert current.stage == 'exit'


def test_falling_landmarks_record_only_reached_seats_and_bounded_recent_history(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet)
    assert module.request_perch(pet, 'window:1', 400)
    assert pet._screen_recent == []
    module._clear(pet, falling=False)
    assert pet._screen_recent == []
    surface = controller.screen_world.get('window:1')
    from dataclasses import replace
    for index in range(6):
        module._seat(pet, replace(surface, id=f'seat:{index}', owner=f'owner:{index}'), 400)
    assert len(pet._screen_recent) == 4
    assert [entry[0] for entry in pet._screen_recent] == [f'seat:{index}' for index in range(2, 6)]
    assert all(entry[2] == pet.simulation.elapsed + 180 for entry in pet._screen_recent)
    module._clear(pet, falling=False)
    pet.simulation.elapsed += 181
    step(pet)
    assert pet._screen_recent == []


@pytest.mark.parametrize('dormant', ['paused', 'hidden', 'disabled'])
def test_dormant_seated_visit_cannot_consume_dwell_or_resample_cooldown(scene, monkeypatch, dormant):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet)
    module._seat(pet, controller.screen_world.get('window:1'), 400)
    current = pet._screen_visit
    rng = pet._screen_rng
    if dormant == 'paused':
        controller.set_paused(True)
    elif dormant == 'hidden':
        monkeypatch.setattr(controller, 'visible', False)
    else:
        assert controller.set_profile_enabled('version2', False)
    before = pet.simulation.elapsed, current.age, pet._screen_next_visit, rng.getstate()
    for _ in range(10):
        step(pet)
        module.refresh(controller)
    assert (pet.simulation.elapsed, current.age, pet._screen_next_visit, rng.getstate()) == before


def test_recent_history_and_deadline_follow_character_when_positions_swap(scene):
    module, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    pet = controller.companions[1]
    natural(pet)
    module._seat(pet, controller.screen_world.get('window:1'), 400)
    current = pet._screen_visit
    before = pet._screen_next_visit, pet._screen_rng.getstate(), list(pet._screen_recent)
    selected = coerce_config(controller.config)
    selected.assign(0, 'version2')
    assert controller.update_config(selected)
    assert controller.companions[0] is pet and pet._screen_visit is current
    assert (pet._screen_next_visit, pet._screen_rng.getstate(), pet._screen_recent) == before


@pytest.mark.parametrize('action', ['idle', 'screen_leave', 'drag'])
def test_manual_action_protects_an_idle_character_from_immediate_autonomous_visit(scene, action):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet)
    pet._screen_next_visit = 0
    if action == 'screen_leave':
        module._seat(pet, controller.screen_world.get('window:1'), 400)
        assert pet.command('screen_leave')
        current = pet._screen_visit
        current.age = current.duration
        step(pet)
    elif action == 'drag':
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
    else:
        assert pet.command('idle')
    assert pet._screen_next_visit >= pet.simulation.elapsed + 59
    pet.simulation._set(State.IDLE, 10000)
    pet.simulation.girl.y = pet.simulation.bounds.bottom
    step(pet)
    assert pet._screen_visit is None


def test_failed_autonomous_attempt_gets_one_bounded_retry_without_render_spam(scene, monkeypatch):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet)
    pet._screen_next_visit = 0
    calls = []
    monkeypatch.setattr(module, 'request_perch', lambda *args, **kwargs: calls.append(kwargs) or False)
    step(pet)
    deadline = pet._screen_next_visit
    assert 20 <= deadline <= 35
    for _ in range(15):
        pet.render(1)
        step(pet)
    assert len(calls) == 1 and pet._screen_next_visit == deadline


def test_private_rng_can_be_initialized_reproducibly_without_consuming_simulation(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    original = pet.simulation.rng.getstate()
    pet._screen_rng = None
    first = module._screen_rng(pet)
    assert first is not pet.simulation.rng
    assert first.getstate() == original == pet.simulation.rng.getstate()
    samples = [first.uniform(30, 60) for _ in range(4)]
    pet._screen_rng = None
    second = module._screen_rng(pet)
    assert [second.uniform(30, 60) for _ in range(4)] == samples
    assert pet.simulation.rng.getstate() == original


def test_explicit_perch_ignores_long_autonomous_deadline_and_never_retargets_current_visit(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    natural(pet)
    pet._screen_next_visit = 10000
    assert pet.command('screen_perch')
    current = pet._screen_visit
    assert current is not None
    assert not pet.command('screen_perch')
    assert pet._screen_visit is current


def test_activity_edit_updates_next_deadline_without_interrupting_or_resampling_seat(scene):
    module, controller, _, _, _ = scene
    from copy import copy
    pet = controller.companions[1]
    natural(pet, 'calm')
    rng = pet._screen_rng = MidpointRng()
    pet._screen_next_visit = 240
    updated = copy(pet.config)
    updated.screen_activity = 'lively'
    pet.apply_config(updated)
    assert pet._screen_next_visit == pet.simulation.elapsed + 22.5
    module._seat(pet, controller.screen_world.get('window:1'), 400)
    current = pet._screen_visit
    before = current.dwell, len(rng.samples)
    updated = copy(pet.config)
    updated.screen_activity = 'balanced'
    updated.screen_sit_min = updated.screen_sit_max = 10
    pet.apply_config(updated)
    assert pet._screen_visit is current
    assert (current.dwell, len(rng.samples)) == before
    module._clear(pet, falling=False)
    assert rng.samples[-1] == (60, 120)


def test_noop_or_idle_scale_edit_keeps_existing_character_deadline_and_history(scene):
    module, controller, _, _, _ = scene
    from copy import copy
    pet = controller.companions[1]
    natural(pet)
    module._seat(pet, controller.screen_world.get('window:1'), 400)
    module._clear(pet, falling=False)
    before = pet._screen_next_visit, pet._screen_rng.getstate(), list(pet._screen_recent)
    pet.apply_config(copy(pet.config))
    changed = copy(pet.config)
    changed.scale = .8
    pet.apply_config(changed)
    assert (pet._screen_next_visit, pet._screen_rng.getstate(), pet._screen_recent) == before
