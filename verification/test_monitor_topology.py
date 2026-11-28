"""Display seams never turn disconnected desktop holes into walkable space."""
from dataclasses import replace
import importlib.util
from pathlib import Path
import sys

import pytest


_spec = importlib.util.spec_from_file_location(
    'app.monitor_topology', Path(__file__).resolve().parents[1] / 'app/monitor_topology.py')
topology = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = topology
_spec.loader.exec_module(topology)
Rect = topology.Rect
Monitor = topology.Monitor
MonitorTopology = topology.MonitorTopology


def monitor(key, bounds, work=None, native=None, primary=False):
    return Monitor(key, key, Rect(*bounds), Rect(*(work or bounds)), primary,
                   Rect(*native) if native else None)


def test_one_monitor_and_empty_topology_are_safe():
    item = monitor('one', (0, 0, 1920, 1080))
    assert item.bounds.width == 1920 and item.bounds.height == 1080
    assert MonitorTopology([item]).resolve() == item
    assert MonitorTopology([item]).portals_from('one') == ()
    assert MonitorTopology([]).resolve() is None
    assert MonitorTopology([]).portals_from('missing') == ()


def test_resolution_retains_preference_across_disconnect_and_reconnect():
    first = monitor('first', (0, 0, 1920, 1080))
    preferred = monitor('preferred', (-1280, 0, 0, 1024), primary=True)
    assert MonitorTopology([first, preferred]).resolve('preferred', 0) == preferred
    assert MonitorTopology([first]).resolve('preferred', 8) == first
    assert MonitorTopology([first, preferred]).resolve('preferred', 0) == preferred
    assert MonitorTopology([first, preferred]).resolve('missing', -1) == preferred
    assert MonitorTopology([preferred, first]).resolve('', 1) == first


def test_horizontal_seam_clips_both_taskbar_work_areas():
    a = monitor('a', (0, 0, 1920, 1080), (0, 0, 1920, 1040))
    b = monitor('b', (1920, -100, 3200, 924), (1920, -70, 3200, 900))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert (route.side, route.source, route.target) == ('right', 'a', 'b')
    assert route.source_span == (0, 900)
    assert route.target_span == (0, 900)
    assert (route.source_edge, route.target_edge) == (1920, 1920)
    assert route.map_coordinate(450) == 450
    assert route.map_coordinate(-20) == 0
    assert route.map_coordinate(1000) == 900


def test_native_seam_connects_mixed_dpi_islands_and_maps_per_screen():
    a = monitor('a', (0, 0, 1280, 720), (0, 0, 1280, 680), (0, 0, 1920, 1080))
    b = monitor('b', (1920, 0, 4480, 1440), native=(1920, 0, 4480, 1440))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert route.source_edge == 1280 and route.target_edge == 1920
    assert route.source_span == (0, 680)
    assert route.target_span == (0, 1020)
    assert route.map_coordinate(340) == 510
    reverse, = MonitorTopology([a, b]).portals_from('b')
    assert reverse.side == 'left'
    assert reverse.map_coordinate(510) == 340


def test_vertical_mixed_dpi_negative_origin_and_offset():
    a = monitor('a', (-200, -720, 1080, 0), native=(-300, -1080, 1620, 0))
    b = monitor('b', (0, 0, 1920, 1080), native=(0, 0, 1920, 1080))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert route.side == 'bottom'
    assert route.source_span == (0, 1080)
    assert route.target_span == (0, 1620)
    assert route.map_coordinate(540) == 810
    assert (route.source_edge, route.target_edge) == (0, 0)


@pytest.mark.parametrize('bounds', [
    (1920, 1080, 3840, 2160),  # corner contact
    (1921, 0, 3841, 1080),  # real physical gap
    (4000, 0, 5920, 1080),  # distant screen
    (0, 0, 1920, 1080),  # mirrored display
    (1800, 0, 3720, 1080),  # overlapping rectangles
])
def test_holes_corners_and_mirroring_do_not_make_portals(bounds):
    a = monitor('a', (0, 0, 1920, 1080))
    b = monitor('b', bounds)
    assert MonitorTopology([a, b]).portals_from('a') == ()


@pytest.mark.parametrize('work', [(0, 0, 1880, 1080), (10, 0, 1880, 1080)])
def test_taskbar_on_shared_edge_preserves_physical_crossing(work):
    a = monitor('a', (0, 0, 1920, 1080), work)
    b = monitor('b', (1920, 0, 3840, 1080))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert (route.source_edge, route.target_edge) == (1920, 1920)
    assert route.source_span == (0, 1080)


def test_taskbar_on_target_edge_preserves_physical_crossing():
    a = monitor('a', (0, 0, 1920, 1080))
    b = monitor('b', (1920, 0, 3840, 1080), (1960, 0, 3840, 1080))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert (route.source_edge, route.target_edge) == (1920, 1920)
    assert b.work_area.left == 1960


def test_vertical_taskbar_seam_uses_screen_edge_not_work_area_floor():
    a = monitor('a', (0, 0, 1000, 640), (0, 0, 1000, 600))
    b = monitor('b', (0, 640, 1000, 1280), (20, 680, 1000, 1280))
    route, = MonitorTopology([a, b]).portals_from('a')
    assert route.side == 'bottom'
    assert (route.source_edge, route.target_edge) == (640, 640)
    assert a.work_area.bottom == 600
    assert route.source_span == route.target_span == (20, 1000)


def test_three_monitors_expose_only_real_neighbours():
    left = monitor('left', (-1920, 0, 0, 1080))
    center = monitor('center', (0, 0, 1920, 1080))
    right = monitor('right', (1920, 0, 3840, 1080))
    graph = MonitorTopology([left, center, right])
    assert {p.target for p in graph.portals_from('center')} == {'left', 'right'}
    assert {p.target for p in graph.portals_from('left')} == {'center'}


def test_invalid_geometry_and_duplicate_keys_are_rejected():
    a = monitor('a', (0, 0, 1920, 1080))
    with pytest.raises(ValueError, match='unique'):
        MonitorTopology([a, a])
    with pytest.raises(ValueError, match='positive'):
        MonitorTopology([replace(a, bounds=Rect(0, 0, 0, 100))])


class FakeRect:
    def __init__(self, x=0, y=0, width=1920, height=1080):
        self.values = x, y, width, height

    def x(self):
        return self.values[0]

    def y(self):
        return self.values[1]

    def width(self):
        return self.values[2]

    def height(self):
        return self.values[3]


class FakeScreen:
    def __init__(self, name, serial='', primary=False):
        self._name, self._serial = name, serial
        self.is_primary = primary

    def name(self):
        return self._name

    def serialNumber(self):
        return self._serial

    def manufacturer(self):
        return 'Maker' if self._serial else ''

    def model(self):
        return 'Panel' if self._serial else ''

    def geometry(self):
        return FakeRect()

    def availableGeometry(self):
        return FakeRect(height=1040)

    def devicePixelRatio(self):
        return 1.0


def test_qt_exclusive_rectangles_and_native_device_matching(monkeypatch):
    monkeypatch.setattr(topology, '_windows_native_bounds',
                        lambda: {'display1': Rect(0, 0, 3840, 2160)})
    item, = topology.read_monitors([FakeScreen('DISPLAY1', primary=True)])
    assert item.key == 'name:DISPLAY1'
    assert item.primary
    assert item.bounds == Rect(0, 0, 1920, 1080)
    assert item.work_area.bottom == 1040
    assert item.native_bounds == Rect(0, 0, 3840, 2160)


def test_hardware_keys_survive_qt_enumeration_and_name_change(monkeypatch):
    monkeypatch.setattr(topology, '_windows_native_bounds', lambda: {})
    a, b = FakeScreen('DISPLAY1', 'abc'), FakeScreen('DISPLAY2', 'def')
    before = topology.read_monitors([a, b])
    after = topology.read_monitors([b, a])
    assert [m.key for m in before] == [m.key for m in reversed(after)]
    renamed, = topology.read_monitors([FakeScreen('DISPLAY9', 'abc')])
    assert renamed.key == before[0].key


def test_duplicate_serial_keys_are_unique_and_stable_when_reordered(monkeypatch):
    monkeypatch.setattr(topology, '_windows_native_bounds', lambda: {})
    a, b = FakeScreen('DISPLAY1', 'same'), FakeScreen('DISPLAY2', 'same')
    before, after = topology.read_monitors([a, b]), topology.read_monitors([b, a])
    assert len({m.key for m in before}) == 2
    assert [m.key for m in before] == [m.key for m in reversed(after)]


def test_friendly_primary_name_maps_unique_native_geometry_across_mixed_dpi_gap(monkeypatch):
    native = {'display1': Rect(-1920, 0, 0, 1080), 'display2': Rect(0, 0, 1920, 1080)}
    monkeypatch.setattr(topology, '_windows_native_bounds', lambda: native)
    primary = FakeScreen('P24H2G', primary=True)
    secondary = FakeScreen('DISPLAY1')
    secondary.geometry = lambda: FakeRect(-1920, 0, 1536, 864)
    secondary.availableGeometry = lambda: FakeRect(-1920, 0, 1536, 864)
    secondary.devicePixelRatio = lambda: 1.25
    for screens in ([primary, secondary], [secondary, primary]):
        result = topology.read_monitors(screens)
        mapped = {screen.name(): item for screen, item in zip(screens, result)}
        assert mapped['P24H2G'].native_bounds == native['display2']
        assert mapped['DISPLAY1'].native_bounds == native['display1']
        route, = MonitorTopology(result).portals_from(mapped['DISPLAY1'].key)
        assert route.side == 'right'
        assert route.source_edge == -384 and route.target_edge == 0
        assert route.map_coordinate(432) == 540


def test_native_friendly_match_requires_matching_dpr_size_not_origin_alone(monkeypatch):
    monkeypatch.setattr(topology, '_windows_native_bounds',
                        lambda: {'display1': Rect(0, 0, 3840, 2160)})
    screen = FakeScreen('Friendly')
    unmatched, = topology.read_monitors([screen])
    assert unmatched.native_bounds is None
    screen.devicePixelRatio = lambda: 2.0
    matched, = topology.read_monitors([screen])
    assert matched.native_bounds == Rect(0, 0, 3840, 2160)


def test_native_geometry_matching_rejects_ambiguous_mirrors(monkeypatch):
    rect = Rect(0, 0, 1920, 1080)
    monkeypatch.setattr(topology, '_windows_native_bounds',
                        lambda: {'display1': rect, 'display2': rect})
    assert topology.read_monitors([FakeScreen('Friendly')])[0].native_bounds is None
    monkeypatch.setattr(topology, '_windows_native_bounds', lambda: {'display1': rect})
    result = topology.read_monitors([FakeScreen('Friendly1'), FakeScreen('Friendly2')])
    assert all(item.native_bounds is None for item in result)
