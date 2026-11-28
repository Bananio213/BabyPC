"""A forgiving manual search never broadens an attached visual contact."""
import math

import pytest
from PySide6.QtGui import QColor, QPainter

from test_screen_visual_edges import image, monitor, provider, window


class PanelCapture:
    def __init__(self, y=300, scale=1):
        self.y, self.scale, self.calls = y, scale, []

    def __call__(self, bounds):
        self.calls.append(bounds)
        left, top, right, bottom = map(int, bounds)
        result = image((right - left) * self.scale, (bottom - top) * self.scale)
        painter = QPainter(result)
        painter.fillRect(0, (self.y - top) * self.scale,
                         result.width(), result.height(), QColor(30, 30, 30))
        painter.end()
        result.setDevicePixelRatio(self.scale)
        return result


def subject_with_panel(y=300, scale=1):
    subject, now, backend, _capture = provider()
    capture = PanelCapture(y, scale)
    subject.capture = capture
    return subject, now, backend, capture


def test_default_search_keeps_its_original_radius_and_capture_size():
    subject, _now, _backend, capture = subject_with_panel(335)
    assert subject.visual_target((500, 300), [monitor()]) is None
    assert capture.calls == [(260, 268, 740, 333)]
    capture.y = 324
    assert subject.visual_target((500, 300), [monitor()])['rect'][1] == 324


@pytest.mark.parametrize('offset', [-48, -35, 35, 48])
def test_explicit_48_pixel_radius_finds_a_boundary_on_both_sides(offset):
    subject, _now, _backend, capture = subject_with_panel(300 + offset)
    selected = subject.visual_target((500, 300), [monitor()], snap=48)
    assert selected['rect'][1] == 300 + offset
    assert capture.calls == [(260, 244, 740, 357)]
    assert selected in subject.poll([monitor()])


@pytest.mark.parametrize('offset', [-55, -49, 49, 55])
def test_capture_margin_does_not_enlarge_the_requested_snap_radius(offset):
    subject, _now, _backend, capture = subject_with_panel(300 + offset)
    assert subject.visual_target((500, 300), [monitor()], snap=48) is None
    assert capture.calls == [(260, 244, 740, 357)]


@pytest.mark.parametrize('snap', [-1, 64.01, math.nan, math.inf, -math.inf, None, 'invalid'])
def test_invalid_radius_is_a_miss_without_capturing(snap):
    subject, _now, _backend, capture = subject_with_panel()
    assert subject.visual_target((500, 300), [monitor()], snap=snap) is None
    assert capture.calls == []


def test_zero_radius_requires_exact_contact_and_maximum_radius_is_bounded():
    subject, _now, _backend, capture = subject_with_panel()
    assert subject.visual_target((500, 300), [monitor()], snap=0)['rect'][1] == 300
    assert capture.calls[-1] == (260, 292, 740, 309)
    capture.y = 364
    assert subject.visual_target((500, 300), [monitor()], snap=64)['rect'][1] == 364
    assert capture.calls[-1] == (260, 228, 740, 373)


def test_negative_monitor_mixed_dpi_and_fractional_owner_clip_the_wide_capture():
    subject, _now, backend, capture = subject_with_panel(-712, scale=2)
    backend.value = (window((-1980.5, -1560.5, -10.5, -20.5)),)
    display = monitor(logical=(-1000, -800, 0, 0), native=(-2000, -1600, 0, 0))
    selected = subject.visual_target((-970, -760), [display], snap=48)
    assert selected['rect'][1] == -712
    assert selected['owner_rect'] == (-990.25, -780.25, -5.25, -10.25)
    assert capture.calls == [(-990, -780, -730, -703)]
    assert selected['rect'][0] >= selected['owner_rect'][0]
    assert selected['rect'][2] <= selected['owner_rect'][2]


@pytest.mark.parametrize('new_offset', [3, 20, 48])
def test_wide_initial_search_keeps_narrow_validation_without_retargeting(new_offset):
    subject, now, _backend, capture = subject_with_panel(348)
    selected = subject.visual_target((500, 300), [monitor()], snap=48)
    capture.y = 348 + new_offset
    now[0] = 0.3
    assert not any(item['kind'] == 'visual_edge' for item in subject.poll([monitor()]))
    assert subject.tracking(selected['id'], [monitor()])['lost']
    assert capture.calls[-1] == (260, 316, 740, 381)


def test_wide_preview_publications_stay_bounded_and_release_stops_capture():
    subject, now, _backend, capture = subject_with_panel()
    selected = []
    for y in (200, 300, 400):
        capture.y = y
        selected.append(subject.visual_target((500, y - 40), [monitor()], snap=48))
    assert len(subject._visual_edges) == 2
    assert selected[0]['id'] not in subject._visual_edges
    for target in selected:
        subject.release_visual(target['id'])
    count = len(capture.calls)
    now[0] = 1
    assert not any(item['kind'] == 'visual_edge' for item in subject.poll([monitor()]))
    assert len(capture.calls) == count
