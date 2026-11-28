"""Character-owned monitor placement and travel through physical display seams.

One topology belongs to the controller. Each companion keeps its own current
display; its saved home display is never overwritten by walking or hot unplug.
No desktop bounding rectangle is used as a substitute for connected monitors.
"""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import math

from PySide6.QtGui import QGuiApplication

from app.companion import Companion
from app.models import Bounds, State
from app.monitor_topology import MonitorTopology, read_monitors
from app.pet_controller import PetController
from app.profiles import active
from app.simulation import Simulation


@dataclass
class Stage:
    kind: str
    x: float
    y: float


@dataclass
class Transfer:
    portal: object
    stages: deque
    state: object
    age: float = 0


def _bounds(monitor):
    area = monitor.work_area
    return Bounds(area.left, area.top, area.right, area.bottom)


def _preferences(config):
    identity = config.character
    key = getattr(config, 'monitor_id', '')
    crossing = getattr(config, 'allow_monitor_crossing', True)
    return ((identity, key, config.selected_monitor if not key else None),
            crossing if type(crossing) is bool else False)


@contextmanager
def _context(controller, value):
    previous = getattr(controller, '_monitor_context', None)
    controller._monitor_context = value
    try:
        yield
    finally:
        controller._monitor_context = previous


def _home(controller, config):
    return controller._monitor_topology.resolve(getattr(config, 'monitor_id', ''), config.selected_monitor)


def _current(pet):
    return next((monitor for monitor in pet.controller._monitor_topology.monitors
                 if monitor.key == pet._monitor_key), None)


def _cancel(pet):
    was_moving = pet._monitor_transfer is not None
    pet._monitor_transfer = None
    pet._monitor_destination = None
    if was_moving:
        sim = pet.simulation
        monitor = _current(pet)
        if monitor is not None:
            sim.set_bounds(_bounds(monitor))
        sim.girl.vx = sim.girl.vy = 0
        sim._set(State.FALL if sim.girl.y < sim.bounds.bottom - 1 else State.IDLE, 2)


def _relocate(pet, monitor):
    if monitor is None:
        return
    _cancel(pet)
    sim = pet.simulation
    before = sim.bounds
    fraction = (sim.girl.x - before.left) / max(1, before.right - before.left)
    altitude = max(0, before.bottom - sim.girl.y)
    sim.reaction.motion = None
    sim._interrupt()
    sim.bounds = _bounds(monitor)
    sim.girl.x = monitor.work_area.left + fraction * monitor.work_area.width
    sim.girl.y = monitor.work_area.bottom - altitude
    sim.set_bounds(sim.bounds)
    if sim.state != State.DRAGGED:
        sim._set(State.FALL if altitude else State.IDLE, 2)
    pet._monitor_key = monitor.key


def _route(topology, start, target, geometry=None, girl=None):
    pending = deque([(start, [])])
    visited = {start}
    while pending:
        key, path = pending.popleft()
        if key == target:
            return path
        for portal in topology.portals_from(key):
            if geometry is not None:
                source = next(m for m in topology.monitors if m.key == portal.source)
                destination = next(m for m in topology.monitors if m.key == portal.target)
                if _contact(portal, source, destination, geometry, girl) is None:
                    continue
            if portal.target not in visited:
                visited.add(portal.target)
                pending.append((portal.target, [*path, portal]))
    return None


def _contact(portal, source, target, geometry, girl):
    horizontal = portal.side in ('left', 'right')
    low, high = portal.source_span
    target_low, target_high = portal.target_span
    length, target_length = high - low, target_high - target_low
    if horizontal:
        source_min = source.work_area.top + geometry.height
        target_min = target.work_area.top + geometry.height
        minimum = max(0, (source_min - low) / length,
                      (target_min - target_low) / target_length)
        maximum = 1
        preferred = (girl.y - low) / length
    else:
        half = geometry.width / 2
        minimum = max(0, (source.work_area.left + half - low) / length,
                      (target.work_area.left + half - target_low) / target_length)
        maximum = min(1, (source.work_area.right - half - low) / length,
                      (target.work_area.right - half - target_low) / target_length)
        preferred = (girl.x - low) / length
    if minimum > maximum:
        return None
    coordinate = low + min(maximum, max(minimum, preferred)) * length
    return coordinate, portal.map_coordinate(coordinate)


def _begin(pet, portal):
    sim = pet.simulation
    source = _current(pet)
    target = next((m for m in pet.controller._monitor_topology.monitors if m.key == portal.target), None)
    if source is None or target is None:
        return False
    contact = _contact(portal, source, target, sim.geometry, sim.girl)
    if contact is None:
        return False
    coordinate, mapped = contact
    area, other = source.work_area, target.work_area
    half = min(sim.geometry.width / 2, area.width / 2, other.width / 2)
    stages = deque()
    if sim.girl.y < area.bottom - 1:
        stages.append(Stage('fall', sim.girl.x, area.bottom))
    if portal.side in ('left', 'right'):
        sign = -1 if portal.side == 'left' else 1
        inner = area.left + half if sign < 0 else area.right - half
        destination_inner = other.right - half if sign < 0 else other.left + half
        stages.append(Stage('run', inner, area.bottom))
        if abs(coordinate - area.bottom) > .01:
            stages.append(Stage('climb', inner, coordinate))
        stages.append(Stage('run', portal.source_edge, coordinate))
        stages.append(Stage('remap', portal.target_edge, mapped))
        stages.append(Stage('run', destination_inner, mapped))
        if mapped < other.bottom - 1:
            stages.append(Stage('fall', destination_inner, other.bottom))
    else:
        if portal.side == 'top':
            wall = area.left + half if coordinate - area.left <= area.right - coordinate else area.right - half
            ceiling = area.top + sim.geometry.height
            stages.extend((Stage('run', wall, area.bottom), Stage('climb', wall, ceiling),
                           Stage('climb', coordinate, ceiling), Stage('climb', coordinate, portal.source_edge)))
        else:
            stages.extend((Stage('run', coordinate, area.bottom),
                           Stage('fall', coordinate, portal.source_edge)))
        stages.append(Stage('remap', mapped, portal.target_edge))
        if portal.target_edge < other.bottom - 1:
            stages.append(Stage('fall', mapped, other.bottom))
        elif portal.target_edge > other.bottom + 1:
            stages.append(Stage('climb', mapped, other.bottom))
    pet._monitor_transfer = Transfer(portal, stages, sim.state)
    sim.girl.vx = sim.girl.vy = 0
    return True


def _animation(pet, desired):
    loader = pet.loader
    for name in (desired, 'girl.walk_loop', 'girl.idle_front'):
        resolved, seen = name, set()
        while resolved not in loader.clips and resolved in loader.aliases and resolved not in seen:
            seen.add(resolved)
            resolved = loader.aliases[resolved]
        if resolved in loader.clips and loader.clips[resolved].frames:
            return name
    return 'girl.idle_front'


def _advance(pet, dt):
    sim, transfer = pet.simulation, pet._monitor_transfer
    sim.elapsed += dt
    for actor in sim.actors:
        actor.age += dt
    sim.reaction.complaint_age += dt
    sim.reaction.impact_age = min(.9, sim.reaction.impact_age + dt)
    sim._update_pigeons(dt)
    stage = transfer.stages[0]
    girl = sim.girl
    if stage.kind == 'remap':
        # Qt can leave logical coordinate gaps between physically touching DPI
        # islands. Only the native shared seam permits this coordinate remap.
        girl.x, girl.y = stage.x, stage.y
        pet._monitor_key = transfer.portal.target
        sim.bounds = _bounds(_current(pet))
        transfer.stages.popleft()
        if not transfer.stages:
            _finish(pet)
        return
    girl.animation = _animation(pet, {'run': 'girl.run_loop', 'climb': 'girl.climb_wall', 'fall': 'girl.fall_loop'}[stage.kind])
    dx, dy = stage.x - girl.x, stage.y - girl.y
    distance = math.hypot(dx, dy)
    if stage.kind == 'fall':
        girl.vy += sim.config.gravity * dt
        speed = max(1, girl.vy)
    else:
        speed = max(1, sim.config.pet_speed) * (1.8 if stage.kind == 'run' else 1)
        girl.vy = 0
    step = min(distance, speed * dt)
    if distance:
        girl.x += dx / distance * step
        girl.y += dy / distance * step
    if dx:
        girl.facing = -1 if dx < 0 else 1
    if distance <= speed * dt + 1e-8:
        transfer.stages.popleft()
        girl.vy = 0
        if not transfer.stages:
            _finish(pet)


def _finish(pet):
    sim, transfer = pet.simulation, pet._monitor_transfer
    pet._monitor_transfer = None
    sim.set_bounds(_bounds(_current(pet)))
    sim._turn = None
    sim._walk_direction = sim.girl.facing
    sim._set(transfer.state if transfer.state in (State.WALK, State.RUN) else State.WALK, 4)
    if _animation(pet, sim.girl.animation) != sim.girl.animation:
        # Data-only packages may provide idle art without a walk/run cycle.
        # End on their own valid idle instead of the archive's empty placeholder.
        sim._set(State.IDLE, 2)
        sim.girl.animation = _animation(pet, 'girl.idle_front')
    if pet._monitor_destination == pet._monitor_key:
        pet._monitor_destination = None
    pet.controller.sync_toggles()


def install():
    if getattr(PetController, '_monitor_runtime_installed', False):
        return
    init_controller, init_pet = PetController.__init__, Companion.__init__
    apply_pet, tick_pet, draw_pet = Companion.apply_config, Companion.tick, Companion.render
    command_pet, begin_drag, drag_pet = Companion.command, Companion.begin_drag, Companion.drag_to
    screen_bounds, step = PetController.screen_bounds, Simulation._step
    create_menu, sync = PetController.create_menu, PetController.sync_toggles

    def initialize_controller(self, *args, **kwargs):
        self._monitor_topology = MonitorTopology(read_monitors())
        self._monitor_context = None
        self._monitor_screen_connections = set()
        init_controller(self, *args, **kwargs)
        for screen in QGuiApplication.screens():
            connect_screen(self, screen)

    def initialize_pet(self, controller, slot, config, *args, **kwargs):
        self._monitor_key = None
        self._monitor_transfer = self._monitor_destination = None
        self._monitor_preference, self._monitor_crossing_allowed = _preferences(config)
        with _context(controller, config):
            init_pet(self, controller, slot, config, *args, **kwargs)
        monitor = _home(controller, config)
        if monitor is not None:
            self._monitor_key = monitor.key
        self.simulation._monitor_pet = self

    def get_bounds(self):
        context = getattr(self, '_monitor_context', None)
        if isinstance(context, Companion):
            monitor = _current(context)
        elif context is not None:
            monitor = _home(self, context)
        else:
            monitor = None
        return _bounds(monitor) if monitor is not None else screen_bounds(self)

    def apply_config(self, config, loader=None):
        signature, crossing = _preferences(config)
        same = signature == self._monitor_preference
        monitor = _current(self) if same and crossing else _home(self.controller, config)
        monitor = monitor or _home(self.controller, config)
        preserve = same and monitor is not None and monitor.key == self._monitor_key
        positions = [(actor, actor.x, actor.y) for actor in self.simulation.actors]
        old_bounds = self.simulation.bounds
        old_geometry = self.simulation.geometry.width, self.simulation.geometry.height
        in_transit = self._monitor_transfer is not None
        with _context(self.controller, self if preserve else config):
            apply_pet(self, config, loader)
        self._monitor_preference, self._monitor_crossing_allowed = signature, crossing
        if preserve:
            for actor, x, y in positions:
                actor.x, actor.y = x, y
            if in_transit:
                # A body can straddle the seam during transit. Ordinary saves
                # must not apply the stationary screen-edge clamp to that body.
                self.simulation.bounds = _bounds(monitor)
            else:
                self.simulation.set_bounds(_bounds(monitor))
        elif monitor is not None:
            self.simulation.bounds = old_bounds
            for actor, x, y in positions:
                actor.x, actor.y = x, y
            _relocate(self, monitor)
        if preserve and in_transit and old_geometry != (self.simulation.geometry.width, self.simulation.geometry.height):
            # New sprite dimensions change entry clearances and usable seams.
            # Replan from the restored live position instead of clamping into
            # a destination calculated for the old body size.
            transfer = self._monitor_transfer
            self._monitor_destination = self._monitor_destination or transfer.portal.target
            if self._monitor_key == transfer.portal.target:
                area, girl, geometry = monitor.work_area, self.simulation.girl, self.simulation.geometry
                half = min(geometry.width / 2, area.width / 2)
                x = min(area.right - half, max(area.left + half, girl.x))
                stages = deque([Stage('run', x, girl.y)])
                if girl.y < area.bottom - .01:
                    stages.append(Stage('fall', x, area.bottom))
                elif girl.y > area.bottom + .01:
                    stages.append(Stage('climb', x, area.bottom))
                self._monitor_transfer = Transfer(transfer.portal, stages, transfer.state)
            else:
                self._monitor_transfer = None
        if not active(self.controller.config, self.slot) or not crossing:
            _cancel(self)

    def connect_screen(self, screen, available=False):
        if id(screen) in self._monitor_screen_connections:
            return
        self._monitor_screen_connections.add(id(screen))
        screen.geometryChanged.connect(self.screens_changed)
        screen.logicalDotsPerInchChanged.connect(self.screens_changed)
        if available:
            screen.availableGeometryChanged.connect(self.screens_changed)

    def screens_changed(self, *_args):
        self._monitor_topology = MonitorTopology(read_monitors())
        for pet in getattr(self, 'companions', {}).values():
            monitor = _current(pet)
            if monitor is None:
                _relocate(pet, _home(self, pet.config))
            else:
                _cancel(pet)
                pet.simulation.set_bounds(_bounds(monitor))
        self.sync_toggles()

    def screen_added(self, screen):
        connect_screen(self, screen, True)
        screens_changed(self)

    def tick(self, dt, cursor):
        with _context(self.controller, self):
            tick_pet(self, dt, cursor)

    def draw(self, dt):
        with _context(self.controller, self):
            draw_pet(self, dt)

    def advance(self, dt):
        pet = getattr(self, '_monitor_pet', None)
        if pet is not None and pet._monitor_crossing_allowed and active(pet.controller.config, pet.slot):
            if pet._monitor_transfer is not None:
                _advance(pet, dt)
                return
            eligible = self.state in (State.WALK, State.RUN) and self.scene is None and not self.reaction.motion and self._turn is None
            if eligible:
                topology = pet.controller._monitor_topology
                portal = None
                if pet._monitor_destination:
                    route = _route(topology, pet._monitor_key, pet._monitor_destination, self.geometry, self.girl)
                    if route:
                        portal = route[0]
                    else:
                        pet._monitor_destination = None
                else:
                    direction = self._walk_direction
                    edge = self.bounds.right - self.geometry.width / 2 if direction > 0 else self.bounds.left + self.geometry.width / 2
                    speed = self.config.pet_speed * (1.8 if self.state == State.RUN else 1)
                    if 0 <= (edge - self.girl.x) * direction <= max(2, speed * dt):
                        candidates = tuple(p for p in topology.portals_from(pet._monitor_key)
                                           if _contact(p, _current(pet), next(m for m in topology.monitors if m.key == p.target),
                                                       self.geometry, self.girl) is not None)
                        side = 'right' if direction > 0 else 'left'
                        portal = next((p for p in candidates if p.side == side), None)
                        portal = portal or next((p for p in candidates if p.side in ('top', 'bottom')), None)
                if portal is not None and _begin(pet, portal):
                    _advance(pet, dt)
                    return
        step(self, dt)

    def request(self, identity, target):
        if identity not in self.config.positions:
            return False
        slot = self.config.positions.index(identity)
        if not active(self.config, slot):
            return False
        pet = self.companions[slot]
        if not pet._monitor_crossing_allowed or pet.simulation.state == State.DRAGGED:
            return False
        route = _route(self._monitor_topology, pet._monitor_key, target, pet.simulation.geometry, pet.simulation.girl)
        if not route:
            return False
        if pet.simulation.scene is not None or pet.simulation.physical_busy:
            return False
        if not pet.command('run'):
            return False
        pet._monitor_destination = target
        pet.simulation.girl.animation = _animation(pet, pet.simulation.girl.animation)
        return True

    def command(self, name):
        if self._monitor_transfer is not None:
            _cancel(self)
        return command_pet(self, name)

    def pickup(self, *args):
        _cancel(self)
        return begin_drag(self, *args)

    def drag(self, x, y):
        if self._monitor_crossing_allowed and self.simulation.state == State.DRAGGED:
            for monitor in self.controller._monitor_topology.monitors:
                area = monitor.bounds
                if area.left <= x < area.right and area.top <= y < area.bottom:
                    route = _route(self.controller._monitor_topology, self._monitor_key, monitor.key)
                    if route:
                        self._monitor_key = monitor.key
                        self.simulation.bounds = _bounds(monitor)
                    break
        with _context(self.controller, self):
            return drag_pet(self, x, y)

    def menu(self, slot=0):
        result = create_menu(self, slot)
        pet = self.companions[slot]
        submenu = result.addMenu('Мониторы')
        pet._monitor_menu = submenu
        populate_menu(self, pet, submenu)
        return result

    def populate_menu(self, pet, submenu):
        submenu.clear()
        pet._monitor_actions = {}
        identity = self.config.positions[pet.slot]
        for monitor in self._monitor_topology.monitors:
            action = submenu.addAction(f'Перейти: {monitor.label}')
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, key=monitor.key, identity=identity: self.request_monitor_move(identity, key))
            pet._monitor_actions[monitor.key] = action
        submenu.addSeparator()
        submenu.addAction('Выбрать домашний монитор…', self.open_settings)

    def sync_menus(self):
        sync(self)
        for pet in getattr(self, 'companions', {}).values():
            submenu = getattr(pet, '_monitor_menu', None)
            keys = {m.key for m in self._monitor_topology.monitors}
            if submenu is not None and set(pet._monitor_actions) != keys:
                populate_menu(self, pet, submenu)
            for key, action in getattr(pet, '_monitor_actions', {}).items():
                route = _route(self._monitor_topology, pet._monitor_key, key,
                               pet.simulation.geometry, pet.simulation.girl)
                blocked = action.blockSignals(True)
                action.setChecked(pet._monitor_key == key)
                action.setEnabled(bool(route) and pet._monitor_crossing_allowed and active(self.config, pet.slot))
                action.blockSignals(blocked)

    PetController.__init__ = initialize_controller
    Companion.__init__, Companion.apply_config = initialize_pet, apply_config
    Companion.tick, Companion.render = tick, draw
    Companion.command, Companion.begin_drag = command, pickup
    Companion.drag_to = drag
    PetController.screen_bounds = get_bounds
    PetController.screens_changed, PetController.screen_added = screens_changed, screen_added
    PetController.request_monitor_move = request
    PetController.create_menu, PetController.sync_toggles = menu, sync_menus
    Simulation._step = advance
    PetController._monitor_runtime_installed = True
