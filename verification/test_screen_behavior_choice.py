"""Natural exploration chooses comfortable, varied and reachable supports."""
import random

import pytest

from test_screen_runtime import box, scene as scene


def natural_scene(scene, records):
    runtime, controller, observed, _, _ = scene
    pet = controller.companions[1]
    pet.config.screen_activity = 'balanced'
    pet._screen_rng = random.Random(42)
    pet._screen_recent = []
    observed[:] = records
    runtime.refresh(controller)
    return runtime, controller, pet


def test_recently_reached_support_loses_to_comparable_fresh_support(scene):
    runtime, _, pet = natural_scene(scene, [
        box('owner', (200, 200, 600, 520)),
        box('fresh', (310, 290, 480, 315), owner='owner',
            owner_rect=(200, 200, 600, 520), kind='toolbar'),
    ])
    pet._screen_recent = [('owner', 'owner', pet.simulation.elapsed + 180)]
    choices = runtime._choices(pet, (790, 10))
    assert choices and choices[0][1].id == 'fresh'


def test_roomy_ledge_preferred_over_nearby_tiny_button(scene):
    runtime, _, pet = natural_scene(scene, [
        box('owner', (200, 220, 600, 520)),
        box('button', (400, 260, 412, 280), kind='button', owner='owner',
            owner_rect=(200, 220, 600, 520)),
    ])
    choices = runtime._choices(pet, (790, 10))
    assert any(surface.id == 'button' for _, surface, _ in choices)
    assert choices[0][1].id == 'owner'


def test_natural_choices_respect_ignore_period_and_keep_single_fallback(scene):
    runtime, _, pet = natural_scene(scene, [box()])
    pet._screen_ignore['window:1'] = pet.simulation.elapsed + 3
    assert runtime._choices(pet, (790, 10)) == []
    pet._screen_ignore.clear()
    pet._screen_recent = [('window:1', 'window:1', pet.simulation.elapsed + 180)]
    assert runtime._choices(pet, (790, 10))


def test_expired_history_does_not_change_ranking(scene):
    runtime, _, pet = natural_scene(scene, [box()])
    baseline = [(score, surface.id, x) for score, surface, x in runtime._choices(pet)]
    pet._screen_recent = [('window:1', 'window:1', pet.simulation.elapsed - 1)]
    assert [(score, surface.id, x) for score, surface, x in runtime._choices(pet)] == baseline


def test_choices_do_not_change_rng_or_retarget_active_visit(scene):
    runtime, _, pet = natural_scene(scene, [box()])
    before = pet._screen_rng.getstate()
    assert runtime._choices(pet)
    assert pet._screen_rng.getstate() == before
    assert runtime.request_perch(pet, 'window:1', 400)
    visit = pet._screen_visit
    attachment = visit.attachment
    assert not runtime.request_perch(pet, cursor=(790, 10))
    assert pet._screen_visit is visit and pet._screen_visit.attachment is attachment


def test_cursor_cannot_overlap_candidate_body_at_large_scale(scene):
    runtime, controller, pet = natural_scene(scene, [box()])
    pet.config.scale = 1.6
    half, above, below, contact = runtime._dimensions(pet)
    cursor = (400, 220 - above / 2)
    choices = runtime._choices(pet, cursor)
    assert choices
    for _, surface, x in choices:
        dx = max(x - half - cursor[0], 0, cursor[0] - x - half)
        dy = max(surface.y - above - cursor[1], 0, cursor[1] - surface.y - below)
        assert (dx * dx + dy * dy) ** .5 >= 130 - 1e-6
        assert surface.monitor == pet._monitor_key
        assert controller.screen_world.available(surface.id, x, half, str(id(pet)),
                                                above=above, below=below, contact_halfwidth=contact)


@pytest.mark.parametrize('seed', [0, 5, 42])
def test_automatic_choice_is_reproducible_and_reserves_its_selected_support(scene, seed):
    runtime, controller, pet = natural_scene(scene, [
        box('owner', (200, 220, 600, 520)),
        box('toolbar', (300, 250, 500, 270), kind='toolbar', owner='owner',
            owner_rect=(200, 220, 600, 520)),
    ])
    samples = []
    for _ in range(2):
        pet._screen_rng.seed(seed)
        pet._screen_recent.clear()
        pet._screen_ignore.clear()
        pet.simulation.girl.x, pet.simulation.girl.y = 100, pet.simulation.bounds.bottom
        from app.models import State
        pet.simulation._set(State.IDLE, 10000)
        assert runtime.request_perch(pet, cursor=(790, 10))
        support = pet._screen_visit.surface_id
        reservation = controller.screen_world.reservation(str(id(pet)))
        assert reservation.surface_id == support
        samples.append((support, reservation.x))
        runtime._clear(pet, falling=False)
    assert samples[0] == samples[1]


def test_comparable_supports_are_varied_without_weighting_their_point_count(scene):
    runtime, _, pet = natural_scene(scene, [
        box('owner', (200, 220, 600, 520)),
        box('toolbar', (300, 250, 500, 270), kind='toolbar', owner='owner',
            owner_rect=(200, 220, 600, 520)),
    ])
    reached = set()
    for seed in range(24):
        pet._screen_rng.seed(seed)
        pet._screen_ignore.clear()
        pet.simulation.girl.x, pet.simulation.girl.y = 100, pet.simulation.bounds.bottom
        from app.models import State
        pet.simulation._set(State.IDLE, 10000)
        assert runtime.request_perch(pet, cursor=(790, 10))
        reached.add(pet._screen_visit.surface_id)
        runtime._clear(pet, falling=False)
    assert reached == {'owner', 'toolbar'}
