"""Monitor identities and real display seams, independent of character models.

All public positions are Qt logical coordinates, with exclusive right/bottom
edges. Windows native rectangles are only used to find physical neighbours:
Qt scales screen sizes but not positions, which can leave logical desktop gaps.
See https://doc.qt.io/qt-6/highdpi.html (Device Independent Screen Geometry).
"""
from dataclasses import dataclass
import hashlib
import sys


@dataclass(frozen=True)
class Rect:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top


@dataclass(frozen=True)
class Monitor:
    key: str
    label: str
    bounds: Rect
    work_area: Rect
    primary: bool = False
    native_bounds: Rect | None = None


@dataclass(frozen=True)
class Portal:
    source: str
    target: str
    side: str
    source_span: tuple[float, float]
    target_span: tuple[float, float]
    source_edge: float
    target_edge: float

    def map_coordinate(self, value):
        """Map a position along the seam, clamped to its usable segment."""
        low, high = self.source_span
        fraction = max(0.0, min(1.0, (value - low) / (high - low)))
        start, end = self.target_span
        return start + fraction * (end - start)


class MonitorTopology:
    def __init__(self, monitors):
        self.monitors = tuple(monitors)
        self._by_key = {monitor.key: monitor for monitor in self.monitors}
        if len(self._by_key) != len(self.monitors):
            raise ValueError('Monitor keys must be unique')
        for monitor in self.monitors:
            rects = (monitor.bounds, monitor.work_area)
            if monitor.native_bounds is not None:
                rects += (monitor.native_bounds,)
            if any(rect.width <= 0 or rect.height <= 0 for rect in rects):
                raise ValueError('Monitor rectangles must have positive dimensions')

    def resolve(self, key='', legacy_index=0):
        """Resolve without changing a saved preference when a display is absent."""
        if key in self._by_key:
            return self._by_key[key]
        if isinstance(legacy_index, int) and 0 <= legacy_index < len(self.monitors):
            return self.monitors[legacy_index]
        return next((item for item in self.monitors if item.primary),
                    self.monitors[0] if self.monitors else None)

    def portals_from(self, key):
        source = self._by_key.get(key)
        if source is None:
            return ()
        return tuple(portal for target in self.monitors if target.key != key
                     for portal in self._portals(source, target))

    @staticmethod
    def _portals(source, target):
        # Never compare a native rectangle with a Qt logical rectangle.
        native = source.native_bounds is not None and target.native_bounds is not None
        a = source.native_bounds if native else source.bounds
        b = target.native_bounds if native else target.bounds
        candidates = (
            ('right', a.right, b.left, 'left', True),
            ('left', a.left, b.right, 'right', True),
            ('bottom', a.bottom, b.top, 'top', False),
            ('top', a.top, b.bottom, 'bottom', False),
        )
        for side, edge_a, edge_b, target_side, vertical in candidates:
            if abs(edge_a - edge_b) > 0.01:
                continue
            # Reserved strips on the seam do not disconnect physical displays.
            # Runtime traverses the strip without resting there. Work areas
            # only trim the OTHER axis; edge coordinates remain physical seams.
            start, end = ('top', 'bottom') if vertical else ('left', 'right')
            a0, a1 = getattr(a, start), getattr(a, end)
            b0, b1 = getattr(b, start), getattr(b, end)

            def native_work_span(monitor, low, high):
                logical = monitor.bounds
                work = monitor.work_area
                origin = getattr(logical, start)
                length = getattr(logical, end) - origin
                return (low + (getattr(work, start) - origin) / length * (high - low),
                        low + (getattr(work, end) - origin) / length * (high - low))

            aw0, aw1 = native_work_span(source, a0, a1)
            bw0, bw1 = native_work_span(target, b0, b1)
            low, high = max(a0, b0, aw0, bw0), min(a1, b1, aw1, bw1)
            if high <= low:
                continue

            def logical_span(monitor, origin, limit):
                rect = monitor.bounds
                base = getattr(rect, start)
                scale = (getattr(rect, end) - base) / (limit - origin)
                return (base + (low - origin) * scale,
                        base + (high - origin) * scale)

            yield Portal(source.key, target.key, side,
                         logical_span(source, a0, a1), logical_span(target, b0, b1),
                         getattr(source.bounds, side), getattr(target.bounds, target_side))


def _windows_native_bounds():
    """Read physical display geometry by device name; do not change process DPI."""
    if sys.platform != 'win32':
        return {}
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                    ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD),
                    ('szDevice', wintypes.WCHAR * 32)]

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                         callback_type, wintypes.LPARAM)
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    result = {}

    @callback_type
    def collect(handle, _dc, _rect, _data):
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            rect = info.rcMonitor
            result[info.szDevice.casefold()] = Rect(rect.left, rect.top, rect.right, rect.bottom)
        return True

    set_context = getattr(user32, 'SetThreadDpiAwarenessContext', None)
    previous = None
    if set_context is not None:
        set_context.argtypes = (wintypes.HANDLE,)
        set_context.restype = wintypes.HANDLE
        previous = set_context(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    try:
        if not user32.EnumDisplayMonitors(None, None, collect, 0):
            return {}
    finally:
        if previous:
            set_context(previous)
    return result


def _qt_rect(rect):
    return Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())


def _associate_native_bounds(screens, records, native):
    """Match friendly QScreen names without guessing between mirrored displays.

    On Windows, Qt preserves native screen origins and scales their sizes.
    Exact device names win; an unmatched name needs a unique origin AND native
    size match. Both sides of the association must be unambiguous.
    """
    matches, claimed = {}, set()
    names = [screen.name().casefold() for screen in screens]
    for index, name in enumerate(names):
        if name in native and names.count(name) == 1:
            matches[index] = native[name]
            claimed.add(name)
    candidates = {}
    for index, (screen, monitor) in enumerate(zip(screens, records)):
        if index in matches:
            continue
        ratio = float(screen.devicePixelRatio())
        if not 0 < ratio < 16:
            continue
        bounds = monitor.bounds
        tolerance = max(1.0, ratio)  # QRect integer rounding at noninteger DPR.
        candidates[index] = tuple(name for name, rect in native.items()
                                  if name not in claimed
                                  and abs(rect.left - bounds.left) <= 0.01
                                  and abs(rect.top - bounds.top) <= 0.01
                                  and abs(rect.width - bounds.width * ratio) <= tolerance
                                  and abs(rect.height - bounds.height * ratio) <= tolerance)
    for index, options in candidates.items():
        if len(options) == 1 and sum(options[0] in choices
                                     for choices in candidates.values()) == 1:
            matches[index] = native[options[0]]
    return matches


def read_monitors(screens=None):
    """Snapshot connected Qt screens; hardware IDs survive enumeration changes."""
    if screens is None:
        from PySide6.QtGui import QGuiApplication
        instance = QGuiApplication.instance()
        screens = tuple(instance.screens()) if instance is not None else ()
        primary = instance.primaryScreen() if instance is not None else None
    else:
        screens = tuple(screens)
        primary = next((screen for screen in screens
                        if getattr(screen, 'is_primary', False)), None)
    native = _windows_native_bounds()
    records = []
    for index, screen in enumerate(screens):
        name = screen.name()
        manufacturer = screen.manufacturer() or ''
        model = screen.model() or ''
        serial = screen.serialNumber() or ''
        if manufacturer or model or serial:
            identity = (manufacturer, model, serial, '' if serial else name)
            digest = hashlib.sha256('\0'.join(identity).encode('utf-8')).hexdigest()[:20]
            key = f'display:{digest}'
        else:
            key = f'name:{name}'
        bounds = _qt_rect(screen.geometry())
        label = f'{index + 1}: {name} ({int(bounds.width)} × {int(bounds.height)})'
        records.append(Monitor(key, label, bounds, _qt_rect(screen.availableGeometry()),
                               screen is primary))
    native_matches = _associate_native_bounds(screens, records, native)
    for index, native_bounds in native_matches.items():
        item = records[index]
        records[index] = Monitor(item.key, item.label, item.bounds, item.work_area,
                                 item.primary, native_bounds)
    # Duplicate serials do occur. Device names distinguish connected copies and
    # sorting avoids keys changing merely because Qt reordered its screen list.
    groups = {}
    for index, monitor in enumerate(records):
        groups.setdefault(monitor.key, []).append(index)
    for indices in groups.values():
        if len(indices) < 2:
            continue
        ordered = sorted(indices, key=lambda i: (screens[i].name(), records[i].bounds.left,
                                                records[i].bounds.top))
        for ordinal, index in enumerate(ordered):
            item = records[index]
            name = screens[index].name()
            suffix = hashlib.sha256(name.encode('utf-8')).hexdigest()[:8]
            if sum(screens[i].name() == name for i in ordered) > 1:
                suffix += f':{ordinal}'
            records[index] = Monitor(f'{item.key}:{suffix}', item.label, item.bounds,
                                     item.work_area, item.primary, item.native_bounds)
    return tuple(records)
