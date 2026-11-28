"""A visible seating offer matches the result of releasing the dragged pet."""
import pytest

from test_mouse_hold import State
from test_screen_manual_drop import (
    assert_manual_seat, folder_scene as folder_scene, hold_over,
)
from test_screen_manual_edges import borders
from test_screen_runtime import scene as scene


def preview(pet):
    pet._screen_preview_at = float('-inf')
    pet.render(0)
    return pet._screen_drop_hint


@pytest.mark.parametrize('point', [(400, 255), (400, 172), (180, 220)])
def test_generous_edge_offer_matches_release_without_precise_aim(scene, point):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    hold_over(pet, point)
    hint = preview(pet)
    assert hint.isVisible() and hint.accessibleName() == 'Отпустите — сесть'
    monitor, surface, x = pet._screen_preview
    assert surface.id == 'window:1' and monitor.key == 'test'
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    assert pet._screen_visit is None and pet.simulation.state == State.DRAGGED
    proposed = x, surface.y
    pet.simulation.end_drag()
    assert_manual_seat(pet, 'window:1')
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == proposed
    assert not hint.isVisible() and pet._screen_preview is None


def test_unreachable_target_explains_cursor_aim_instead_of_offering_a_seat(scene):
    _, controller, _, _, _ = scene
    pet = controller.companions[1]
    hold_over(pet, (400, 269))
    hint = preview(pet)
    assert hint.isVisible() and hint.accessibleName() == 'Курсор к краю объекта'
    assert pet._screen_preview is None
    pet.simulation.end_drag()
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert not hint.isVisible()


def test_visual_preview_is_throttled_unreserved_and_released_outside_target(scene, monkeypatch):
    module, controller, _, provider = borders(scene)
    pet = controller.companions[1]
    now = [100.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    hold_over(pet, (400, 285))
    hint = preview(pet)
    before = len(provider.calls)
    assert hint.isVisible() and pet._screen_preview[1].kind == 'visual_edge'
    assert not controller.screen_world._reservations
    rng = pet._screen_rng.getstate()
    for _ in range(30):
        pet.render(0)
    assert len(provider.calls) == before
    assert pet._screen_rng.getstate() == rng
    now[0] += .13
    pet.drag_to(400, 289)
    assert len(provider.calls) == before + 1
    pet.drag_to(700, 450)
    pet.simulation.end_drag()
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert provider.border is None and pet._screen_drop_visual is None
    assert controller.screen_world.get('visual:panel') is None
    assert not hint.isVisible()


def test_offered_folder_is_rechecked_if_removed_before_release(folder_scene):
    module, controller, records, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    hint = preview(pet)
    assert pet._screen_preview[1].id == 'folder'
    records.pop()
    pet.simulation.end_drag()
    assert pet._screen_visit is None and not hint.isVisible()
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('gate', ['paused', 'hidden', 'interaction_off', 'disabled', 'close'])
def test_preview_does_not_outlive_drag_or_enabled_visible_profile(folder_scene, gate):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    hint = preview(pet)
    assert hint.isVisible()
    if gate == 'paused':
        controller.set_paused(True)
    elif gate == 'hidden':
        controller.visible = False
    elif gate == 'interaction_off':
        pet.config.screen_interaction = False
    elif gate == 'disabled':
        controller.set_profile_enabled('version2', False)
    else:
        pet.close()
    if gate != 'close':
        pet.tick(1 / 60, (400, 300))
        pet.render(0)
    assert not hint.isVisible()
    assert pet._screen_preview is None


def test_classic_drag_has_no_preview_or_new_snap_behavior(scene):
    _, controller, _, _, _ = scene
    pet = controller.companions[0]
    hold_over(pet, (400, 255))
    preview(pet)
    assert pet._screen_drop_hint is None and pet._screen_preview is None
    pet.simulation.end_drag()
    assert pet._screen_visit is None


def test_search_and_confirmed_hints_do_not_mask_a_short_real_detected_border(scene):
    from test_screen_visual_edges import Backend, Worker, geometry, image, line, window
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    hold_over(pet, (500, 305))
    hint = preview(pet)
    assert hint.accessibleName() == 'Курсор к краю объекта'
    backend = Backend()
    backend.value = (window((100, 100, 700, 550)),)

    def capture(bounds):
        left, top, right, bottom = map(int, bounds)
        result = image(right - left, bottom - top)
        if top <= 300 < bottom:
            line(result, 300 - top, max(0, 450 - left), min(right - left, 550 - left))
        return result

    provider = geometry.GeometryProvider(backend=backend, worker=Worker(), capture=capture, own_pid=99)
    controller._screen_provider = provider
    # Isolate the hint mask from the separate character mask. The real
    # detector still receives every visible top-level widget's full frame.
    pet.windows[id(pet.simulation.girl)].hide()
    pet._screen_preview_at = float('-inf')
    module._update_drop_preview(pet)
    assert hint.isVisible() and hint.accessibleName() == 'Отпустите — сесть'
    proposed = pet._screen_preview[2], pet._screen_preview[1].y
    for _ in range(3):
        pet._screen_preview_at = float('-inf')
        module._update_drop_preview(pet)
        assert pet._screen_preview is not None
        assert (pet._screen_preview[2], pet._screen_preview[1].y) == proposed
    pet.simulation.end_drag()
    assert pet._screen_visit is not None and pet._screen_visit.manual
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == proposed == (500, 300)
    assert not hint.isVisible()
