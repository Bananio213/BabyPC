"""The seating preview is compact and never takes the user's mouse or focus."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetrics
from PySide6.QtWidgets import QApplication, QLineEdit


SPEC = importlib.util.spec_from_file_location(
    'babby_test_screen_drop_hint',
    Path(__file__).resolve().parents[1] / 'app' / 'screen_drop_hint.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


@pytest.fixture
def hint():
    application = QApplication.instance() or QApplication([])
    widget = MODULE.DropHint()
    yield application, widget
    widget.close()


def rect(left, top, right, bottom):
    return SimpleNamespace(left=left, top=top, right=right, bottom=bottom)


def surface(left=-2000, right=2000, y=300):
    return SimpleNamespace(id='panel', kind='visual', left=left, right=right, y=y)


@pytest.mark.parametrize('bounds, x, y', [
    (rect(0, 0, 1920, 1080), 900, 300),
    (rect(-1920, -200, 0, 880), -1200, 300),
    (rect(-1920, -200, 0, 880), -1920, -200),
    (rect(-1920, -200, 0, 880), -1, 879),
    (rect(0, 0, 1920, 1080), 0, 0),
    (rect(0, 0, 1920, 1080), 1919, 1079),
    (rect(10.2, 20.2, 220.8, 125.8), 25, 74),
])
def test_hint_stays_inside_monitor_and_clear_of_target_line(hint, bounds, x, y):
    _, widget = hint
    widget.show_target(surface(y=y), x, bounds)
    assert widget.isVisible()
    geometry = widget.frameGeometry()
    assert bounds.left <= geometry.left()
    assert bounds.top <= geometry.top()
    assert geometry.x() + geometry.width() <= bounds.right
    assert geometry.y() + geometry.height() <= bounds.bottom
    assert 0 < geometry.width() <= 180 and 0 < geometry.height() <= 52
    target = widget._target_world
    assert target.x() == pytest.approx(x)
    assert target.y() == pytest.approx(y)
    assert 0 <= widget._point.x() < widget.width()
    assert 0 <= widget._point.y() < widget.height()
    assert (geometry.y() + geometry.height() <= y - 4
            or geometry.top() >= y + 4)


def test_preview_does_not_request_input_or_activation(hint, monkeypatch):
    application, widget = hint
    editor = QLineEdit()
    editor.show()
    editor.activateWindow()
    editor.setFocus()
    application.processEvents()
    assert application.focusWidget() is editor
    assert application.activeWindow() is editor

    def forbidden(*args, **kwargs):
        pytest.fail('The preview must not request focus, activation, or raising')

    for method in ('setFocus', 'activateWindow', 'raise_'):
        monkeypatch.setattr(widget, method, forbidden)
    widget.show_target(surface(), 900, rect(0, 0, 1920, 1080))
    application.processEvents()
    for flag in (Qt.WindowType.Tool, Qt.WindowType.FramelessWindowHint,
                 Qt.WindowType.WindowStaysOnTopHint,
                 Qt.WindowType.WindowTransparentForInput,
                 Qt.WindowType.WindowDoesNotAcceptFocus):
        assert widget.windowFlags() & flag == flag
    for attribute in (Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                      Qt.WidgetAttribute.WA_ShowWithoutActivating,
                      Qt.WidgetAttribute.WA_TranslucentBackground):
        assert widget.testAttribute(attribute)
    assert not widget.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
    assert widget.focusPolicy() == Qt.FocusPolicy.NoFocus
    # The offscreen plugin does not implement native no-activation semantics;
    # verify the passive Qt/native contract without trying to restore focus.
    assert not widget.hasFocus()
    editor.close()


def test_moving_target_updates_same_window_without_changing_flags(hint):
    _, widget = hint
    bounds = rect(-1920, 0, 0, 1080)
    widget.show_target(surface(y=500), -1000, bounds)
    identity, flags = widget.winId(), widget.windowFlags()
    old_geometry = widget.geometry()
    widget.show_target(surface(y=650), -500, bounds)
    assert widget.winId() == identity
    assert widget.windowFlags() == flags
    assert widget.geometry() != old_geometry
    assert widget._target_world == QPointF(-500, 650)
    image = widget.grab().toImage()
    assert image.width() == widget.width() and image.height() == widget.height()
    assert any(image.pixelColor(x, y).alpha() > 200
               for y in range(image.height()) for x in range(image.width()))
    assert widget.accessibleName() == 'Отпустите — сесть'
    widget.hide()
    assert not widget.isVisible()
    widget.show_target(surface(y=650), -500, bounds)
    assert widget.isVisible()


@pytest.mark.parametrize('point', [(-800, 400), QPointF(-800, 400)])
def test_search_explains_cursor_aiming_without_promising_a_seat(hint, point):
    _, widget = hint
    bounds = rect(-1920, 0, 0, 1080)
    widget.show_target(surface(), -900, bounds)
    identity, flags = widget.winId(), widget.windowFlags()
    widget.show_search(point, bounds)
    assert widget.isVisible()
    assert widget.winId() == identity and widget.windowFlags() == flags
    assert widget.accessibleName() == 'Курсор к краю объекта'
    assert widget._target_world == QPointF(-800, 400)
    assert widget.y() + widget.height() <= 400 - 56 - 4
    image = widget.grab().toImage()
    assert not image.isNull()
    widget.show_target(surface(y=400), -800, bounds)
    assert widget.accessibleName() == 'Отпустите — сесть'


@pytest.mark.parametrize('bounds, point, above', [
    (rect(0, 0, 1920, 1080), (900, 400), True),
    (rect(-1920, -200, 0, 880), (-900, -200), False),
    (rect(0, 0, 1920, 1080), (0, 0), False),
    (rect(0, 0, 1920, 1080), (1919, 1079), True),
    (rect(0, 0, 240, 160), (120, 30), False),
    (rect(0, 0, 240, 160), (120, 130), True),
])
def test_search_frame_cannot_mask_the_edge_search_band(hint, bounds, point, above):
    _, widget = hint
    widget.show_search(point, bounds)
    assert widget.isVisible()
    geometry = widget.frameGeometry()
    assert geometry.left() >= bounds.left and geometry.top() >= bounds.top
    assert geometry.x() + geometry.width() <= bounds.right
    assert geometry.y() + geometry.height() <= bounds.bottom
    if above:
        assert geometry.y() + geometry.height() <= point[1] - 56 - 4
    else:
        assert geometry.top() >= point[1] + 56 + 4
    assert widget._target_world == QPointF(*point)
    assert 0 <= widget._point.x() < widget.width()
    assert 0 <= widget._point.y() < widget.height()


@pytest.mark.parametrize('bounds, point', [
    (rect(0, 0, 240, 160), (120, 80)),
    (rect(0, 0, 240, 100), (120, 50)),
    (rect(10.2, 20.2, 40.8, 55.8), (25, 40)),
    (rect(0, 0, 8, 500), (4, 250)),
])
def test_search_hides_if_neither_side_can_leave_the_search_band_clear(hint, bounds, point):
    _, widget = hint
    widget.show_search((900, 400), rect(0, 0, 1920, 1080))
    assert widget.isVisible()
    widget.show_search(point, bounds)
    assert not widget.isVisible()


@pytest.mark.parametrize('bounds, y', [
    (rect(0, 0, 240, 100), 50),
    (rect(10.2, 20.2, 40.8, 55.8), 40),
    (rect(0, 0, 8, 500), 250),
])
def test_target_hides_if_neither_side_can_leave_the_line_clear(hint, bounds, y):
    _, widget = hint
    widget.show_target(surface(), 900, rect(0, 0, 1920, 1080))
    assert widget.isVisible()
    widget.show_target(surface(y=y), 25, bounds)
    assert not widget.isVisible()


def test_both_prompts_fit_the_compact_label(hint):
    _, widget = hint
    bounds = rect(0, 0, 1920, 1080)
    font = QFont('Segoe UI')
    font.setPixelSize(12)
    font.setWeight(QFont.Weight.DemiBold)
    # Offscreen Qt on Windows has no system font discovery. Load the actual
    # shipped OS font for this measurement, then remove the test registration.
    registered = -1
    if not QFontInfo(font).family():
        font_path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'segoeui.ttf'
        registered = QFontDatabase.addApplicationFont(str(font_path))
        if registered < 0:
            pytest.skip('The offscreen platform has no available fonts')
    try:
        metrics = QFontMetrics(font)
        widget.show_target(surface(), 900, bounds)
        for text in ('Отпустите — сесть', 'Курсор к краю объекта'):
            assert metrics.horizontalAdvance(text) + 12 <= widget._label.width()
            assert metrics.height() <= widget._label.height()
    finally:
        if registered >= 0:
            QFontDatabase.removeApplicationFont(registered)


@pytest.mark.parametrize('bounds, target', [
    (rect(0, 0, 0, 100), surface()),
    (rect(0, 0, 100, 0), surface()),
    (rect(0, 0, 100, 100), surface(y=101)),
    (rect(0, 0, 100, 100), surface(left=110, right=150, y=50)),
    (rect(0, 0, float('inf'), 100), surface(y=50)),
])
def test_stale_or_invalid_target_hides_preview(hint, bounds, target):
    _, widget = hint
    widget.show_target(surface(), 900, rect(0, 0, 1920, 1080))
    assert widget.isVisible()
    widget.show_target(target, 50, bounds)
    assert not widget.isVisible()
