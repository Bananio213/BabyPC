"""Real unmodified mouse gestures can lift Nastya from a screen support."""
from copy import copy

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent, QRegion

from test_mouse_hold import QApplication, State
from test_screen_manual_drop import (
    assert_manual_seat, drop_over, folder_scene as folder_scene,
)
from test_screen_runtime import scene as scene, step, visit
from test_screen_transitions import reach_enter


@pytest.fixture(autouse=True)
def no_modifier(monkeypatch):
    monkeypatch.setattr(QGuiApplication, 'keyboardModifiers', lambda: Qt.KeyboardModifier.NoModifier)
    monkeypatch.setattr(QGuiApplication, 'queryKeyboardModifiers', lambda: Qt.KeyboardModifier.NoModifier)


def mouse(window, kind, position):
    point = QPointF(*position)
    local = point - QPointF(window.pos())
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    event = QMouseEvent(kind, local, point, button, buttons, Qt.KeyboardModifier.NoModifier)
    {QEvent.Type.MouseButtonPress: window.mousePressEvent,
     QEvent.Type.MouseMove: window.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: window.mouseReleaseEvent}[kind](event)


def visible_points(window):
    image, mask = window._pixmap.toImage(), window.mask()
    opaque = next(QPoint(x, y) for y in range(image.height()) for x in range(image.width())
                  if image.pixelColor(x, y).alpha() >= 250 and mask.contains(QPoint(x, y)))
    transparent = next(QPoint(x, y) for y in range(image.height()) for x in range(image.width())
                       if image.pixelColor(x, y).alpha() == 0 and not mask.contains(QPoint(x, y)))
    bottom = max(y + 1 for y in range(image.height()) for x in range(image.width())
                 if image.pixelColor(x, y).alpha() > 20)
    return opaque, transparent, window.y() + bottom


def pickup_with_mouse(module, controller, pet):
    window = pet.windows[id(pet.simulation.girl)]
    assert window._interactive, 'A seated Nastya must accept an ordinary drag without Alt'
    assert not window.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    opaque, transparent, feet = visible_points(window)
    mask = window.mask()
    assert mask.contains(opaque) and not mask.contains(transparent)
    assert mask == QRegion(window._pixmap.mask()), 'Enabling input must retain the sprite hit mask'
    point = window.mapToGlobal(opaque)
    origin = (point.x(), point.y())
    at_pickup = []
    window.drag_started.connect(lambda *_: at_pickup.append(pet.simulation.girl.y))
    mouse(window, QEvent.Type.MouseButtonPress, origin)
    # Preserve the existing short-click quick reply: dragging starts after
    # crossing Qt's normal drag distance rather than inventing a new gesture.
    moved = (origin[0] + QApplication.startDragDistance() + 12, origin[1] - 30)
    mouse(window, QEvent.Type.MouseMove, moved)
    assert window._dragging and pet.simulation.state == State.DRAGGED
    assert pet._screen_visit is None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None
    assert at_pickup == pytest.approx([feet], abs=1), 'Switching from pelvis to feet must preserve visible height'
    assert window.mask() == QRegion(window._pixmap.mask()), 'Drag rendering must keep its own sprite hit mask'
    # Rendering or cursor proximity after pickup must not terminate the hold.
    previous = pet.simulation.girl.x, pet.simulation.girl.y
    moved = (moved[0] + 25, moved[1] - 20)
    mouse(window, QEvent.Type.MouseMove, moved)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == pytest.approx((previous[0] + 25, previous[1] - 20))
    step(pet, cursor=moved)
    assert window._dragging and pet.simulation.state == State.DRAGGED
    assert pet._screen_visit is None and window._interactive
    return window


@pytest.mark.parametrize('preset', ['default', 'outfit_03', 'outfit_04'])
@pytest.mark.parametrize('placement', ['manual', 'autonomous'])
def test_every_nastya_look_can_be_picked_up_and_placed_again(folder_scene, preset, placement):
    module, controller, _, _, _ = folder_scene
    pet = controller.companions[1]
    selected = copy(pet.config)
    selected.character_preset = preset
    pet.apply_config(selected)
    if placement == 'manual':
        drop_over(pet)
        assert_manual_seat(pet)
    else:
        visit(module, pet, 'folder', 400)
        assert pet._screen_visit.manual is False
    pet.render(0)
    window = pickup_with_mouse(module, controller, pet)
    # The actual window's release must still choose a new manual seat even
    # while the previous surface is in the automatic revisit cooldown.
    mouse(window, QEvent.Type.MouseMove, (400, 300))
    mouse(window, QEvent.Type.MouseButtonRelease, (400, 300))
    assert not window._dragging
    assert_manual_seat(pet)
    pet.render(0)
    assert window._interactive


@pytest.mark.parametrize('stage', ['enter', 'exit'])
def test_authored_support_transitions_can_also_be_interrupted_by_mouse(scene, stage):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    reach_enter(module, controller, pet)
    if stage == 'exit':
        for _ in range(180):
            step(pet)
            if pet._screen_visit.seated:
                break
        assert pet.command('screen_leave')
    assert pet._screen_visit.stage == stage
    pet.render(0)
    pickup_with_mouse(module, controller, pet)


def test_cursor_can_approach_an_autonomously_seated_nastya_before_pickup(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    current = pet._screen_visit
    point = pet.simulation.girl.x, pet.simulation.girl.y
    for index in range(120):
        if index % 30 == 0:
            module.refresh(controller)
        step(pet, cursor=point)
        assert pet._screen_visit is current, 'Approaching with the mouse must not evict the pet before pickup'
        assert current.seated and not pet._screen_yield
    pickup_with_mouse(module, controller, pet)


def test_classic_retains_alt_capture_and_click_through_when_seated(scene, monkeypatch):
    module, controller, _, _, _ = scene
    pet = controller.companions[0]
    visit(module, pet)
    window = pet.windows[id(pet.simulation.girl)]
    assert not window._interactive
    assert window.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    opaque, _, _ = visible_points(window)
    point = window.mapToGlobal(opaque)
    mouse(window, QEvent.Type.MouseButtonPress, (point.x(), point.y()))
    assert pet._screen_visit is not None and pet.simulation.state != State.DRAGGED
    monkeypatch.setattr(QGuiApplication, 'queryKeyboardModifiers', lambda: Qt.KeyboardModifier.AltModifier)
    pet.render(0)
    assert window._interactive
