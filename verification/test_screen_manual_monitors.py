"""The final release event uses the permitted physical monitor topology."""
from copy import copy

import pytest

from test_mouse_hold import State
from test_screen_manual_drop import hold_over
from test_screen_runtime import box, scene as scene

from app.monitor_topology import Monitor, MonitorTopology, Rect
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent


@pytest.fixture
def release_scene(scene, request):
    module, controller, records, _, _ = scene
    layout, crossing = request.param
    source = Monitor('test', 'Source', Rect(0, 0, 800, 600),
                     Rect(0, 0, 800, 560), True, Rect(0, 0, 800, 600))
    bounds, native = {
        'left': (Rect(-800, 0, 0, 600), Rect(-800, 0, 0, 600)),
        # Qt logical coordinates can have a gap even for physically adjacent
        # displays. The final event is already logical; never scale it again.
        'right_dpi_gap': (Rect(1600, 0, 2400, 600), Rect(800, 0, 2400, 1200)),
        'above_negative_dpi': (Rect(0, -600, 800, 0), Rect(0, -900, 1200, 0)),
        'disconnected': (Rect(1600, 0, 2400, 600), Rect(900, 0, 2500, 1200)),
    }[layout]
    work = Rect(bounds.left, bounds.top, bounds.right, bounds.bottom - 40)
    target = Monitor('target', 'Target', bounds, work, native_bounds=native)
    controller._monitor_topology = MonitorTopology((source, target))
    pet = controller.companions[1]
    selected = copy(pet.config)
    selected.monitor_id, selected.allow_monitor_crossing = 'test', crossing
    pet.apply_config(selected)
    x, y = (bounds.left + bounds.right) / 2, (bounds.top + bounds.bottom) / 2
    owner_rect = bounds.left, bounds.top, bounds.right, bounds.bottom
    desktop = box('desktop', owner_rect)
    desktop.update(monitor=target.key, support=False)
    folder = box('folder', (x - 30, y - 20, x + 30, y + 30), kind='icon',
                 owner='desktop', owner_rect=owner_rect)
    folder['monitor'] = target.key
    records[:] = [desktop, folder]
    module.refresh(controller)
    return module, controller, pet, source, target, (x, y)


def release_at(pet, point, monkeypatch):
    # No final mouseMove is delivered: this is the Windows event-coalescing
    # case, not a synthetic move followed by an equivalent release signal.
    hold_over(pet, (400, 300))
    window = pet.windows[id(pet.simulation.girl)]
    window._dragging = True
    commits = []
    monkeypatch.setattr(window, 'move', lambda *args: commits.append(('move', args)))
    monkeypatch.setattr(window, 'resize', lambda *args: commits.append(('resize', args)))
    event = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(*point),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    window.mouseReleaseEvent(event)
    assert commits == [], 'Resolving a release must not draw an intermediate drag frame'
    assert not window._dragging
    assert getattr(window, '_screen_release_cursor', None) is None
    assert pet._screen_drop_cursor is None


@pytest.mark.parametrize('release_scene', [
    (layout, crossing) for layout in ('left', 'right_dpi_gap', 'above_negative_dpi')
    for crossing in (False, True)
], indirect=True)
def test_actual_release_updates_monitor_only_when_crossing_is_permitted(release_scene, monkeypatch):
    module, controller, pet, source, target, point = release_scene
    crossing = pet.config.allow_monitor_crossing
    release_at(pet, point, monkeypatch)
    reservation = controller.screen_world.reservation(module._actor_id(pet))
    if crossing:
        assert pet._monitor_key == target.key
        assert pet._screen_visit is not None and pet._screen_visit.manual
        assert pet._screen_visit.surface_id == 'folder'
        assert 10 <= pet._screen_visit.dwell <= 15
        assert pet.simulation.state == State.SIT
        assert (pet.simulation.girl.x, pet.simulation.girl.y) == (point[0], point[1] - 20)
        assert reservation is not None and reservation.surface_id == 'folder'
        area = target.work_area
    else:
        assert pet._monitor_key == source.key
        assert pet._screen_visit is None and reservation is None
        assert pet.simulation.state == State.FALL
        area = source.work_area
    actual = pet.simulation.bounds
    assert (actual.left, actual.top, actual.right, actual.bottom) == (
        area.left, area.top, area.right, area.bottom)
    assert pet.config.monitor_id == 'test', 'A placement never changes the saved home monitor'


@pytest.mark.parametrize('release_scene', [('disconnected', True)], indirect=True)
def test_actual_release_never_crosses_a_disconnected_physical_gap(release_scene, monkeypatch):
    module, controller, pet, source, _, point = release_scene
    release_at(pet, point, monkeypatch)
    assert pet._monitor_key == source.key
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('release_scene', [('left', True)], indirect=True)
def test_rejected_cross_monitor_release_preserves_existing_fallback_bounds(release_scene, monkeypatch):
    module, controller, pet, source, _, point = release_scene
    # The pointer reaches another display, but no explicit manual seat can be
    # committed. The archived fallback still owns its last physical drag state.
    controller._screen_provider.records.pop()
    module.refresh(controller)
    release_at(pet, point, monkeypatch)
    assert pet._monitor_key == source.key
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert pet.simulation.bounds.left == source.work_area.left
    assert pet.simulation.bounds.right == source.work_area.right
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('release_scene', [('left', True)], indirect=True)
def test_original_profile_keeps_its_drag_physics_on_coalesced_release(release_scene, monkeypatch):
    module, controller, _, source, _, point = release_scene
    pet = controller.companions[0]
    selected = copy(pet.config)
    selected.monitor_id, selected.allow_monitor_crossing = 'test', True
    pet.apply_config(selected)
    release_at(pet, point, monkeypatch)
    assert pet._monitor_key == source.key
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert pet.simulation.bounds.left == source.work_area.left
    assert pet.simulation.bounds.right == source.work_area.right
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
