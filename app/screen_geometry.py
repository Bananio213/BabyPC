"""Read-only desktop geometry and explicitly selected local visual boundaries.

Window polling uses only USER32/DWM. UI Automation runs in a disposable helper
process: an unresponsive third-party provider cannot block the animation thread.
UIA requests no names, text, values, control patterns or input. Visual seating
examines a bounded in-memory image near a manual drop, never OCR or stored images.
"""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def _rect(value):
    if hasattr(value, 'left'):
        return tuple(float(getattr(value, name)) for name in ('left', 'top', 'right', 'bottom'))
    return tuple(map(float, value))


def _intersection(a, b):
    result = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return result if result[2] > result[0] and result[3] > result[1] else None


def _map_rect(rect, monitor):
    native = _rect(monitor.native_bounds or monitor.bounds)
    logical = _rect(monitor.bounds)
    sx = (logical[2] - logical[0]) / (native[2] - native[0])
    sy = (logical[3] - logical[1]) / (native[3] - native[1])
    return (logical[0] + (rect[0] - native[0]) * sx,
            logical[1] + (rect[1] - native[1]) * sy,
            logical[0] + (rect[2] - native[0]) * sx,
            logical[1] + (rect[3] - native[1]) * sy)


def horizontal_edges(image, region, *, exclude_rects=()):
    """Find long horizontal color steps, returning logical one-pixel ledges.

    Long, coherent runs reject character strokes and image noise. A self-window
    mask may bridge a gap only when actual line pixels survive on both sides.
    Qt is imported only when a real image is supplied, including in UIA helpers.
    """
    if image is None or image.isNull():
        return ()
    from PySide6.QtGui import QImage
    left, top, right, bottom = _rect(region)
    width, height = round(right - left), round(bottom - top)
    if width < 64 or height < 3 or width > 480 or height > 145:
        return ()
    if image.width() != width or image.height() != height:
        image = image.scaled(width, height)
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data, stride = image.constBits().cast('B'), image.bytesPerLine()
    masks = []
    for bounds in exclude_rects:
        clip = _intersection(_rect(bounds), (left, top, right, bottom))
        if clip is not None:
            masks.append((max(0, math.floor(clip[0] - left)), math.floor(clip[1] - top),
                          min(width, math.ceil(clip[2] - left)), math.ceil(clip[3] - top)))
    candidates = []
    for y in range(1, height - 1):
        current, previous = y * stride, (y - 1) * stride
        if data[current:current + width * 4] == data[previous:previous + width * 4]:
            continue
        masked = [False] * width
        for x1, y1, x2, y2 in masks:
            if y1 <= y < y2 + 1:
                masked[x1:x2] = [True] * (x2 - x1)
        deltas, hits = [None] * width, []
        before, after = max(0, y - 2) * stride, (y + 1) * stride

        def edge_delta(x):
            position = x * 4
            delta = tuple(data[current + position + c] - data[previous + position + c]
                          for c in range(3))
            if max(map(abs, delta)) < 2:
                return None
            # A smooth photo/gradient is not a discrete panel boundary.
            abrupt = any((y > 1 and abs(delta[c] - (data[previous + position + c]
                          - data[before + position + c])) >= 2)
                         or abs(delta[c] - (data[after + position + c]
                                - data[current + position + c])) >= 2 for c in range(3))
            return delta if abrupt else None

        # Require coherent signed RGB steps before inspecting every pixel.
        # Mere contrast is insufficient: a photo/noise image has contrast at
        # almost every probe and would otherwise force a full Python scan.
        # Four 8-pixel probes fit inside the minimum 48-pixel visible run.
        coherent_run = False
        # A second phase avoids aliasing sparse one-pixel decorations with
        # the first probe grid. Full noisy rows still receive at most 120 probes.
        for phase in (0, 4):
            consecutive = 0
            base_red = base_green = base_blue = 0
            tolerance_red = tolerance_green = tolerance_blue = 0
            for x in range(phase, width, 8):
                if masked[x]:
                    consecutive = 0
                    continue
                position = x * 4
                red = data[current + position] - data[previous + position]
                green = data[current + position + 1] - data[previous + position + 1]
                blue = data[current + position + 2] - data[previous + position + 2]
                if max(abs(red), abs(green), abs(blue)) < 2:
                    consecutive = 0
                    continue
                if (consecutive and abs(red - base_red) <= tolerance_red
                        and abs(green - base_green) <= tolerance_green
                        and abs(blue - base_blue) <= tolerance_blue):
                    consecutive += 1
                else:
                    base_red, base_green, base_blue = red, green, blue
                    tolerance_red = max(4, abs(red) * 0.5)
                    tolerance_green = max(4, abs(green) * 0.5)
                    tolerance_blue = max(4, abs(blue) * 0.5)
                    consecutive = 1
                if consecutive >= 4:
                    if edge_delta(x) is not None:
                        coherent_run = True
                        break
                    # Repeated equal steps form a gradient, not a panel edge.
                    consecutive = 0
            if coherent_run:
                break
        if not coherent_run:
            continue
        for x in range(width):
            delta = None if masked[x] else edge_delta(x)
            if delta is not None:
                deltas[x] = delta
                hits.append(x)
        if not hits:
            continue
        runs, start, last = [], hits[0], hits[0]
        for x in hits[1:]:
            if x != last + 1:
                runs.append((start, last + 1))
                start = x
            last = x
        runs.append((start, last + 1))
        groups = [[runs[0]]]
        for run in runs[1:]:
            previous_run = groups[-1][-1]
            gap = run[0] - previous_run[1]
            bridge = (all(masked[previous_run[1]:run[0]])
                      and previous_run[1] - previous_run[0] >= 24 and run[1] - run[0] >= 24)
            if gap <= 2 or bridge:
                groups[-1].append(run)
            else:
                groups.append([run])
        for group in groups:
            x1, x2 = group[0][0], group[-1][1]
            values = [deltas[x] for x in range(x1, x2) if deltas[x] is not None]
            unmasked = sum(not masked[x] for x in range(x1, x2))
            if (x2 - x1 < 64 or max(b - a for a, b in group) < 48
                    or len(values) < unmasked * 0.92):
                continue
            median = tuple(sorted(value[c] for value in values)[len(values) // 2] for c in range(3))
            if max(map(abs, median)) < 2:
                continue
            coherent = sum(all(abs(value[c] - median[c]) <= max(2, abs(median[c]) * 0.25)
                               for c in range(3)) for value in values)
            if coherent >= len(values) * 0.9:
                candidates.append((float(left + x1), float(top + y),
                                   float(left + x2), float(top + y + 1)))
    result = []
    for edge in sorted(candidates, key=lambda item: (-(item[2] - item[0]), item[1])):
        if not any(abs(edge[1] - old[1]) <= 3
                   and min(edge[2], old[2]) - max(edge[0], old[0])
                   >= min(edge[2] - edge[0], old[2] - old[0]) * 0.6 for old in result):
            result.append(edge)
    return tuple(result)


def _capture_region(bounds):
    """Grab only the chosen screen-local logical patch, normalizing its DPR."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return None
    left, top, right, bottom = map(round, bounds)
    screen = QGuiApplication.screenAt(QPoint((left + right) // 2, (top + bottom) // 2))
    if screen is None:
        return None
    origin = screen.geometry().topLeft()
    pixmap = screen.grabWindow(0, left - origin.x(), top - origin.y(), right - left, bottom - top)
    if pixmap.isNull():
        return None
    return pixmap.toImage().scaled(right - left, bottom - top)


class WindowsBackend:
    """Enumerate physical visible bounds in front-to-back stacking order."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wintypes = ctypes, wintypes
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.dwm = ctypes.WinDLL('dwmapi', use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        specifications = {
            'EnumWindows': ((self.callback, wintypes.LPARAM), wintypes.BOOL),
            'IsWindowVisible': ((wintypes.HWND,), wintypes.BOOL),
            'IsIconic': ((wintypes.HWND,), wintypes.BOOL),
            'GetWindowThreadProcessId': ((wintypes.HWND, ctypes.POINTER(wintypes.DWORD)), wintypes.DWORD),
            'GetWindowRect': ((wintypes.HWND, ctypes.POINTER(wintypes.RECT)), wintypes.BOOL),
            'GetClassNameW': ((wintypes.HWND, wintypes.LPWSTR, ctypes.c_int), ctypes.c_int),
            'GetForegroundWindow': ((), wintypes.HWND),
            'SetThreadDpiAwarenessContext': ((wintypes.HANDLE,), wintypes.HANDLE),
        }
        for name, (args, result) in specifications.items():
            if hasattr(self.user, name):
                method = getattr(self.user, name)
                method.argtypes, method.restype = args, result
        self.dwm.DwmGetWindowAttribute.argtypes = (
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        self.dwm.DwmGetWindowAttribute.restype = ctypes.c_long

    def windows(self):
        c, w, user, result = self.ctypes, self.wintypes, self.user, []
        foreground = int(user.GetForegroundWindow() or 0)

        @self.callback
        def collect(hwnd, _data):
            if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
                return True
            cloaked = w.DWORD()
            if (self.dwm.DwmGetWindowAttribute(hwnd, 14, c.byref(cloaked), c.sizeof(cloaked)) == 0
                    and cloaked.value):
                return True
            bounds = w.RECT()
            if self.dwm.DwmGetWindowAttribute(hwnd, 9, c.byref(bounds), c.sizeof(bounds)) != 0:
                if not user.GetWindowRect(hwnd, c.byref(bounds)):
                    return True
            rect = (bounds.left, bounds.top, bounds.right, bounds.bottom)
            if rect[2] <= rect[0] or rect[3] <= rect[1]:
                return True
            pid, class_name = w.DWORD(), c.create_unicode_buffer(256)
            user.GetWindowThreadProcessId(hwnd, c.byref(pid))
            user.GetClassNameW(hwnd, class_name, len(class_name))
            result.append({'hwnd': int(hwnd), 'pid': pid.value, 'rect': rect,
                           'class': class_name.value, 'foreground': int(hwnd) == foreground,
                           'kind': 'dialog' if class_name.value == '#32770' else 'window',
                           'visible': True, 'z': len(result)})
            return True

        context = getattr(user, 'SetThreadDpiAwarenessContext', None)
        previous = context(c.c_void_p(-4)) if context else None
        try:
            user.EnumWindows(collect, 0)
        finally:
            if previous:
                context(previous)
        return tuple(result)


class UiaWorker:
    """One request in flight; terminate a hung COM host after a hard deadline."""
    def __init__(self, clock=time.monotonic, timeout=2.0):
        self.clock, self.timeout = clock, timeout
        self.process = None
        self.started = 0.0
        self.retry_after = 0.0
        self.pending = False
        self._generation = 0
        self._result = None
        self._lock = threading.Lock()
        self.closed = False

    def _start(self):
        if getattr(sys, 'frozen', False):
            command = [sys.executable, '--screen-uia-helper']
        else:
            command = [sys.executable, '-B', str(Path(__file__).resolve()), '--screen-uia-helper']
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._generation += 1
        generation, process = self._generation, self.process
        stream = process.stdout

        def read():
            try:
                for line in stream:
                    value = json.loads(line)
                    with self._lock:
                        if generation == self._generation:
                            self._result = value
            except (ValueError, OSError):
                pass
            finally:
                stream.close()
                # Reap outside the GUI thread; even closing a pipe while its
                # reader owns the IO lock must never stall an animation tick.
                process.wait()

        threading.Thread(target=read, name='screen-uia-output', daemon=True).start()

    def request(self, windows):
        if self.closed or self.pending or self.clock() < self.retry_after:
            return
        try:
            if self.process is None or self.process.poll() is not None:
                self._stop()
                self._start()
            self.process.stdin.write(json.dumps({'windows': windows}) + '\n')
            self.process.stdin.flush()
            self.pending, self.started = True, self.clock()
        except (OSError, ValueError):
            self._stop()
            self.retry_after = self.clock() + 5.0

    def result(self):
        with self._lock:
            value, self._result = self._result, None
        if value is not None:
            self.pending = False
            return value
        if self.pending and (self.clock() - self.started > self.timeout
                             or self.process.poll() is not None):
            self._stop()
            self.retry_after = self.clock() + 5.0
        return None

    def _stop(self):
        self._generation += 1
        self.pending = False
        process, self.process = self.process, None
        if process is not None:
            if process.poll() is None:
                process.kill()
            if process.stdin:
                process.stdin.close()

    def close(self):
        self.closed = True
        self._stop()


class GeometryProvider:
    """One cheap window snapshot plus fresh, owner-validated cached UIA controls.

    Backend and worker injection keep geometry, lifecycle and DPI tests detached
    from the live desktop. ``support=False`` windows are desktop owners, not ledges.
    ``owner`` remains the unsuffixed HWND/PID identity across monitor splits.
    """
    def __init__(self, backend=None, worker=None, clock=time.monotonic, own_pid=None,
                 interval=0.2, controls_interval=0.5, controls_ttl=0.8,
                 pinned_interval=0.25, tracking_timeout=0.5, capture=None):
        self.clock, self.interval = clock, interval
        self.controls_interval, self.controls_ttl = controls_interval, controls_ttl
        self.pinned_interval, self.tracking_timeout = pinned_interval, tracking_timeout
        self.own_pid = os.getpid() if own_pid is None else own_pid
        self.backend = backend if backend is not None else (WindowsBackend() if sys.platform == 'win32' else None)
        self.worker = worker if worker is not None else (UiaWorker(clock) if sys.platform == 'win32' else None)
        self._windows, self._control_groups = (), {}
        self._pinned_owners = ()
        self._shell_rotation = 0
        self._next_windows = self._next_controls = 0.0
        self._control_times, self._complete_scans, self._layout_changes = {}, {}, {}
        self._known_controls, self._tracking, self._pending_since = {}, {}, {}
        self._identity_signatures, self._retired_controls = {}, set()
        self.capture = _capture_region if capture is None else capture
        self._visual_edges, self._visual_tracking, self._visual_exclusions = {}, {}, ()
        self.closed = False

    @staticmethod
    def owner_id(window):
        return f"window:{window['hwnd']}:{window['pid']}"

    def set_visual_exclusions(self, rects):
        """Update live pet-window masks without taking a screenshot."""
        self._visual_exclusions = tuple(_rect(bounds) for bounds in rects)

    def release_visual(self, surface_id):
        """Stop capturing an explicitly selected visual support when vacated."""
        self._visual_edges.pop(surface_id, None)
        self._visual_tracking.pop(surface_id, None)

    def _visual_image(self, region):
        try:
            return horizontal_edges(self.capture(region), region,
                                    exclude_rects=self._visual_exclusions)
        except Exception:
            # Display removal and inaccessible compositors are ordinary misses.
            return ()

    @staticmethod
    def _visual_region(point, viewport, *, radius=32):
        x, y = point
        region = (math.ceil(max(viewport[0], x - 240)),
                  math.ceil(max(viewport[1], y - radius)),
                  math.floor(min(viewport[2], x + 240)),
                  math.floor(min(viewport[3], y + radius + 1)))
        return region if region[2] - region[0] >= 64 and region[3] - region[1] >= 3 else None

    def visual_target(self, point, monitors, *, exclude_rects=(), snap=24):
        """Select a visible ledge for an explicit drag preview or manual release.

        The image is discarded immediately. Identity belongs to the live native
        owner and its local line, while normal polling retains at most two edges.
        A wider snap expands only this search; attached-line validation stays
        within its original 65-pixel patch and two-pixel contact tolerance.
        """
        if self.closed or self.backend is None:
            return None
        try:
            snap = float(snap)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(snap) or not 0 <= snap <= 64:
            return None
        point = tuple(map(float, point))
        if len(point) != 2 or not all(map(math.isfinite, point)):
            return None
        if not self._windows:
            self.poll(monitors)
        self.set_visual_exclusions(exclude_rects)
        for monitor in monitors:
            bounds = _rect(monitor.bounds)
            if not (bounds[0] <= point[0] < bounds[2] and bounds[1] <= point[1] < bounds[3]):
                continue
            for owner in sorted(self._windows, key=lambda item: item['z']):
                owner_rect = _map_rect(_rect(owner['rect']), monitor)
                if not (owner_rect[0] <= point[0] < owner_rect[2]
                        and owner_rect[1] <= point[1] < owner_rect[3]):
                    continue
                viewport = _intersection(bounds, owner_rect)
                region = self._visual_region(point, viewport, radius=math.ceil(snap) + 8)
                if region is None:
                    return None
                candidates = [edge for edge in self._visual_image(region)
                              if abs(edge[1] - point[1]) <= snap
                              and edge[0] <= point[0] <= edge[2]]
                if not candidates:
                    return None
                edge = min(candidates, key=lambda item: (abs(item[1] - point[1]),
                                                         -(item[2] - item[0])))
                owner_id = self.owner_id(owner)
                local = tuple(value - owner_rect[index % 2] for index, value in enumerate(edge))
                identity = (f'visual:{owner_id}:{round(local[1])}:{round(local[0] / 32)}'
                            f'@{monitor.key}')
                for existing_id, entry in self._visual_edges.items():
                    old = entry['record']
                    if (old['owner'] == owner_id and old['monitor'] == monitor.key
                            and abs(entry['local'][1] - local[1]) <= 2
                            and min(entry['local'][2], local[2]) > max(entry['local'][0], local[0])):
                        identity = existing_id
                        break
                record = dict(id=identity, owner=owner_id, monitor=monitor.key,
                              kind='visual_edge', rect=edge, owner_rect=owner_rect,
                              z=owner['z'], support=True, top_visible=True)
                self._visual_edges.pop(identity, None)
                self._visual_edges[identity] = dict(record=record, local=local,
                                                    next_check=self.clock() + 0.25)
                self._visual_tracking[identity] = dict(record, pending=False, lost=False,
                                                       deadline=self.clock() + 0.25)
                while len(self._visual_edges) > 2:
                    self.release_visual(next(iter(self._visual_edges)))
                return dict(record)
        return None

    def _visual_observations(self, monitors, owners, now):
        result, monitor_map = [], {monitor.key: monitor for monitor in monitors}
        for identity, entry in tuple(self._visual_edges.items()):
            known = entry['record']
            owner, monitor = owners.get(known['owner']), monitor_map.get(known['monitor'])
            valid = owner is not None and monitor is not None
            if valid:
                owner_rect = _map_rect(_rect(owner['rect']), monitor)
                valid = self._same_size(owner_rect, known['owner_rect'])
                edge = tuple(value + owner_rect[index % 2] for index, value in enumerate(entry['local']))
                viewport = _intersection(_rect(monitor.bounds), owner_rect)
                valid = (valid and viewport is not None and edge[1] >= viewport[1]
                         and edge[3] <= viewport[3])
            if valid and now >= entry['next_check']:
                region = self._visual_region(((edge[0] + edge[2]) / 2, edge[1]), viewport)
                matches = (() if region is None else tuple(candidate for candidate in self._visual_image(region)
                           if abs(candidate[1] - edge[1]) <= 2
                           and min(candidate[2], edge[2]) - max(candidate[0], edge[0])
                           >= min(64, (edge[2] - edge[0]) * 0.5)))
                valid = bool(matches)
                entry['next_check'] = now + 0.25
                if valid:
                    # Never retarget another nearby line or grow the original
                    # support into an area whose ownership was not selected.
                    match = min(matches, key=lambda candidate: abs(candidate[1] - edge[1]))
                    edge = (max(edge[0], match[0]), match[1], min(edge[2], match[2]), match[3])
                    entry['local'] = tuple(value - owner_rect[index % 2]
                                           for index, value in enumerate(edge))
            if valid:
                clipped = _intersection(edge, viewport)
                valid = clipped is not None and clipped[2] - clipped[0] >= 64
            if valid:
                record = dict(known, rect=clipped, owner_rect=owner_rect, z=owner['z'])
                entry['record'] = record
                self._visual_tracking[identity] = dict(record, pending=False, lost=False,
                                                       deadline=entry['next_check'])
                result.append(record)
            else:
                self._visual_edges.pop(identity, None)
                self._visual_tracking[identity] = dict(known, pending=False, lost=True, deadline=now)
        # Keep a small lost-identity tombstone for an attached actor's next tick.
        while len(self._visual_tracking) > 4:
            stale = next(key for key in self._visual_tracking if key not in self._visual_edges)
            self._visual_tracking.pop(stale)
        return result

    def request_controls(self, owner_ids=()):
        """Refresh attached owners even behind another foreground application.

        Calling on every world tick is cheap: unchanged reservations preserve
        the polling interval. At most four owners can be pinned at once.
        """
        owners = tuple(dict.fromkeys(owner_ids))[:4]
        if owners != self._pinned_owners:
            self._pinned_owners = owners
            self._next_controls = 0.0

    def tracking(self, surface_id, monitors):
        """Exact control freshness for a bounded contact hold, never a new ledge.

        Call after ``poll``. A missing owner/monitor returns None; ``lost`` means
        a completed scan removed this exact identity or its refresh timed out.
        Pending geometry is available only to an already attached character.
        """
        if self.closed:
            return None
        status = (self._visual_tracking.get(surface_id) if surface_id.startswith('visual:')
                  else self._tracking.get(surface_id))
        if status is None or status['monitor'] not in {monitor.key for monitor in monitors}:
            return None
        result = dict(status)
        if result['pending'] and self.clock() >= result['deadline']:
            result.update(pending=False, lost=True)
        return result

    @staticmethod
    def _same_size(first, second):
        return (abs((first[2] - first[0]) - (second[2] - second[0])) < 0.01
                and abs((first[3] - first[1]) - (second[3] - second[1])) < 0.01)

    def _update_tracking(self, observations, monitors, owners, now):
        controls = {item['id']: item for item in observations if item['id'].startswith('control:')}
        monitor_map = {monitor.key: monitor for monitor in monitors}
        for identity, item in controls.items():
            raw_id = identity.rsplit('@', 1)[0]
            observed = self._control_times.get((item['owner'], raw_id), now)
            self._known_controls[identity] = dict(item, observed_at=observed)
        statuses = {}
        for identity, known in tuple(self._known_controls.items()):
            owner, monitor = owners.get(known['owner']), monitor_map.get(known['monitor'])
            if owner is None or monitor is None:
                self._known_controls.pop(identity, None)
                self._pending_since.pop(identity, None)
                continue
            owner_rect = _map_rect(_rect(owner['rect']), monitor)
            if _intersection(_rect(owner['rect']), _rect(monitor.native_bounds or monitor.bounds)) is None:
                self._known_controls.pop(identity, None)
                self._pending_since.pop(identity, None)
                continue
            dx, dy = owner_rect[0] - known['owner_rect'][0], owner_rect[1] - known['owner_rect'][1]
            old = known['rect']
            target = old[0] + dx, old[1] + dy, old[2] + dx, old[3] + dy
            # Partial occlusion is actor-specific: a clear contact on the
            # remaining edge survives. Only a completely covered pending edge
            # is conclusively lost here; runtime checks the whole actor body.
            covered = False
            if identity not in controls:
                for window in self._windows:
                    front = _map_rect(_rect(window['rect']), monitor)
                    if (self.owner_id(window) != known['owner'] and window['z'] < owner['z']
                            and front[0] <= target[0] and front[2] >= target[2]
                            and front[1] <= target[1] < front[3]):
                        covered = True
                        break
            visible_top = _intersection(target, _rect(monitor.bounds))
            owner_clip = _intersection(target, owner_rect)
            valid = (visible_top is not None and owner_clip is not None
                     and abs(visible_top[1] - target[1]) < 0.01
                     and abs(owner_clip[1] - target[1]) < 0.01 and not covered)
            if not valid:
                statuses[identity] = dict(known, owner_rect=owner_rect, pending=False, lost=True,
                                          deadline=now)
                self._pending_since.pop(identity, None)
                continue
            if identity in controls:
                self._pending_since.pop(identity, None)
                statuses[identity] = dict(known, owner_rect=owner_rect, pending=False, lost=False,
                                          deadline=known['observed_at'] + self.controls_ttl)
                continue
            complete = self._complete_scans.get(known['owner'])
            raw_id = identity.rsplit('@', 1)[0]
            confirmed = (complete is not None and complete[0] >= known['observed_at']
                         and raw_id not in complete[1])
            started = self._pending_since.setdefault(identity, now)
            deadline = started + self.tracking_timeout
            lost = confirmed or now >= deadline
            statuses[identity] = dict(known, owner_rect=owner_rect, rect=target,
                                      pending=not lost, lost=lost, deadline=deadline)
            if now - known['observed_at'] > self.controls_ttl + self.tracking_timeout + 1:
                self._known_controls.pop(identity, None)
                self._pending_since.pop(identity, None)
        self._tracking = statuses

    def poll(self, monitors):
        if self.closed or self.backend is None:
            return ()
        now = self.clock()
        if now >= self._next_windows:
            previous_windows = {self.owner_id(window): _rect(window['rect']) for window in self._windows}
            try:
                windows = self.backend.windows()
            except (OSError, RuntimeError):
                windows = ()
            self._windows = tuple(window for window in windows
                                  if window['pid'] != self.own_pid and window.get('visible', True)
                                  and not window.get('minimized') and not window.get('cloaked'))
            for window in self._windows:
                owner = self.owner_id(window)
                previous = previous_windows.get(owner)
                if previous is not None and not self._same_size(previous, _rect(window['rect'])):
                    self._layout_changes[owner] = now
                    if owner in self._pinned_owners:
                        self._next_controls = 0.0
            self._next_windows = now + min(self.interval, 0.1) if self._pinned_owners else now + self.interval
        owners = {self.owner_id(window): window for window in self._windows}
        self._control_groups = {owner: (group[0], tuple(control for control in group[1]
                                if now - self._control_times.get((owner, control['id']), group[0])
                                <= self.controls_ttl)) for owner, group in self._control_groups.items()
                                if owner in owners and now - group[0] <= self.controls_ttl}
        self._control_times = {key: value for key, value in self._control_times.items()
                               if key[0] in owners and now - value <= self.controls_ttl}
        self._complete_scans = {owner: value for owner, value in self._complete_scans.items()
                                if owner in owners}
        self._layout_changes = {owner: value for owner, value in self._layout_changes.items()
                                if owner in owners}
        self._identity_signatures = {key: value for key, value in self._identity_signatures.items()
                                     if key[0] in owners and now - value[1]
                                     <= self.controls_ttl + self.tracking_timeout + 1}
        self._retired_controls.intersection_update(self._identity_signatures)
        if self.worker is not None:
            result = self.worker.result()
            if result is not None:
                # monotonic clocks share the same origin across processes on
                # Windows. Slow COM calls must not extend snapshot freshness.
                observed_at = min(now, float(result.get('observed_at', now)))
                controls = tuple(result.get('controls', ()))
                scanned = result.get('scanned_owners', tuple(dict.fromkeys(
                    control.get('owner') for control in controls)))
                complete = set(result.get('complete_owners', scanned))
                owner_rects = result.get('owner_rects', {})
                for owner in scanned:
                    old_group = self._control_groups.get(owner)
                    previous_time = old_group[0] if old_group else float('-inf')
                    incoming = tuple(control for control in controls if control.get('owner') == owner)
                    bounds = owner_rects.get(owner, incoming[0]['owner_rect'] if incoming else None)
                    if (owner not in owners or now - observed_at > self.controls_ttl
                            or observed_at < previous_time
                            or observed_at < self._layout_changes.get(owner, float('-inf'))
                            or (bounds is not None and not self._same_size(_rect(bounds), _rect(owners[owner]['rect'])))):
                        continue
                    accepted = []
                    for control in incoming:
                        key = owner, control['id']
                        signature = control['kind'], control.get('parent', owner)
                        previous_signature = self._identity_signatures.get(key, (signature, observed_at))[0]
                        self._identity_signatures[key] = previous_signature, observed_at
                        if previous_signature != signature:
                            # Runtime IDs are compared only within a live owner.
                            # A changed kind/parent must never move an attached
                            # character onto a different recycled control.
                            self._retired_controls.add(key)
                        if key not in self._retired_controls:
                            accepted.append(control)
                    incoming = tuple(accepted)
                    if owner in complete:
                        self._complete_scans[owner] = (observed_at, {control['id'] for control in incoming})
                    previous = {} if owner in complete or old_group is None else {
                        control['id']: control for control in old_group[1]
                        if (owner, control['id']) not in self._retired_controls}
                    for control in incoming:
                        previous[control['id']] = control
                        self._control_times[owner, control['id']] = observed_at
                    self._control_groups[owner] = observed_at, tuple(previous.values())
                # Bound retained owners independently of how often focus changes.
                ranked = sorted(self._control_groups, key=lambda owner: (
                    owner in self._pinned_owners, self._control_groups[owner][0]), reverse=True)
                self._control_groups = {owner: self._control_groups[owner] for owner in ranked[:4]}
            if now >= self._next_controls:
                wanted = list(self._pinned_owners)
                wanted.extend(self.owner_id(window) for window in self._windows if window.get('foreground'))
                shells = [self.owner_id(window) for window in self._windows if window.get('class') in
                          {'Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'Progman', 'WorkerW'}]
                if shells:
                    offset = self._shell_rotation % len(shells)
                    wanted.extend(shells[offset:] + shells[:offset])
                    self._shell_rotation += 1
                wanted = [owner for owner in dict.fromkeys(wanted) if owner in owners][:4]
                self.worker.request([dict(owners[owner], owner=owner) for owner in wanted])
                self._next_controls = now + (min(self.controls_interval, self.pinned_interval)
                                              if self._pinned_owners else self.controls_interval)
        observations = []

        def append(item, window, rect, identity):
            for monitor in monitors:
                native = _rect(monitor.native_bounds or monitor.bounds)
                clipped = _intersection(rect, native)
                if clipped is None:
                    continue
                observations.append(dict(item, id=f'{identity}@{monitor.key}',
                                         owner=self.owner_id(window), monitor=monitor.key,
                                         rect=_map_rect(clipped, monitor),
                                         owner_rect=_map_rect(_rect(window['rect']), monitor),
                                         top_visible=abs(clipped[1] - rect[1]) < 0.01,
                                         z=window['z']))

        for window in self._windows:
            append({'kind': window.get('kind', 'window'),
                    'support': window.get('class') not in {'Progman', 'WorkerW'}},
                   window, _rect(window['rect']), self.owner_id(window))
        for _observed_at, controls in self._control_groups.values():
            for control in controls:
                owner = owners.get(control.get('owner'))
                if owner is None or control.get('offscreen'):
                    continue
                previous, current = _rect(control['owner_rect']), _rect(owner['rect'])
                # Keep owner-local geometry across pure window translation.
                # A resize changes layout and must await a new UIA snapshot.
                if not self._same_size(previous, current):
                    continue
                dx, dy = current[0] - previous[0], current[1] - previous[1]
                source = _rect(control['rect'])
                translated = source[0] + dx, source[1] + dy, source[2] + dx, source[3] + dy
                rect = _intersection(translated, current)
                if rect is not None:
                    append({'kind': control['kind'], 'parent': control.get('parent', control['owner'])},
                           owner, rect, control['id'])
        self._update_tracking(observations, monitors, owners, now)
        observations.extend(self._visual_observations(monitors, owners, now))
        return tuple(observations)

    def close(self):
        if self.worker is not None:
            self.worker.close()
        self.closed = True
        self._windows, self._control_groups = (), {}
        self._pinned_owners = ()
        self._known_controls, self._tracking, self._pending_since = {}, {}, {}
        self._control_times, self._complete_scans, self._layout_changes = {}, {}, {}
        self._identity_signatures, self._retired_controls = {}, set()
        self._visual_edges, self._visual_tracking, self._visual_exclusions = {}, {}, ()


def _scan_controls(automation, module, windows, duration=0.2, limit=384, depth_limit=12):
    """Bounded cached ControlView traversal. Only geometry/identity properties."""
    kinds = {50000: 'button', 50019: 'tab', 50007: 'icon', 50024: 'icon',
             50006: 'icon', 50033: 'pane', 50021: 'pane', 50003: 'pane'}
    cache = automation.CreateCacheRequest()
    cache.TreeScope = 1  # TreeScope_Element: never request an unbounded subtree.
    for property_id in (30000, 30001, 30002, 30003, 30022):
        cache.AddProperty(property_id)
    walker = automation.ControlViewWalker
    controls, scanned_owners, complete_owners, visited, start = [], [], [], 0, time.monotonic()
    for index, window in enumerate(windows):
        if visited >= limit or time.monotonic() - start > duration:
            break
        remaining = len(windows) - index
        owner_limit = visited + max(1, (limit - visited) // remaining)
        owner_deadline = time.monotonic() + max(
            0.0, duration - (time.monotonic() - start)) / remaining
        scanned_owners.append(window['owner'])
        complete = True
        try:
            root = automation.ElementFromHandle(window['hwnd'])
            stack = [(root, 0, tuple(window['rect']), window['owner'])]
            while stack and visited < owner_limit and time.monotonic() <= owner_deadline:
                parent, depth, viewport, parent_id = stack.pop()
                if depth >= depth_limit:
                    complete = False
                    continue
                element = walker.GetFirstChildElementBuildCache(parent, cache)
                while element and visited < owner_limit and time.monotonic() <= owner_deadline:
                    visited += 1
                    offscreen = bool(element.GetCachedPropertyValue(30022))
                    bounds = element.GetCachedPropertyValue(30001)
                    clip, identity = viewport, parent_id
                    # Modern taskbar/browser controls may be hosted in another
                    # process than their HWND owner. Ownership is the traversed
                    # HWND subtree, not equality of process IDs.
                    if not offscreen and len(bounds) == 4:
                        x, y, width, height = bounds
                        rect = (x, y, x + width, y + height)
                        clip = _intersection(rect, viewport)
                        if clip:
                            runtime = tuple(element.GetCachedPropertyValue(30000))
                            identity = 'control:' + window['owner'] + ':' + ','.join(map(str, runtime))
                            kind = kinds.get(element.GetCachedPropertyValue(30003))
                            # A scrolled-off top edge cannot become a ledge at
                            # the scroll viewport's artificial clipping line.
                            if kind and runtime and abs(clip[1] - rect[1]) < 0.01:
                                controls.append({'id': identity, 'owner': window['owner'],
                                                 'owner_rect': window['rect'], 'rect': clip,
                                                 'kind': kind, 'parent': parent_id})
                    if not offscreen and clip:
                        stack.append((element, depth + 1, clip, identity))
                    element = walker.GetNextSiblingElementBuildCache(element, cache)
                if element:
                    complete = False
            if stack:
                complete = False
        except Exception:
            # Vanishing/inaccessible third-party windows are normal; the process
            # deadline handles COM providers that never return from a method.
            complete = False
        if complete:
            complete_owners.append(window['owner'])
    return {'controls': controls, 'scanned_owners': scanned_owners,
            'complete_owners': complete_owners,
            'owner_rects': {window['owner']: window['rect'] for window in windows
                            if window['owner'] in scanned_owners},
            'visited': visited, 'observed_at': start,
            'elapsed_ms': round((time.monotonic() - start) * 1000, 2)}


def run_helper():
    """Private stdio protocol; initialize COM MTA before importing comtypes."""
    sys.coinit_flags = 0
    import comtypes.client
    from comtypes.gen import UIAutomationClient as module
    automation = comtypes.client.CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            result = _scan_controls(automation, module, request.get('windows', ())[:4])
        except Exception:
            result = {'controls': [], 'error': 'geometry-provider-unavailable'}
        print(json.dumps(result), flush=True)


if __name__ == '__main__' and '--screen-uia-helper' in sys.argv:
    run_helper()
