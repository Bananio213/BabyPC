"""Frozen screen-world QA: real geometry/IPC plus deterministic native scenes."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.character_profiles import LegacyConfig, coerce_config
from app.characters import CharacterLoader
from app.config import save_config
from app.models import State
from app.monitor_topology import read_monitors
from app.pet_controller import PetController
from app.screen_geometry import GeometryProvider
from app.screen_poses import poses_for
import app.pet_controller as controller_module
import app.screen_runtime as runtime


application = QApplication.instance() or QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ['BABBY_SCREEN_CHECK_REPORT'])
result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False))}
LOOKS = (('classic', 'default'), ('version2', 'default'),
         ('version2', 'outfit_03'), ('version2', 'outfit_04'))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(frame):
    image = frame.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(image.constBits().tobytes()).hexdigest()


def foreground_window():
    query = ctypes.windll.user32.GetForegroundWindow
    query.restype = ctypes.c_void_p
    return query()


def render_once(pet, dt):
    """Observe every native placement, including discarded intermediate poses."""
    window = pet.windows[id(pet.simulation.girl)]
    native_move, native_resize = window.move, window.resize
    previous = {name: window.__dict__.get(name) for name in ('move', 'resize')}
    present = {name: name in window.__dict__ for name in previous}
    moves, sizes = [], []

    def move(*args, **kwargs):
        point = args[0] if len(args) == 1 else None
        moves.append((point.x(), point.y()) if point is not None else tuple(args[:2]))
        return native_move(*args, **kwargs)

    def resize(*args, **kwargs):
        size = args[0] if len(args) == 1 else None
        sizes.append((size.width(), size.height()) if size is not None else tuple(args[:2]))
        return native_resize(*args, **kwargs)

    window.move, window.resize = move, resize
    try:
        pet.render(dt)
    finally:
        for name in previous:
            if present[name]:
                setattr(window, name, previous[name])
            else:
                delattr(window, name)
    visit = pet._screen_visit
    stage = visit.stage if visit is not None else 'ordinary'
    label = f'{pet.loader.character}/{pet.loader.preset}/{stage}'
    require(len(moves) == 1, f'{label} wrote {len(moves)} native positions: {moves}')
    # The archived window skips resize when its dimensions already match.
    require(len(sizes) <= 1, f'{label} wrote {len(sizes)} native sizes: {sizes}')
    require(moves[0] == (window.x(), window.y()), f'{label} native move was not final')
    require(not sizes or sizes[0] == (window.width(), window.height()),
            f'{label} native size was not final')
    require(window.size() == window._pixmap.size(), f'{label} native size differs from its final frame')
    if visit is not None and stage in ('enter', 'seated', 'exit'):
        poses, girl = pet._screen_poses, pet.simulation.girl
        if stage == 'seated':
            cx, cy = poses.contact(visit.age, pet.config.scale, girl.facing)
        else:
            age, _ = runtime._transition_age(pet, visit)
            cx, cy = poses.transition_contact(stage, age, pet.config.scale, girl.facing)
        require(abs(window.x() + cx - visit.attachment.last_x) <= 1.01
                and abs(window.y() + cy - visit.attachment.last_y) <= 1.01,
                f'{label} native contact moved off its support')
    placements = result.setdefault('native_placements', {'renders': 0, 'phases': {},
                                                        'one_move_per_render': True,
                                                        'at_most_one_resize_per_render': True})
    placements['renders'] += 1
    placements['phases'][label] = placements['phases'].get(label, 0) + 1
    return window


def native_geometry():
    monitors = read_monitors()
    require(monitors, 'No monitor available')
    provider = GeometryProvider()
    started = time.monotonic()
    observations = ()
    try:
        while time.monotonic() - started < 4:
            observations = provider.poll(monitors)
            if any(item['kind'] not in ('window', 'dialog') for item in observations):
                break
            application.processEvents()
            time.sleep(.025)
        require(observations, 'No actual desktop windows observed')
        require(all(f':{os.getpid()}@' not in item['id'] for item in observations),
                'Own application windows leaked into desktop geometry')
        require(provider.worker.process is not None and provider.worker.process.poll() is None,
                'Frozen UIA helper failed to start')
        controls = [item for item in observations if item['kind'] not in ('window', 'dialog')]
        result['native_geometry'] = dict(monitors=len(monitors), observations=len(observations),
                                         controls=len(controls), kinds=sorted({item['kind'] for item in observations}),
                                         frozen_helper_alive=True, own_pid_excluded=True)
        return monitors
    finally:
        provider.close()


def pose_sheet():
    sheet = QPixmap(6 * 200, 4 * 180)
    sheet.fill(QColor('#d4d8dc'))
    painter = QPainter(sheet)
    painter.setFont(QFont('Segoe UI', 10))
    painter.setPen(QColor('#52606b'))
    counts = {}
    for row, (identity, preset) in enumerate(LOOKS):
        poses = poses_for(CharacterLoader(identity, preset))
        require(poses is not None, f'No own edge animation for {identity}/{preset}')
        frames = [poses.frame(index / poses.fps) for index in range(6)]
        require(len({digest(frame) for frame in frames}) == 6, 'Leg cycle is static')
        for col, frame in enumerate(frames):
            painter.drawLine(col * 200 + 25, row * 180 + 136, col * 200 + 175, row * 180 + 136)
            painter.drawPixmap(col * 200, row * 180 + 20, frame)
            contact = poses.contact(col / poses.fps)
            require(contact == (100, 116), 'Seat contact drifts between frames')
        painter.drawText(8, row * 180 + 16, f'{identity}/{preset}')
        counts[f'{identity}/{preset}'] = 6
    painter.end()
    path = report.parent / 'screen-poses-native.png'
    require(sheet.save(str(path)), 'Cannot save native pose sheet')
    result['pose_cycles'] = counts
    result['contact_sheet'] = str(path)


def transition_sheet():
    # All cells use one fixed world ledge; the hands, pelvis and feet supply
    # their own authored contacts rather than centering the visible artwork.
    cell_width, cell_height = 240, 280
    sheet = QPixmap(8 * cell_width, len(LOOKS) * cell_height)
    sheet.fill(QColor('#d4d8dc'))
    painter = QPainter(sheet)
    painter.setFont(QFont('Segoe UI', 9))
    counts = {}
    for row, (identity, preset) in enumerate(LOOKS):
        poses = poses_for(CharacterLoader(identity, preset))
        require(poses is not None, f'No edge artwork for {identity}/{preset}')
        for kind_index, kind in enumerate(('enter', 'exit')):
            require(poses.has_transition(kind), f'No {kind} transition for {identity}/{preset}')
            clip = poses.transitions[kind]
            require(len(clip.frames) == 4, 'Incomplete authored transition')
            hashes = set()
            for index in range(4):
                age = (index + .1) / clip.fps
                frame = poses.transition_frame(kind, age)
                cx, cy = poses.transition_contact(kind, age)
                hashes.add(digest(frame))
                column = kind_index * 4 + index
                anchor_x, anchor_y = column * cell_width + 120, row * cell_height + 156
                painter.setPen(QColor('#52606b'))
                painter.drawLine(anchor_x - 95, anchor_y, anchor_x + 95, anchor_y)
                painter.drawPixmap(round(anchor_x - cx), round(anchor_y - cy), frame)
                painter.setPen(QColor('#d83d4c'))
                painter.drawLine(anchor_x - 4, anchor_y, anchor_x + 4, anchor_y)
                painter.drawLine(anchor_x, anchor_y - 4, anchor_x, anchor_y + 4)
                painter.setPen(QColor('#26333e'))
                painter.drawText(column * cell_width + 8, row * cell_height + 17,
                                 f'{identity}/{preset} {kind} {index + 1}')
            require(len(hashes) == 4, f'{kind} transition is static or duplicates frames')
            # A once-only clip holds its final frame; it never loops to grip.
            final = digest(poses.transition_frame(kind, clip.duration - .001))
            require(digest(poses.transition_frame(kind, clip.duration + 50)) == final,
                    f'{kind} transition loops after completion')
            counts[f'{identity}/{preset}/{kind}'] = 4
    painter.end()
    path = report.parent / 'screen-transitions-native.png'
    require(sheet.save(str(path)), 'Cannot save native transition sheet')
    result['transition_frames'] = counts
    result['transition_contact_sheet'] = str(path)


class FakeProvider:
    def __init__(self, records):
        self.records = records

    def poll(self, monitors):
        return tuple(self.records)

    def close(self):
        pass


def rendered_contacts(controller, surface, x):
    """Exercise the real SpriteWindow, including rounded scale and mirroring."""
    original = coerce_config(controller.config)
    checked = 0
    seated_checked = 0
    try:
        for identity, preset in LOOKS:
            for scale in (1.013, 1.25):
                for other in controller.companions.values():
                    runtime._clear(other)
                selected = coerce_config(controller.config)
                selected.set_profile(identity, {'character_preset': preset, 'scale': scale})
                require(controller.update_config(selected), 'Renderer QA config rejected')
                pet = controller.companions[controller.config.positions.index(identity)]
                poses = pet._screen_poses
                require(poses is not None, 'Costume update lost its own edge artwork')
                for facing in (-1, 1):
                    runtime._clear(pet)
                    runtime.refresh(controller)
                    pet.simulation.girl.x, pet.simulation.girl.y = x, surface.y
                    pet.simulation.girl.facing = facing
                    runtime._seat(pet, surface, x, enter=True)
                    runtime.refresh(controller)
                    visit = pet._screen_visit
                    require(visit.stage == 'enter' and visit.plan[0] == 0,
                            'Native renderer fixture cannot fit the complete enter clip')
                    for kind in ('enter', 'exit'):
                        if kind == 'exit':
                            # Reach the real seated state before invoking the
                            # public exit command, rather than inventing it.
                            for _ in range(180):
                                pet.tick(1 / 120, (surface.owner_rect.right + 90, surface.y - 120))
                                if pet._screen_visit.seated:
                                    break
                            require(pet._screen_visit.seated, 'Renderer fixture did not settle')
                            for index in range(6):
                                seated = pet._screen_visit
                                seated.age = (index + .1) / poses.fps
                                expected = poses.frame(seated.age, scale, facing)
                                before = seated.age
                                painted = None
                                for _ in range(3):
                                    window = render_once(pet, 0)
                                    require(seated.age == before, 'Redraw advanced the seated clock')
                                    require(digest(window._pixmap) == digest(expected),
                                            'Actual renderer chose another seated frame')
                                    current_painted = digest(window.grab())
                                    require(painted is None or current_painted == painted,
                                            'Identical seated redraw changed the native painted frame')
                                    painted = current_painted
                                seated_checked += 1
                            require(pet.command('screen_leave'), 'Native exit command rejected')
                            visit = pet._screen_visit
                            require(visit.stage == 'exit', 'Exit skipped its authored clip')
                        clip = poses.transitions[kind]
                        require(visit.plan[0] == 0 and abs(visit.plan[1] - clip.duration) < 1e-6,
                                'Native renderer fixture clipped an authored transition')
                        _, duration = runtime._transition_age(pet, visit)
                        window = pet.windows[id(pet.simulation.girl)]
                        for index in range(4):
                            authored_age = (index + .1) / clip.fps
                            visit.age = duration * authored_age / clip.duration
                            expected = poses.transition_frame(kind, authored_age, scale, facing)
                            cx, cy = poses.transition_contact(kind, authored_age, scale, facing)
                            before = visit.age
                            painted = None
                            for _ in range(3):
                                render_once(pet, 0)
                                require(visit.age == before, 'Redraw advanced a transition clock')
                                require(digest(window._pixmap) == digest(expected),
                                        'Actual renderer chose another transition frame')
                                require(abs(window.x() + cx - visit.attachment.last_x) <= 1.01
                                        and abs(window.y() + cy - visit.attachment.last_y) <= 1.01,
                                        'Actual scaled or mirrored contact moved off its support')
                                current_painted = digest(window.grab())
                                require(painted is None or current_painted == painted,
                                        'Identical transition redraw changed the native painted frame')
                                painted = current_painted
                            checked += 1
    finally:
        for pet in controller.companions.values():
            runtime._clear(pet)
        require(controller.update_config(original), 'Cannot restore isolated renderer QA config')
    result['rendered_contacts'] = dict(frames=checked, looks=len(LOOKS), scales=[1.013, 1.25],
                                        facings=[-1, 1], redraw_clock_stable=True,
                                        seated_frames=seated_checked, native_paint_stable=True)


def manual_seating(controller, records):
    """Use the actual drag/release callback and native edge renderer."""
    original = list(records)
    pet = controller.companions[controller.config.positions.index('version2')]
    for other in controller.companions.values():
        runtime._clear(other)
    owner = records[0]
    left, top, right, bottom = owner['rect']
    x = (left + right) / 2
    icon = dict(id='qa-folder', owner=owner['owner'], monitor=owner['monitor'],
                rect=[x - 30, top + 80, x + 30, top + 130], owner_rect=owner['rect'],
                z=owner['z'], kind='icon')
    point = x, top + 100
    try:
        records.append(icon)
        runtime.refresh(controller)
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
        # The release can carry a newer position than the last mouse move.
        pet.drag_to(point[0] + 170, point[1])
        window = pet.windows[id(pet.simulation.girl)]
        window._dragging = True
        event = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(*point),
                            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        window.mouseReleaseEvent(event)
        visit = pet._screen_visit
        require(visit is not None and visit.manual and visit.seated
                and visit.surface_id == 'qa-folder', 'Native drop did not choose the folder')
        require(10 <= visit.dwell <= 15, 'Manual seating used the autonomous duration')
        dwell = visit.dwell
        render_once(pet, 0)
        window = pet.windows[id(pet.simulation.girl)]
        require(window._interactive, 'Manual seat cannot be picked up without Alt')
        for index in range(60):
            if index % 30 == 0:
                runtime.refresh(controller)
            pet.tick(1 / 60, point)
            render_once(pet, 1 / 60)
        require(pet._screen_visit is visit and visit.seated,
                'The pointer remaining over the folder immediately cancelled manual seating')
        before_age, before_rng = visit.age, pet._screen_rng.getstate()
        for _ in range(8):
            render_once(pet, 0)
        controller.set_paused(True)
        for _ in range(8):
            pet.tick(1 / 60, point)
            render_once(pet, 0)
        controller.set_paused(False)
        require(visit.age == before_age and pet._screen_rng.getstate() == before_rng,
                'Manual seating advanced while paused or redrawing')
        visit.age = dwell - 1 / 120
        pet.tick(1 / 60, point)
        render_once(pet, 1 / 60)
        require(visit.stage == 'exit', 'Manual seating did not end after its sampled duration')
        for index in range(180):
            if index % 30 == 0:
                runtime.refresh(controller)
            pet.tick(1 / 60, point)
            render_once(pet, 1 / 60)
            if pet._screen_visit is None:
                break
        require(pet._screen_visit is None, 'Manual seating exit did not finish')
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
        pet.drag_to(*point)
        pet.simulation.end_drag()
        visit = pet._screen_visit
        require(visit is not None and visit.manual, 'Immediate manual replacement was blocked by cooldown')
        before = pet.simulation.girl.x, pet.simulation.girl.y
        records[:] = [dict(record, rect=[value + (20 if index % 2 == 0 else 15)
                                         for index, value in enumerate(record['rect'])],
                           owner_rect=[value + (20 if index % 2 == 0 else 15)
                                       for index, value in enumerate(record['owner_rect'])]) for record in records]
        runtime.refresh(controller)
        pet.tick(1 / 60, point)
        render_once(pet, 1 / 60)
        require(pet._screen_visit is visit
                and (pet.simulation.girl.x, pet.simulation.girl.y) == (before[0] + 20, before[1] + 15),
                'Manual seat lost its local folder contact during owner translation')
        records[:] = [record for record in records if record['id'] != 'qa-folder']
        runtime.refresh(controller)
        pet.tick(1 / 60, point)
        require(pet._screen_visit is None and pet.simulation.state == State.FALL,
                'Removed manual target left a floating character')
        result['manual_seating'] = dict(profile='version2', target_kind='icon',
                                         sampled_dwell=round(dwell, 6), dwell_range=[10, 15],
                                         actual_drag_release=True, pointer_remains_stable=True,
                                         native_release_signal=True,
                                         final_native_release_position=True,
                                         character_pixels_grabbable=True, pause_redraw_stable=True,
                                         authored_exit_completed=True, immediate_replacement=True,
                                         owner_translation=True, missing_target_falls=True)
    finally:
        runtime._clear(pet)
        records[:] = original
        runtime.refresh(controller)


def seated_pickup(controller, surface, x):
    """Exercise normal mouse events with the packaged quick-reply hooks."""
    pet = controller.companions[controller.config.positions.index('version2')]
    window = pet.windows[id(pet.simulation.girl)]

    def mouse(kind, position):
        point = QPointF(*position)
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        event = QMouseEvent(kind, point - QPointF(window.pos()), point,
                            button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(window, event)

    checked = []
    try:
        for manual in (False, True):
            runtime._clear(pet)
            runtime.refresh(controller)
            runtime._seat(pet, surface, x, manual=manual)
            visit = pet._screen_visit
            render_once(pet, 0)
            require(window._interactive
                    and not window.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    and not window.windowFlags() & Qt.WindowType.WindowTransparentForInput,
                    'Seated Nastya ignores normal mouse input')
            image, mask = window._pixmap.toImage(), window.mask()
            opaque = next(QPoint(px, py) for py in range(image.height()) for px in range(image.width())
                          if image.pixelColor(px, py).alpha() >= 250 and mask.contains(QPoint(px, py)))
            require(any(image.pixelColor(px, py).alpha() == 0 and not mask.contains(QPoint(px, py))
                        for py in range(image.height()) for px in range(image.width())),
                    'Transparent sprite area lost its click-through mask')
            point = window.mapToGlobal(opaque)
            origin = point.x(), point.y()
            pet.tick(1 / 60, origin)
            render_once(pet, 1 / 60)
            require(pet._screen_visit is visit and visit.seated,
                    'Approaching the seated character evicts her before pickup')
            mouse(QEvent.Type.MouseButtonPress, origin)
            mouse(QEvent.Type.MouseButtonRelease, origin)
            require(pet._screen_visit is visit and pet._quick_reply.isVisible()
                    and pet.simulation.state != State.DRAGGED,
                    'A short seated click no longer opens quick reply')
            pet._quick_reply.hide()
            mouse(QEvent.Type.MouseButtonPress, origin)
            moved = origin[0] + QApplication.startDragDistance() + 12, origin[1] - 30
            mouse(QEvent.Type.MouseMove, moved)
            require(window._dragging and pet.simulation.state == State.DRAGGED
                    and pet._screen_visit is None
                    and controller.screen_world.reservation(runtime._actor_id(pet)) is None,
                    'Normal seated pickup did not release the support and start dragging')
            render_once(pet, 0)
            require(window._dragging and window._interactive, 'Redraw terminated the mouse hold')
            dropped = x, surface.y + 15
            mouse(QEvent.Type.MouseMove, dropped)
            mouse(QEvent.Type.MouseButtonRelease, dropped)
            require(not window._dragging and pet._screen_visit is not None
                    and pet._screen_visit.manual and 10 <= pet._screen_visit.dwell <= 15,
                    'Picked-up character cannot be seated again by releasing the mouse')
            checked.append('manual' if manual else 'autonomous')
        result['seated_pickup'] = dict(profile='version2', placements=checked, alt_required=False,
                                       normal_mouse_events=True, transparent_pixels_pass_through=True,
                                       cursor_approach_stable=True, quick_reply_short_click=True,
                                       reservation_released=True, redraw_preserves_drag=True,
                                       manual_replacement=True)
    finally:
        runtime._clear(pet)


def visual_seating(controller, monitors):
    """Detect a real painted panel border with the production screen capture."""
    pet = controller.companions[controller.config.positions.index('version2')]
    old_provider = controller._screen_provider
    original_exclusions = runtime._visual_exclusions
    original_key, original_bounds = pet._monitor_key, pet.simulation.bounds
    checked = []

    class Panel(QWidget):
        def __init__(self):
            super().__init__()
            self.line = True
            self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.WindowStaysOnTopHint)

        def paintEvent(self, event):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(28, 29, 32))
            if self.line:
                painter.fillRect(12, 100, self.width() - 24, 2, QColor(62, 64, 67))
            painter.end()

    class Worker:
        def result(self):
            return None

        def request(self, targets):
            pass

        def close(self):
            pass

    for monitor in monitors:
        panel, provider = Panel(), None
        try:
            for other in controller.companions.values():
                runtime._clear(other)
            area = monitor.bounds
            panel.setGeometry(round(area.left + 150), round(area.top + 170), 440, 230)
            panel.show()
            panel.raise_()
            application.processEvents()
            logical = panel.x(), panel.y(), panel.x() + panel.width(), panel.y() + panel.height()
            # This controlled QA widget stands in for another application's
            # panel. Product code masks every real top-level window it owns.
            runtime._visual_exclusions = lambda subject: tuple(
                rect for rect in original_exclusions(subject) if rect != logical)
            native = monitor.native_bounds or area
            physical = tuple((native.left + (value - area.left) * native.width / area.width
                              if index % 2 == 0 else
                              native.top + (value - area.top) * native.height / area.height)
                             for index, value in enumerate(logical))

            class Backend:
                def windows(self):
                    return (dict(hwnd=123456, pid=998877, rect=physical, z=0, visible=True),)

            provider = GeometryProvider(backend=Backend(), worker=Worker())
            controller._screen_provider = provider
            pet._monitor_key = monitor.key
            from app.monitor_runtime import _bounds as monitor_bounds
            pet.simulation.bounds = monitor_bounds(monitor)
            runtime.refresh(controller)
            # Deliberately miss the thin border by 38 logical pixels. The
            # live hint, not a pixel-perfect drop, must make this discoverable.
            point = panel.x() + 220, panel.y() + 138
            foreground = foreground_window()
            pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
            pet.drag_to(*point)
            pet._screen_preview_at = -float('inf')
            render_once(pet, 0)
            hint = pet._screen_drop_hint
            target = pet._screen_preview
            require(target is not None and target[1].kind == 'visual_edge'
                    and hint.isVisible() and hint.accessibleName() == 'Отпустите — сесть',
                    'The painted panel did not offer a visible seating preview')
            require(controller.screen_world.reservation(runtime._actor_id(pet)) is None,
                    'Preview reserved the support before release')
            require(foreground_window() == foreground, 'Seating hint stole native Windows focus')
            require(hint.windowFlags() & Qt.WindowType.WindowTransparentForInput
                    and hint.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents),
                    'Seating preview intercepted the drag or underlying application input')
            preview_contact = target[2], target[1].y
            if not checked:
                snapshot = report.parent / 'drop-preview-native.png'
                require(hint.grab().save(str(snapshot)), 'Could not save native preview QA image')
                result['drop_preview_snapshot'] = str(snapshot)
            pet.windows[id(pet.simulation.girl)].drag_ended.emit()
            visit = pet._screen_visit
            require(visit is not None and visit.manual and visit.surface_id.startswith('visual:'),
                    f'Real painted panel border was not a manual target on {monitor.key}')
            require((pet.simulation.girl.x, pet.simulation.girl.y) == preview_contact
                    and not hint.isVisible(), 'Release disagreed with its offered contact or retained the hint')
            render_once(pet, 0)
            require(abs(pet.simulation.girl.y - (panel.y() + 100)) <= 3,
                    'Painted border contact disagrees with the actual screenshot')
            panel.line = False
            panel.update()
            application.processEvents()
            # Force the next bounded validation without a long real-time sleep.
            provider._visual_edges[visit.surface_id]['next_check'] = 0
            runtime.refresh(controller)
            pet.tick(1 / 60, point)
            require(pet._screen_visit is None and pet.simulation.state == State.FALL,
                    'Removed painted border retained an invisible visual support')
            checked.append(dict(monitor=monitor.key, actual_screen_capture=True,
                                visual_manual_seat=True, border_disappearance_releases=True,
                                preview_at_38px_distance=True, preview_matches_release=True,
                                preview_does_not_reserve=True, native_focus_preserved=True,
                                preview_mouse_transparent=True))
        finally:
            runtime._clear(pet)
            if provider is not None:
                provider.close()
            panel.close()
            panel.deleteLater()
            controller._screen_provider = old_provider
            runtime._visual_exclusions = original_exclusions
            pet._monitor_key, pet.simulation.bounds = original_key, original_bounds
            runtime.refresh(controller)
            application.processEvents()
    result['visual_manual_seating'] = checked


def natural_behavior(controller, surface, x):
    """Prove the packaged defaults and complete natural sit/exit lifecycle."""
    pet = controller.companions[controller.config.positions.index('version2')]
    require(pet.config.screen_activity == 'balanced', 'Nastya lost her natural default')
    require(controller.config.for_profile('classic').screen_activity == 'legacy',
            'First profile no longer retains its previous behavior')
    require((pet.config.screen_sit_min, pet.config.screen_sit_max) == (25, 60),
            'Packaged sitting duration defaults disagree with profile settings')
    physics_rng = pet.simulation.rng.getstate()
    schedules = {}
    for mode, startup, cooldown in [('calm', (60, 120), (120, 240)),
                                     ('balanced', (30, 60), (60, 120)),
                                     ('lively', (15, 30), (30, 60))]:
        pet.config.screen_activity = mode
        schedules[mode] = {}
        for reason, limits in [('startup', startup), ('cooldown', cooldown), ('retry', (20, 35))]:
            runtime._schedule_visit(pet, reason)
            delay = pet._screen_next_visit - pet.simulation.elapsed
            require(limits[0] <= delay <= limits[1], f'{mode}/{reason} timing escaped its range')
            schedules[mode][reason] = round(delay, 6)
    pet.config.screen_activity = 'balanced'
    runtime.refresh(controller)
    runtime._seat(pet, surface, x)
    visit = pet._screen_visit
    require(25 <= visit.dwell <= 60 and visit.age == 0, 'Seated dwell was not sampled correctly')
    require(pet.simulation.rng.getstate() == physics_rng, 'Natural sampling consumed the physics RNG')
    dwell, random_state = visit.dwell, pet._screen_rng.getstate()
    cursor = (surface.owner_rect.right + 150, surface.y - 150)
    for _ in range(8):
        render_once(pet, 0)
    require(visit.age == 0 and pet._screen_rng.getstate() == random_state,
            'Native redraw consumed natural behavior time or randomness')
    for mode in ('paused', 'hidden'):
        if mode == 'paused':
            controller.set_paused(True)
        else:
            controller.visible = False
        for _ in range(8):
            pet.tick(1 / 60, cursor)
            render_once(pet, 0)
        require(pet._screen_visit is visit and visit.age == 0 and visit.dwell == dwell
                and pet._screen_rng.getstate() == random_state,
                f'{mode} consumed the seated duration or resampled a habit')
        if mode == 'paused':
            controller.set_paused(False)
        else:
            controller.visible = True
    visit.age = dwell - 1 / 120
    runtime.refresh(controller)
    pet.tick(1 / 60, cursor)
    render_once(pet, 1 / 60)
    require(visit.stage == 'exit', 'Natural seated duration did not trigger its authored exit')
    for index in range(180):
        if index % 30 == 0:
            runtime.refresh(controller)
        pet.tick(1 / 60, cursor)
        render_once(pet, 1 / 60)
        if pet._screen_visit is None:
            break
    require(pet._screen_visit is None, 'Natural exit did not finish')
    delay = pet._screen_next_visit - pet.simulation.elapsed
    require(60 <= delay <= 120, 'Natural exit omitted its rest period')
    require(any(entry[:2] == (surface.id, surface.owner) for entry in pet._screen_recent),
            'An actually reached support was not remembered')
    result['natural_behavior'] = dict(default_activity='balanced', first_profile='legacy',
                                       default_sit_range=[25, 60], sampled_dwell=round(dwell, 6),
                                       schedules=schedules, cooldown_after_exit=round(delay, 6),
                                       physics_rng_unchanged=True, redraw_stable=True,
                                       paused_hidden_stable=True, authored_exit_completed=True,
                                       reached_support_remembered=True)


def scenes(monitors, preferences):
    monitor = next((item for item in monitors if item.primary), monitors[0])
    area = monitor.work_area
    width = min(500, area.width - 180)
    left, top = area.left + (area.width - width) / 2, area.top + 190
    require(area.height > 350 and width > 200, 'Display too small for native scene QA')
    rect = [left, top, left + width, min(area.bottom - 15, top + 300)]
    records = [dict(id='qa-window', owner='qa-owner', monitor=monitor.key,
                    rect=rect, owner_rect=rect, z=0, kind='window')]
    selected = coerce_config(LegacyConfig(dual_enabled=True, speech_enabled=False,
                                          second_speech_enabled=False, telegram_sender_id=0,
                                          second_telegram_sender_id=0))
    for identity in ('classic', 'version2'):
        selected.set_profile(identity, {'monitor_id': monitor.key})
    selected.set_profile('version2', {'character_preset': 'outfit_04'})
    old_factory, old_save = runtime.make_provider, controller_module.save_config
    runtime.make_provider = lambda: FakeProvider(records)
    controller_module.save_config = lambda config: save_config(config, preferences)
    controller = None
    try:
        controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
        controller.timer.stop()
        controller._screen_timer.stop()
        visual_seating(controller, monitors)
        manual_seating(controller, records)
        natural_behavior(controller, controller.screen_world.get('qa-window'), left + width / 2)
        seated_pickup(controller, controller.screen_world.get('qa-window'), left + width / 2)
        rendered_contacts(controller, controller.screen_world.get('qa-window'), left + width / 2)
        seen = {}
        transition_counts = {}
        for slot, pet in controller.companions.items():
            sim = pet.simulation
            sim.director.remaining = sim.director.look_remaining = 10000
            sim._set(State.IDLE, 10000)
            sim.girl.x, sim.girl.y = area.left + 80, area.bottom
            sim.girl.vx = sim.girl.vy = 0
            pet._screen_next_visit = 10000
            target = left + width * (.3 if slot == 0 else .7)
            require(runtime.request_perch(pet, 'qa-window', target), 'Perch request rejected')
            animations = set()
            transition_hashes = set()
            paused_enter = False
            for tick in range(2400):
                if tick % 30 == 0:
                    runtime.refresh(controller)
                previous = sim.girl.x, sim.girl.y
                pet.tick(1 / 30, (area.right - 2, area.top + 2))
                render_once(pet, 1 / 30)
                animations.add(sim.girl.animation)
                require(max(abs(sim.girl.x - previous[0]), abs(sim.girl.y - previous[1]))
                        <= pet.config.pet_speed / 30 + .01, 'Approach teleported')
                visit = pet._screen_visit
                require(visit is not None, 'Approach lost its support')
                if visit.stage == 'enter':
                    window = pet.windows[id(sim.girl)]
                    transition_hashes.add(digest(window._pixmap))
                    if not paused_enter:
                        controller.set_paused(True)
                        before = visit.age, sim.girl.x, sim.girl.y
                        for _ in range(5):
                            pet.tick(1 / 30, (area.right - 2, area.top + 2))
                            render_once(pet, 0)
                        require((visit.age, sim.girl.x, sim.girl.y) == before,
                                'Paused native enter clip advanced')
                        controller.set_paused(False)
                        paused_enter = True
                if pet._screen_visit is not None and pet._screen_visit.seated:
                    break
            require(pet._screen_visit is not None and pet._screen_visit.seated, 'Approach did not finish')
            require('girl.climb_wall' in animations, 'No climb animation played')
            require(len(transition_hashes) == 4, 'Native approach skipped authored enter frames')
            require(paused_enter, 'Native approach never entered its transition phase')
            before = pet._screen_visit.age
            for _ in range(10):
                render_once(pet, 0)
            require(pet._screen_visit.age == before, 'Redraw advanced the leg clock')
            seen[sim.config.character] = sorted(animations)
            transition_counts[sim.config.character] = {'enter': len(transition_hashes)}
        # Both reservations exist concurrently, owned by characters.
        require(len(controller.screen_world._reservations) == 2, 'Two profiles did not share the world')
        moved = [value + (20 if index % 2 == 0 else 10) for index, value in enumerate(rect)]
        records[0] = dict(records[0], rect=moved, owner_rect=moved)
        runtime.refresh(controller)
        for pet in controller.companions.values():
            old_x, old_y = pet.simulation.girl.x, pet.simulation.girl.y
            pet.tick(1 / 30, (area.right - 2, area.top + 2))
            require((pet.simulation.girl.x, pet.simulation.girl.y) == (old_x + 20, old_y + 10),
                    'Moving owner lost local attachment')
        # A normal action is deferred until the character has stood up. The
        # archived activity layer then owns the deliberate descent and scene.
        for pet in controller.companions.values():
            identity = pet.simulation.config.character
            command = 'wave' if identity == 'classic' else 'activity_phone'
            require(pet.command(command), f'Queued normal action {identity}/{command} rejected')
            require(pet._screen_visit is not None and pet._screen_visit.stage == 'exit',
                    'Normal action skipped the exit transition')
            exit_hashes = set()
            window = pet.windows[id(pet.simulation.girl)]
            for _ in range(180):
                if pet._screen_visit is None:
                    break
                render_once(pet, 0)
                exit_hashes.add(digest(window._pixmap))
                pet.tick(1 / 120, (area.right - 2, area.top + 2))
            require(pet._screen_visit is None, 'Exit never released the queued normal action')
            require(len(exit_hashes) == 4, 'Native exit skipped authored frames or looped')
            require(pet.simulation.reaction.motion is not None,
                    'Queued normal action did not begin its ordinary descent')
            require(controller.screen_world.reservation(runtime._actor_id(pet)) is None,
                    'Finished exit retained its reservation')
            transition_counts[identity]['exit'] = len(exit_hashes)
            transition_counts[identity]['queued_command'] = command
        # Reattach to retain the independent owner-closure check after both
        # normal commands have proved their real transition handoff.
        surface = controller.screen_world.get('qa-window')
        for slot, pet in controller.companions.items():
            runtime._seat(pet, surface, left + width * (.3 if slot == 0 else .7) + 20)
            pet.tick(1 / 30, (area.right - 2, area.top + 2))
        records.clear()
        runtime.refresh(controller)
        for pet in controller.companions.values():
            pet.tick(1 / 30, (area.right - 2, area.top + 2))
            require(pet._screen_visit is None and pet.simulation.state == State.FALL,
                    'Closing owner left a floating character')
        result['scenes'] = dict(animations=seen, shared_world=True, continuous_approach=True,
                                owner_translation=True, close_falls=True, redraw_clock_stable=True,
                                authored_transitions=transition_counts, enter_pause_stable=True,
                                normal_action_queued_until_exit=True)
    finally:
        if controller is not None:
            controller.quit()
        runtime.make_provider, controller_module.save_config = old_factory, old_save


def verify():
    started = time.monotonic()
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        monitors = native_geometry()
        pose_sheet()
        transition_sheet()
        with tempfile.TemporaryDirectory(prefix='babby-screen-preferences-') as temporary:
            scenes(monitors, Path(temporary) / 'config.json')
        result['preferences_redirected'] = True
        result['ok'] = True
    except Exception as error:
        result['error'] = repr(error)
        result['traceback'] = traceback.format_exc()
    finally:
        result['elapsed_seconds'] = round(time.monotonic() - started, 3)
        report.write_text(json.dumps(result, indent=2), encoding='utf8')
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result['ok'] else 1)
