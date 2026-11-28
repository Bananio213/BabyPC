"""A deliberate drag release seats Nastya on the object under the pointer."""
from copy import copy
import time

import pytest

from test_mouse_hold import State
from test_screen_runtime import box, scene as scene, step


@pytest.fixture
def folder_scene(scene):
    module, controller, records, _, _ = scene
    desktop = box('desktop', (0, 0, 800, 600))
    desktop['support'] = False
    records[:] = [desktop, box('folder', (370, 280, 430, 330), kind='icon',
                              owner='desktop', owner_rect=(0, 0, 800, 600))]
    module.refresh(controller)
    return scene


def hold_over(pet, point=(400, 300)):
    sim = pet.simulation
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(*point)
    # Deliberately release after holding still; synthetic drag_to has otherwise
    # generated a fast throw rather than a placement gesture.
    sim.reaction.last_motion = 0
    sim.cursor.velocity = (0, 0)
    assert sim.state == State.DRAGGED


def drop_over(pet, point=(400, 300)):
    hold_over(pet, point)
    pet.simulation.end_drag()
    return pet._screen_visit


def assert_manual_seat(pet, surface='folder'):
    current = pet._screen_visit
    assert current is not None, 'Release over a visible object must seat immediately'
    assert current.surface_id == surface
    assert current.manual is True and current.seated and current.stage == 'seated'
    assert 10 <= current.dwell <= 15
    assert pet.simulation.state == State.SIT
    assert pet.simulation.girl.vx == pet.simulation.girl.vy == 0
    return current


def test_native_window_release_signal_uses_manual_seating_handler(folder_scene):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    pet.windows[id(pet.simulation.girl)].drag_ended.emit()
    assert_manual_seat(pet)


@pytest.mark.parametrize('last_move,release_point,seated', [
    ((400, 300), (650, 300), False),
    ((650, 300), (400, 300), True),
])
def test_native_release_event_uses_its_own_final_pointer(folder_scene, last_move, release_point, seated):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet, last_move)
    window = pet.windows[id(pet.simulation.girl)]
    window._dragging = True
    event = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(*release_point),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mouseReleaseEvent(event)
    if seated:
        assert_manual_seat(pet)
    else:
        assert pet._screen_visit is None and pet.simulation.state == State.FALL


@pytest.mark.parametrize('preset', ['default', 'outfit_03', 'outfit_04'])
@pytest.mark.parametrize('facing,scale', [(-1, .8), (1, 1.3)])
def test_release_over_folder_immediately_uses_own_seat_and_short_duration(folder_scene, preset, facing, scale):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    selected = copy(pet.config)
    selected.character_preset, selected.scale = preset, scale
    pet.apply_config(selected)
    pet.simulation.girl.facing = facing
    drop_over(pet)
    current = assert_manual_seat(pet)
    assert pet.simulation.girl.y == 280
    reservation = controller.screen_world.reservation(module._actor_id(pet))
    assert reservation is not None and reservation.surface_id == 'folder'
    pet.render(0)
    window = pet.windows[id(pet.simulation.girl)]
    cx, cy = pet._screen_poses.contact(current.age, scale, facing)
    assert window.x() + cx == pytest.approx(pet.simulation.girl.x, abs=1)
    assert window.y() + cy == pytest.approx(280, abs=1)


@pytest.mark.parametrize('activity', ['legacy', 'calm', 'balanced', 'lively'])
def test_manual_duration_is_independent_of_autonomous_habits(folder_scene, activity):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    pet.config.screen_activity = activity
    pet.config.screen_sit_min = pet.config.screen_sit_max = 120
    drop_over(pet)
    assert_manual_seat(pet)
    assert pet.config.screen_sit_min == pet.config.screen_sit_max == 120


def test_first_profile_retains_existing_drag_release_physics(folder_scene):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[0]
    drop_over(pet)
    assert pet._screen_visit is None
    assert pet.simulation.state == State.FALL
    assert pet.simulation.girl.y != 280


def test_release_without_object_preserves_ordinary_ground_physics(folder_scene):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    drop_over(pet, (730, 500))
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    assert pet.simulation.girl.x == pytest.approx(730)
    assert pet.simulation.girl.y == pytest.approx(pet.simulation.bounds.bottom)
    # The existing ground-release gesture already chooses an ordinary floor
    # sit. It must remain a floor pose without a screen-world contact.
    assert pet.simulation.state == State.SIT


def test_fast_throw_without_target_preserves_fall_and_momentum(folder_scene):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet, (650, 300))
    sim = pet.simulation
    sim.reaction.last_motion = time.perf_counter()
    sim.reaction.throw_velocity = (1500, -600)
    sim.end_drag()
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    assert sim.state == State.FALL and sim.girl.vx > 200


def test_pointer_over_icon_is_an_explicit_target_even_after_fast_drag(folder_scene):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    pet.simulation.reaction.last_motion = time.perf_counter()
    pet.simulation.reaction.throw_velocity = (1500, -600)
    pet.simulation.end_drag()
    assert_manual_seat(pet)


def test_release_uses_last_drag_position_after_pointer_leaves_folder(folder_scene):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    pet.drag_to(650, 300)
    pet.simulation.reaction.last_motion = 0
    pet.simulation.cursor.velocity = (0, 0)
    pet.simulation.end_drag()
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_release_over_window_body_does_not_snap_to_distant_top_edge(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    drop_over(pet, (400, 400))
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_release_refreshes_geometry_before_using_a_folder_that_has_disappeared(folder_scene):
    module, controller, records, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    records.pop()
    # The previous world snapshot still contains the icon until the release
    # obtains a fresh observation; a vanished icon must never become a seat.
    assert controller.screen_world.get('folder') is not None
    pet.simulation.end_drag()
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('status', [{'pending': True}, {'lost': True}])
def test_provider_cannot_confirm_folder_so_release_preserves_ordinary_physics(folder_scene, monkeypatch, status):
    module, controller, _, provider, _ = folder_scene
    monkeypatch.setattr(provider, 'tracking', lambda *args: status, raising=False)
    pet = controller.companions[1]
    drop_over(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('gate', ['interaction_off', 'disabled', 'paused', 'hidden', 'missing_poses'])
def test_inactive_or_unsupported_profile_cannot_be_seated_by_release(folder_scene, monkeypatch, gate):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    hold_over(pet)
    if gate == 'interaction_off':
        pet.config.screen_interaction = False
    elif gate == 'disabled':
        assert controller.set_profile_enabled('version2', False)
    elif gate == 'paused':
        controller.set_paused(True)
    elif gate == 'hidden':
        monkeypatch.setattr(controller, 'visible', False)
    else:
        pet._screen_poses = None
    pet.simulation.end_drag()
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('obstacle', ['occupied', 'occluded', 'monitor_edge'])
def test_invalid_target_never_creates_contact_or_reservation(folder_scene, obstacle):
    module, controller, records, _, _ = folder_scene
    pet = controller.companions[1]
    point = (400, 300)
    if obstacle == 'occupied':
        other = controller.companions[0]
        half, above, below, contact = module._base_dimensions(other)
        assert controller.screen_world.reserve(module._actor_id(other), 'folder', 400, half,
                                               above=above, below=below, contact_halfwidth=contact)
    elif obstacle == 'occluded':
        records.append(box('foreground', (300, 150, 500, 380), z=-1))
        module.refresh(controller)
    else:
        records[1] = box('folder', (0, 10, 30, 50), kind='icon',
                         owner='desktop', owner_rect=(0, 0, 800, 600))
        point = (15, 30)
        module.refresh(controller)
    drop_over(pet, point)
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_release_cursor_does_not_immediately_evict_manually_placed_character(folder_scene, monkeypatch):
    module, controller, _, _, _ = folder_scene
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    monkeypatch.setattr(QGuiApplication, 'queryKeyboardModifiers', lambda: Qt.KeyboardModifier.NoModifier)
    pet = controller.companions[1]
    drop_over(pet)
    current = assert_manual_seat(pet)
    for index in range(240):
        if index % 60 == 0:
            module.refresh(controller)
        step(pet, cursor=(400, 300))
        assert pet._screen_visit is current and current.seated
        assert pet.windows[id(pet.simulation.girl)]._interactive
    assert current.age == pytest.approx(4)
    monkeypatch.setattr(QGuiApplication, 'queryKeyboardModifiers', lambda: Qt.KeyboardModifier.AltModifier)
    step(pet, cursor=(400, 300))
    assert pet.windows[id(pet.simulation.girl)]._interactive
    pet.begin_drag(400, 230)
    assert pet._screen_visit is None and pet.simulation.state == State.DRAGGED
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('activity', ['legacy', 'balanced'])
@pytest.mark.parametrize('dormant', ['paused', 'hidden', 'redraw'])
def test_manual_dwell_freezes_while_dormant_or_only_redrawing(folder_scene, monkeypatch, activity, dormant):
    _, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    pet.config.screen_activity = activity
    drop_over(pet)
    current = assert_manual_seat(pet)
    before = current.age, current.dwell, pet.simulation.elapsed
    if dormant == 'paused':
        controller.set_paused(True)
    elif dormant == 'hidden':
        monkeypatch.setattr(controller, 'visible', False)
    for _ in range(15):
        if dormant == 'redraw':
            pet.render(.5)
        else:
            step(pet)
    assert pet._screen_visit is current
    assert (current.age, current.dwell, pet.simulation.elapsed) == before


def test_short_dwell_finishes_with_authored_exit_without_landing_on_same_object(folder_scene):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    drop_over(pet)
    current = assert_manual_seat(pet)
    current.age = current.dwell - 1 / 120
    step(pet)
    assert pet._screen_visit is current and current.stage == 'exit'
    assert pet._screen_poses.has_transition('exit')
    for _ in range(90):
        step(pet)
        if pet._screen_visit is None:
            break
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    assert pet.simulation.state == State.FALL
    for _ in range(20):
        step(pet)
        assert pet._screen_visit is None


def test_explicit_manual_placement_ignores_recent_visit_and_autonomous_cooldown(folder_scene):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    drop_over(pet)
    assert_manual_seat(pet)
    assert pet.command('screen_leave')
    for _ in range(90):
        step(pet)
        if pet._screen_visit is None:
            break
    assert pet._screen_visit is None
    assert pet._screen_next_visit > pet.simulation.elapsed
    assert pet._screen_ignore['folder'] > pet.simulation.elapsed
    drop_over(pet)
    assert_manual_seat(pet)
    assert controller.screen_world.reservation(module._actor_id(pet)) is not None


def test_manual_contact_follows_moved_folder_and_falls_when_folder_disappears(folder_scene):
    module, controller, records, _, _ = folder_scene
    pet = controller.companions[1]
    drop_over(pet)
    current = assert_manual_seat(pet)
    records[1] = box('folder', (420, 320, 480, 370), kind='icon',
                     owner='desktop', owner_rect=(0, 0, 800, 600))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is current and current.seated
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == (450, 320)
    records.pop()
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_manual_duration_and_contact_follow_identity_through_settings_edit_and_swap(folder_scene):
    _, controller, _, _, _ = folder_scene
    from app.character_profiles import coerce_config
    pet = controller.companions[1]
    drop_over(pet)
    current = assert_manual_seat(pet)
    step(pet)
    before = current.age, current.dwell, current.attachment
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'screen_activity': 'calm', 'screen_sit_min': 100,
                                      'screen_sit_max': 150})
    selected.assign(0, 'version2')
    assert controller.update_config(selected)
    assert controller.companions[0] is pet and pet._screen_visit is current
    assert current.manual is True
    assert (current.age, current.dwell, current.attachment) == before
