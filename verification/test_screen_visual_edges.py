"""Local visual ledges stay bounded, self-masked and tied to a live HWND."""
import importlib.util
from pathlib import Path
import random
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage


spec = importlib.util.spec_from_file_location(
    'visual_geometry_under_test', Path(__file__).resolve().parents[1] / 'app/screen_geometry.py')
geometry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(geometry)


def image(width=480, height=65, level=24):
    result = QImage(width, height, QImage.Format.Format_RGBA8888)
    result.fill(QColor(level, level, level))
    return result


def line(result, y=32, start=0, end=None, contrast=6):
    for x in range(start, result.width() if end is None else end):
        result.setPixelColor(x, y, QColor(24 + contrast, 24 + contrast, 24 + contrast))
    return result


def rectangle(bounds):
    return SimpleNamespace(**dict(zip(('left', 'top', 'right', 'bottom'), bounds)))


def monitor(key='one', logical=(0, 0, 1000, 800), native=None):
    return SimpleNamespace(key=key, bounds=rectangle(logical),
                           native_bounds=rectangle(native) if native else None)


def window(bounds=(100, 100, 900, 700), hwnd=7, pid=9, z=0, **kwargs):
    return dict(rect=bounds, hwnd=hwnd, pid=pid, z=z, visible=True, **kwargs)


class Backend:
    def __init__(self):
        self.value = (window(),)

    def windows(self):
        return self.value


class Worker:
    def result(self):
        return None

    def request(self, _targets):
        pass

    def close(self):
        pass


class Capture:
    def __init__(self, y=300):
        self.y, self.calls, self.fail = y, [], False

    def __call__(self, bounds):
        self.calls.append(bounds)
        if self.fail:
            return None
        left, top, right, bottom = map(int, bounds)
        result = image(right - left, bottom - top)
        if top <= self.y < bottom:
            line(result, self.y - top)
        return result


def provider():
    now, backend, capture = [0.0], Backend(), Capture()
    result = geometry.GeometryProvider(backend=backend, worker=Worker(), own_pid=99,
                                       capture=capture, clock=lambda: now[0])
    return result, now, backend, capture


@pytest.mark.parametrize('contrast', [2, 3, 6, 10, 80])
def test_thin_dark_theme_border_survives_low_contrast(contrast):
    edges = geometry.horizontal_edges(line(image(), contrast=contrast), (100, 200, 580, 265))
    assert any(left == 100 and right == 580 and top == 232 for left, top, right, _ in edges)


def test_panel_color_split_and_rounded_corner_have_a_useful_flat_span():
    source = image()
    for y in range(32, 65):
        for x in range(12 if y < 36 else 0, 480):
            source.setPixelColor(x, y, QColor(28, 28, 28))
    assert (12.0, 32.0, 480.0, 33.0) in geometry.horizontal_edges(source, (0, 0, 480, 65))


def test_text_strokes_and_vertical_edges_are_not_supports():
    source = image()
    for start in range(0, 480, 12):
        for y in range(20, 30):
            line(source, y, start, start + 7, 130)
    for y in range(65):
        line(source, y, 460, 463, 100)
    assert geometry.horizontal_edges(source, (0, 0, 480, 65)) == ()


def test_smooth_background_gradient_is_not_a_discrete_boundary():
    source = image()
    for y in range(65):
        for x in range(480):
            source.setPixelColor(x, y, QColor(24 + 2 * y, 24 + 2 * y, 24 + 2 * y))
    assert geometry.horizontal_edges(source, (0, 0, 480, 65)) == ()


def test_rgb_texture_does_not_hide_a_real_low_contrast_boundary():
    rng = random.Random(1701)
    raw = rng.randbytes(480 * 65 * 4)
    noise = QImage(raw, 480, 65, 480 * 4, QImage.Format.Format_RGBA8888).copy()
    assert geometry.horizontal_edges(noise, (0, 0, 480, 65)) == ()
    for y in range(31, 65):
        for x in range(480):
            noise.setPixelColor(x, y, QColor(24, 24, 24))
    line(noise, contrast=2)
    assert (0.0, 32.0, 480.0, 33.0) in geometry.horizontal_edges(noise, (0, 0, 480, 65))


@pytest.mark.parametrize('start', range(16))
def test_short_64_pixel_weak_line_is_detected_at_every_probe_alignment(start):
    source = line(image(), start=start, end=start + 64, contrast=2)
    assert (float(start), 32.0, float(start + 64), 33.0) in geometry.horizontal_edges(
        source, (0, 0, 480, 65))


def test_mask_bridge_keeps_the_minimum_supported_run_on_each_side():
    source = line(image(), contrast=2)
    edges = geometry.horizontal_edges(source, (0, 0, 480, 65),
                                      exclude_rects=((48, 0, 432, 65),))
    assert (0.0, 32.0, 480.0, 33.0) in edges


def test_periodic_single_pixel_color_noise_cannot_alias_the_sparse_probe_grid():
    source = line(image(), contrast=6)
    for x in range(0, 480, 32):
        source.setPixelColor(x, 32, QColor(40, 24, 24))
    assert (0.0, 32.0, 480.0, 33.0) in geometry.horizontal_edges(source, (0, 0, 480, 65))


def test_pet_mask_bridges_a_long_gap_only_with_real_support_on_both_sides():
    source = line(image())
    for y in range(65):
        line(source, y, 100, 380, 120)
    edges = geometry.horizontal_edges(source, (0, 0, 480, 65), exclude_rects=((100, 0, 380, 65),))
    assert (0.0, 32.0, 480.0, 33.0) in edges
    assert geometry.horizontal_edges(source, (0, 0, 480, 65),
                                     exclude_rects=((0, 0, 450, 65),)) == ()


def test_pet_bitmap_alone_cannot_create_a_ledge():
    source = image()
    line(source, 32, 100, 380, 130)
    assert geometry.horizontal_edges(source, (0, 0, 480, 65),
                                     exclude_rects=((100, 10, 380, 60),)) == ()


def test_no_screenshots_until_a_manual_visual_target_is_requested():
    subject, now, _backend, capture = provider()
    subject.poll([monitor()])
    now[0] = 5
    subject.poll([monitor()])
    assert capture.calls == []


def test_manual_target_is_owner_local_and_immediately_published():
    subject, _now, _backend, capture = provider()
    selected = subject.visual_target((500, 305), [monitor()])
    assert selected['kind'] == 'visual_edge'
    assert selected['owner'] == 'window:7:9'
    assert selected['monitor'] == 'one'
    assert selected['owner_rect'] == (100, 100, 900, 700)
    assert selected['rect'][1] == 300
    assert selected['support'] is True
    assert selected in subject.poll([monitor()])
    assert len(capture.calls) == 1
    assert all(right - left <= 480 and bottom - top <= 65
               for left, top, right, bottom in capture.calls)
    status = subject.tracking(selected['id'], [monitor()])
    assert not status['pending'] and not status['lost']


def test_visual_target_chooses_only_a_nearby_horizontal_line_under_the_pointer():
    subject, _now, _backend, capture = provider()
    capture.y = 270
    assert subject.visual_target((500, 305), [monitor()]) is None


def test_window_translation_keeps_identity_and_refreshes_the_translated_line():
    subject, now, backend, capture = provider()
    selected = subject.visual_target((500, 305), [monitor()])
    backend.value = (window((120, 140, 920, 740)),)
    capture.y = 340
    now[0] = 0.3
    actual = next(item for item in subject.poll([monitor()]) if item['kind'] == 'visual_edge')
    assert actual['id'] == selected['id']
    assert actual['rect'] == tuple(value + (20 if index % 2 == 0 else 40)
                                   for index, value in enumerate(selected['rect']))


@pytest.mark.parametrize('change', ['closed', 'minimized', 'hidden', 'resize', 'line_gone', 'scrolled', 'capture_failed'])
def test_visual_support_disappears_when_its_actual_owner_or_line_is_lost(change):
    subject, now, backend, capture = provider()
    selected = subject.visual_target((500, 305), [monitor()])
    if change == 'closed':
        backend.value = ()
    elif change == 'minimized':
        backend.value = (window(minimized=True),)
    elif change == 'hidden':
        backend.value = (dict(window(), visible=False),)
    elif change == 'resize':
        backend.value = (window((100, 100, 850, 700)),)
    elif change == 'line_gone':
        capture.y = -100
    elif change == 'scrolled':
        capture.y = 320
    else:
        capture.fail = True
    now[0] = 0.3
    assert not any(item['kind'] == 'visual_edge' for item in subject.poll([monitor()]))
    assert subject.tracking(selected['id'], [monitor()])['lost']


def test_selected_edges_are_bounded_to_two_and_capture_polling_is_four_hz():
    subject, now, _backend, capture = provider()
    identities = []
    for y in (200, 300, 400):
        capture.y = y
        identities.append(subject.visual_target((500, y), [monitor()])['id'])
    before = len(capture.calls)
    for _ in range(50):
        subject.poll([monitor()])
    assert len(capture.calls) == before
    assert sum(item['kind'] == 'visual_edge' for item in subject.poll([monitor()])) == 2
    subject.release_visual(identities[-1])
    assert all(item['id'] != identities[-1] for item in subject.poll([monitor()]))
    now[0] = 0.25
    subject.poll([monitor()])
    assert len(capture.calls) == before + 1


def test_frontmost_actual_window_and_mixed_dpi_mapping_are_preserved():
    subject, _now, backend, capture = provider()
    backend.value = (window((200, 200, 1800, 1400), hwnd=8, z=0),
                     window((0, 0, 2000, 1600), hwnd=7, z=1))
    selected = subject.visual_target((500, 305), [monitor(native=(0, 0, 2000, 1600))])
    assert selected['owner'] == 'window:8:9'
    assert selected['owner_rect'] == (100, 100, 900, 700)
    assert capture.calls[0] == (260, 273, 740, 338)


def test_fractional_owner_bounds_never_expand_the_capture_outside_the_owner():
    subject, _now, backend, capture = provider()
    backend.value = (window((100.25, 100.25, 900.25, 700.25)),)
    subject.visual_target((110, 305), [monitor()])
    assert capture.calls[0][0] >= 100.25


def test_capture_failures_do_not_escape_the_input_handler():
    subject, _now, _backend, _capture = provider()
    def fail(_bounds):
        raise RuntimeError('display removed')
    subject.capture = fail
    assert subject.visual_target((500, 300), [monitor()]) is None


def test_update_visual_exclusions_is_used_by_later_validation():
    subject, now, _backend, capture = provider()
    selected = subject.visual_target((500, 305), [monitor()])
    original = capture.__call__
    def with_pet(bounds):
        result = original(bounds)
        left, top, _right, bottom = map(int, bounds)
        for y in range(bottom - top):
            line(result, y, 400 - left, 600 - left, 120)
        return result
    subject.capture = with_pet
    subject.set_visual_exclusions(((400, 200, 600, 450),))
    now[0] = 0.3
    assert any(item['id'] == selected['id'] for item in subject.poll([monitor()]))
