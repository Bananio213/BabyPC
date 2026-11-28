"""Shared, model-independent geometry of visible desktop supports.

All coordinates are logical desktop coordinates and rectangles have exclusive
right/bottom edges. Motion positions here describe the actor's contact point
(feet or seat), never its sprite's top-left corner. No platform/GUI calls live
in this module: a complete provider snapshot replaces the previous one.
"""
from dataclasses import dataclass
import math

from app.monitor_topology import Rect


def _rect(value):
    result = value if isinstance(value, Rect) else Rect(*map(float, value))
    if (not all(math.isfinite(v) for v in
                (result.left, result.top, result.right, result.bottom))
            or result.width <= 0 or result.height <= 0):
        raise ValueError('Invalid screen rectangle')
    return result


def _overlap(a, b):
    return (a.left < b.right and b.left < a.right
            and a.top < b.bottom and b.top < a.bottom)


def _subtract(spans, left, right):
    return tuple(piece for a, b in spans for piece in
                 ((a, min(b, left)), (max(a, right), b)) if piece[1] > piece[0])


@dataclass(frozen=True)
class Surface:
    id: str
    owner: str
    monitor: str
    rect: Rect
    owner_rect: Rect
    z: int
    kind: str
    spans: tuple[tuple[float, float], ...]

    @property
    def left(self):
        return self.rect.left

    @property
    def right(self):
        return self.rect.right

    @property
    def y(self):
        return self.rect.top

    @property
    def bottom(self):
        return self.rect.bottom

    def supports(self, x, halfwidth=0):
        return (math.isfinite(x) and math.isfinite(halfwidth) and halfwidth >= 0
                and any(a <= x - halfwidth and x + halfwidth <= b
                        for a, b in self.spans))


@dataclass(frozen=True)
class Reservation:
    actor_id: str
    surface_id: str
    owner: str
    local_x: float
    halfwidth: float
    x: float
    y: float
    contact_halfwidth: float | None = None
    above: float = 0
    below: float = 0


@dataclass(frozen=True)
class Landing:
    surface: Surface
    x: float
    y: float
    t: float


@dataclass(frozen=True)
class Route:
    # Ordered contacts: walk on floor, climb outside wall, walk onto support.
    points: tuple[tuple[str, float, float], ...]
    side: str
    target_x: float


class ScreenWorld:
    def __init__(self, ttl=2.0):
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError('Snapshot lifetime must be positive')
        self.ttl = ttl
        self.surfaces = ()
        self._drop_surfaces = ()
        self._by_id = {}
        self._windows = ()
        self._bounds = {}
        self._reservations = {}
        self.observed_at = None
        self.version = 0

    def update(self, observations, now, monitor_bounds=None):
        """Publish a complete snapshot; disappearing supports vanish at once.

        Records with support=False or top_visible=False still occlude other
        owners. A monitor cut through a window is not a new top edge. Controls
        from the same owner never obscure one another. Bad provider records
        are omitted rather than poisoning the shared world for every profile.
        """
        if not math.isfinite(now):
            raise ValueError('Snapshot time must be finite')
        bounds = ({str(key): _rect(value) for key, value in monitor_bounds.items()}
                  if monitor_bounds is not None else self._bounds)
        records = []
        used = set()
        for item in observations:
            try:
                identity = str(item['id'])
                if not identity or identity in used:
                    continue
                record = (identity, str(item['owner']), str(item['monitor']),
                          _rect(item['rect']), _rect(item['owner_rect']),
                          int(item['z']), str(item.get('kind', 'window')),
                          bool(item.get('support', True))
                          and bool(item.get('top_visible', True)))
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            records.append(record)
            used.add(identity)
        # Owners may have only UI records; their root rectangle still occludes.
        windows = {}
        for _, owner, monitor, _, owner_rect, z, _, _ in records:
            windows[(owner, monitor)] = (owner, monitor, owner_rect, z)
        self._windows = tuple(windows.values())
        built = []
        drop_surfaces = []
        for identity, owner, monitor, rect, owner_rect, z, kind, support in records:
            if not support:
                continue
            bound = bounds.get(monitor)
            if rect.top < owner_rect.top or rect.top >= owner_rect.bottom:
                continue
            low, high = max(rect.left, owner_rect.left), min(rect.right, owner_rect.right)
            if bound is not None:
                low, high = max(low, bound.left), min(high, bound.right)
            spans = ((low, high),) if high > low else ()
            if bound is not None and not bound.top <= rect.top < bound.bottom:
                spans = ()
            for other, screen, obstacle, front in self._windows:
                if (screen == monitor and other != owner and front < z
                        and obstacle.top <= rect.top < obstacle.bottom):
                    spans = _subtract(spans, obstacle.left, obstacle.right)
            surface = Surface(identity, owner, monitor, rect, owner_rect, z, kind, spans)
            # Keep a visible object's intent even when its top is blocked. A
            # failed manual drop must not silently select its enclosing pane.
            drop_surfaces.append(surface)
            if spans:
                built.append(surface)
        self.surfaces = tuple(sorted(built, key=lambda s: (s.z, s.y, s.id)))
        self._drop_surfaces = tuple(drop_surfaces)
        self._by_id = {surface.id: surface for surface in self.surfaces}
        self._bounds = bounds
        self.observed_at = float(now)
        self.version += 1
        for actor in tuple(self._reservations):
            if self.reservation(actor) is None:
                self.release(actor)
        # Different moving owners can bring previously separate seats together.
        # Keep one deterministic reservation instead of overlapping actors.
        for actor in tuple(self._reservations):
            place = self.reservation(actor)
            if place is not None and not self.available(
                    place.surface_id, place.x, place.halfwidth, actor,
                    contact_halfwidth=place.contact_halfwidth, above=place.above, below=place.below):
                self.release(actor)

    def expire(self, now):
        """Invalidate a stalled provider without retaining phantom furniture."""
        if self.observed_at is not None and now - self.observed_at > self.ttl:
            self.surfaces = ()
            self._drop_surfaces = ()
            self._by_id.clear()
            self._windows = ()
            self._reservations.clear()
            self.observed_at = None
            self.version += 1
            return True
        return False

    def get(self, identity):
        return self._by_id.get(identity)


    def forget_visual(self, identity):
        """Revoke a transient pixel support synchronously with its provider."""
        matches = [surface for surface in self._drop_surfaces
                   if surface.id == identity and surface.kind == 'visual_edge']
        if not matches:
            return
        self.surfaces = tuple(surface for surface in self.surfaces if surface.id != identity)
        self._drop_surfaces = tuple(surface for surface in self._drop_surfaces if surface.id != identity)
        self._by_id.pop(identity, None)
        for actor, reservation in tuple(self._reservations.items()):
            if reservation.surface_id == identity:
                self.release(actor)
        self.version += 1

    def owner_at(self, point, monitor):
        """Front native owner under a pointer, including non-support windows."""
        try:
            x, y = point
            if not all(math.isfinite(v) for v in (x, y)):
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        bound = self._bounds.get(monitor)
        if bound is not None and not (bound.left <= x < bound.right
                                      and bound.top <= y < bound.bottom):
            return None
        hits = (item for item in self._windows
                if item[1] == monitor and item[2].left <= x < item[2].right
                and item[2].top <= y < item[2].bottom)
        front = min(hits, key=lambda item: (item[3], item[0]), default=None)
        return front[0] if front is not None else None

    def drop_target(self, point, monitor, halfwidth, above, bounds=None, *,
                    contact_halfwidth=None, below=0, actor_id=None, snap=24):
        """Resolve a manual drop near the pointer without reserving or routing.

        Compact controls accept their visible interior or a nearby top edge;
        panels and large controls accept only their top edge. Choose the smallest object expressing
        the user's intent, then validate its complete seated body. A blocked or
        occupied small object never redirects the drop to its parent or to a
        distant seat. Cursor avoidance deliberately does not apply here.
        """
        contact = halfwidth if contact_halfwidth is None else contact_halfwidth
        try:
            px, py = point
            if (not all(math.isfinite(v) for v in (px, py))
                    or not all(math.isfinite(v) and v >= 0
                               for v in (halfwidth, above, contact, below, snap))):
                return None
            bound = _rect(bounds) if bounds is not None else self._bounds.get(monitor)
        except (TypeError, ValueError, OverflowError):
            return None
        monitor_bound = self._bounds.get(monitor)
        if monitor_bound is not None and not (monitor_bound.left <= px < monitor_bound.right
                                              and monitor_bound.top <= py < monitor_bound.bottom):
            return None
        if bound is not None and monitor_bound is not None:
            # Caller bounds may further restrict the scene, never extend the
            # physical monitor to let a head or dangling leg cross its edge.
            left, top = max(bound.left, monitor_bound.left), max(bound.top, monitor_bound.top)
            right, bottom = min(bound.right, monitor_bound.right), min(bound.bottom, monitor_bound.bottom)
            if left >= right or top >= bottom:
                return None
            bound = Rect(left, top, right, bottom)
        front = self.owner_at(point, monitor)
        front_z = next((z for owner, screen, _, z in self._windows
                        if owner == front and screen == monitor), None)
        intents = []
        for surface in self._drop_surfaces:
            if surface.monitor != monitor:
                continue
            # A candidate may be just above its owner (top-edge snap), but it
            # cannot belong to a window behind the opaque owner at the cursor.
            if (front is not None and surface.owner != front
                    and surface.z >= front_z):
                continue
            rect, owner = surface.rect, surface.owner_rect
            inside = (max(rect.left, owner.left) <= px < min(rect.right, owner.right)
                      and max(rect.top, owner.top) <= py < min(rect.bottom, owner.bottom))
            edge_distance = math.hypot(max(rect.left - px, px - rect.right, 0),
                                       py - rect.top)
            control = surface.kind not in ('window', 'dialog')
            # A folder's icon/text rectangle is a useful drop target. A tall
            # pane or list root is only a ledge near its top, not a shortcut
            # that moves a character hundreds of pixels from the pointer.
            interior = control and surface.kind not in ('pane', 'visual_edge') and rect.height <= 128 and inside
            if not (interior or edge_distance <= snap):
                continue
            area = rect.width * rect.height
            key = (0 if interior else 1, area if interior else edge_distance,
                   surface.z, 0 if control else 1, area, surface.id)
            intents.append((key, surface))
        if not intents:
            return None
        surface = min(intents, key=lambda item: item[0])[1]
        if self.get(surface.id) is None:
            return None

        # A nearest feasible 1-D contact is either the cursor clamped to a
        # support interval or the boundary of a forbidden body interval.
        boundaries = []
        top, bottom = surface.y - above, surface.y + below
        for obstacle in self._obstacles(surface):
            if obstacle.top < bottom and obstacle.bottom > top:
                boundaries.extend((obstacle.left - halfwidth, obstacle.right + halfwidth))
        for actor in self._reservations:
            other = self.reservation(actor)
            other_surface = self.get(other.surface_id) if other is not None else None
            if actor == actor_id or other_surface is None or other_surface.monitor != monitor:
                continue
            if top < other.y + other.below + 8 and other.y - other.above < bottom + 8:
                width = other.halfwidth + halfwidth + 8
                boundaries.extend((other.x - width, other.x + width))
        positions = set()
        for a, b in surface.spans:
            left, right = a + contact, b - contact
            if bound is not None:
                left = max(left, bound.left + halfwidth)
                right = min(right, bound.right - halfwidth)
            if left <= right:
                positions.add(max(left, min(right, px)))
                positions.update(x for x in boundaries if left <= x <= right)
        for x in sorted(positions, key=lambda value: (abs(value - px), value)):
            if (abs(x - px) <= snap
                    and self.clearance(surface.id, x, halfwidth, above, bound,
                                       contact_halfwidth=contact, below=below)
                    and self.available(surface.id, x, halfwidth, actor_id,
                                       contact_halfwidth=contact, above=above, below=below)):
                return surface, x
        return None

    def owner_clearance(self, owner, monitor, body, bounds=None, actor_id=None):
        """Validate an existing transient contact without publishing stale art.

        Only a currently observed owner can keep an awaiting character. Other
        owners in front and current reservations still block its complete body.
        """
        body = _rect(body)
        current = next((item for item in self._windows
                        if item[0] == owner and item[1] == monitor), None)
        if current is None:
            return False
        bound = _rect(bounds) if bounds is not None else self._bounds.get(monitor)
        if bound is not None and (body.left < bound.left or body.right > bound.right
                                  or body.top < bound.top or body.bottom > bound.bottom):
            return False
        if any(screen == monitor and other != owner and z < current[3]
               and _overlap(body, rect) for other, screen, rect, z in self._windows):
            return False
        for actor in self._reservations:
            reservation = self.reservation(actor)
            surface = self.get(reservation.surface_id) if reservation is not None else None
            if actor == actor_id or surface is None or surface.monitor != monitor:
                continue
            occupied = Rect(reservation.x - reservation.halfwidth,
                            reservation.y - reservation.above,
                            reservation.x + reservation.halfwidth,
                            reservation.y + reservation.below)
            if _overlap(body, occupied):
                return False
        return True

    def _obstacles(self, surface):
        return (rect for owner, monitor, rect, z in self._windows
                if monitor == surface.monitor and owner != surface.owner
                and z < surface.z)

    def clearance(self, surface_id, x, halfwidth, height, bounds=None,
                  contact_halfwidth=None, below=0):
        surface = self.get(surface_id)
        contact = halfwidth if contact_halfwidth is None else contact_halfwidth
        if (surface is None or not surface.supports(x, contact)
                or not math.isfinite(halfwidth) or halfwidth < 0
                or not math.isfinite(height) or height < 0
                or not math.isfinite(below) or below < 0):
            return False
        body = Rect(x - halfwidth, surface.y - height, x + halfwidth, surface.y + below)
        bound = _rect(bounds) if bounds is not None else self._bounds.get(surface.monitor)
        if bound is not None and (body.left < bound.left or body.right > bound.right
                                  or body.top < bound.top or body.bottom > bound.bottom):
            return False
        return not any(_overlap(body, obstacle) for obstacle in self._obstacles(surface))

    def path_clearance(self, surface_id, previous_xy, target_xy, halfwidth,
                       height, bounds=None):
        """Check a swept body envelope against current frontmost windows.

        Contact points along a climb need not themselves lie on a support.
        The owner is the climbable backplane; higher unrelated windows block
        passage. A diagonal sweep uses a conservative bounding envelope.
        """
        surface = self.get(surface_id)
        x0, y0 = previous_xy
        x1, y1 = target_xy
        if (surface is None
                or not all(math.isfinite(v) for v in (x0, y0, x1, y1, halfwidth, height))
                or halfwidth < 0 or height < 0):
            return False
        envelope = Rect(min(x0, x1) - halfwidth, min(y0, y1) - height,
                        max(x0, x1) + halfwidth, max(y0, y1))
        bound = _rect(bounds) if bounds is not None else self._bounds.get(surface.monitor)
        if bound is not None and (envelope.left < bound.left or envelope.right > bound.right
                                  or envelope.top < bound.top or envelope.bottom > bound.bottom):
            return False
        return not any(_overlap(envelope, obstacle) for obstacle in self._obstacles(surface))

    def candidates(self, monitor, min_width=0, headroom=0, bounds=None):
        """Supports with at least one free, sufficiently wide body location."""
        result = []
        for surface in self.surfaces:
            if surface.monitor != monitor or surface.kind == 'visual_edge':
                continue
            spans = self._body_spans(surface, headroom, bounds)
            if any(b - a >= min_width for a, b in spans):
                result.append(surface)
        return tuple(result)

    def seat_positions(self, surface_id, halfwidth, above, bounds=None, *,
                       contact_halfwidth=None, below=0, actor_id=None,
                       cursor=None, cursor_gap=130):
        """Return up to 48 deterministic, free seated contact X positions.

        The small contact must fit the support, while the complete body must
        fit the monitor and avoid front windows, including dangling legs.
        Reservations use the same 8 px gap as ``available``. Cursor comfort
        conservatively requires at least ``cursor_gap`` from every point of
        the body rectangle, which also protects the contact point. Centers of
        free ranges nearest the support's center precede inset and exact edges.
        This only describes geometry; it does not reserve, route or pick a visit.
        """
        surface = self.get(surface_id)
        contact = halfwidth if contact_halfwidth is None else contact_halfwidth
        try:
            values = halfwidth, above, contact, below, cursor_gap
            if surface is None or not all(math.isfinite(v) and v >= 0 for v in values):
                return ()
            bound = _rect(bounds) if bounds is not None else self._bounds.get(surface.monitor)
            if cursor is not None:
                cursor_x, cursor_y = cursor
                if not all(math.isfinite(v) for v in (cursor_x, cursor_y)):
                    return ()
        except (TypeError, ValueError, OverflowError):
            return ()
        top, bottom = surface.y - above, surface.y + below
        if bound is not None and (top < bound.top or bottom > bound.bottom):
            return ()
        ranges = []
        for a, b in surface.spans:
            left, right = a + contact, b - contact
            if bound is not None:
                left, right = max(left, bound.left + halfwidth), min(right, bound.right - halfwidth)
            if left <= right:
                ranges.append((left, right))

        def exclude(left, right):
            # Collision checks are strict: touching a forbidden interval's
            # boundary is legal, including an exactly fitting singleton seat.
            nonlocal ranges
            pieces = []
            for a, b in ranges:
                if right <= a or left >= b:
                    pieces.append((a, b))
                    continue
                if a <= left <= b:
                    pieces.append((a, left))
                if a <= right <= b:
                    pieces.append((right, b))
            ranges = pieces

        for obstacle in self._obstacles(surface):
            if obstacle.top < bottom and obstacle.bottom > top:
                exclude(obstacle.left - halfwidth, obstacle.right + halfwidth)
        for actor in self._reservations:
            other = self.reservation(actor)
            other_surface = self.get(other.surface_id) if other is not None else None
            if actor == actor_id or other_surface is None or other_surface.monitor != surface.monitor:
                continue
            if top < other.y + other.below + 8 and other.y - other.above < bottom + 8:
                width = other.halfwidth + halfwidth + 8
                exclude(other.x - width, other.x + width)
        if cursor is not None and cursor_gap > 0:
            vertical = max(top - cursor_y, cursor_y - bottom, 0)
            if vertical < cursor_gap:
                width = halfwidth + cursor_gap * math.sqrt(1 - (vertical / cursor_gap) ** 2)
                exclude(cursor_x - width, cursor_x + width)
        center = surface.left / 2 + surface.right / 2
        ranges.sort(key=lambda pair: (abs(pair[0] / 2 + pair[1] / 2 - center), pair[0]))
        candidates = [a / 2 + b / 2 for a, b in ranges]
        for a, b in ranges:
            margin = min(16, (b - a) / 2)
            candidates.extend((a + margin, b - margin, a, b))
        result = []
        for x in candidates:
            if (x not in result and math.isfinite(x)
                    and (cursor is None or cursor_gap == 0
                         or math.hypot(max(abs(x - cursor_x) - halfwidth, 0), vertical) >= cursor_gap)
                    and self.clearance(surface_id, x, halfwidth, above, bound,
                                       contact_halfwidth=contact, below=below)
                    and self.available(surface_id, x, halfwidth, actor_id,
                                       contact_halfwidth=contact, above=above, below=below)):
                result.append(x)
                if len(result) == 48:
                    break
        return tuple(result)

    def _body_spans(self, surface, height, bounds=None):
        spans = surface.spans
        bound = _rect(bounds) if bounds is not None else self._bounds.get(surface.monitor)
        if bound is not None and (surface.y - height < bound.top or surface.y > bound.bottom):
            return ()
        for obstacle in self._obstacles(surface):
            if obstacle.top < surface.y and obstacle.bottom > surface.y - height:
                spans = _subtract(spans, obstacle.left, obstacle.right)
        return spans

    def landing(self, previous_xy, current_xy, halfwidth, monitor, ignore_ids=()):
        """Earliest one-way contact using swept X at the time of impact."""
        x0, y0 = previous_xy
        x1, y1 = current_xy
        if (not all(math.isfinite(v) for v in (x0, y0, x1, y1, halfwidth))
                or y1 <= y0 or halfwidth < 0):
            return None
        ignored = set(ignore_ids)
        hits = []
        for surface in self.surfaces:
            if surface.monitor != monitor or surface.id in ignored or surface.kind == 'visual_edge':
                continue
            if y0 <= surface.y <= y1:
                t = (surface.y - y0) / (y1 - y0)
                x = x0 + (x1 - x0) * t
                if surface.supports(x, halfwidth):
                    hits.append(Landing(surface, x, surface.y, t))
        return min(hits, key=lambda hit: (hit.t, hit.surface.z, hit.surface.id), default=None)

    def reservation(self, actor_id):
        old = self._reservations.get(actor_id)
        surface = self.get(old.surface_id) if old is not None else None
        if surface is None or surface.owner != old.owner:
            return None
        x = surface.owner_rect.left + old.local_x
        contact = old.halfwidth if old.contact_halfwidth is None else old.contact_halfwidth
        bound = self._bounds.get(surface.monitor)
        if (not surface.supports(x, contact)
                or bound is not None and (x - old.halfwidth < bound.left
                                          or x + old.halfwidth > bound.right)):
            return None
        return Reservation(old.actor_id, old.surface_id, old.owner, old.local_x,
                           old.halfwidth, x, surface.y, old.contact_halfwidth, old.above, old.below)

    def available(self, surface_id, x, halfwidth, actor_id=None, gap=8,
                  contact_halfwidth=None, above=None, below=None):
        surface = self.get(surface_id)
        contact = halfwidth if contact_halfwidth is None else contact_halfwidth
        above = halfwidth if above is None else above
        below = halfwidth if below is None else below
        if (surface is None or not surface.supports(x, contact)
                or not all(math.isfinite(value) for value in (halfwidth, above, below, gap))
                or min(halfwidth, above, below, gap) < 0):
            return False
        bound = self._bounds.get(surface.monitor)
        if bound is not None and (x - halfwidth < bound.left or x + halfwidth > bound.right):
            return False
        for actor in self._reservations:
            if actor == actor_id:
                continue
            other = self.reservation(actor)
            other_surface = self.get(other.surface_id) if other is not None else None
            if other_surface is None or other_surface.monitor != surface.monitor:
                continue
            if (surface.y - above < other.y + other.below + gap
                    and other.y - other.above < surface.y + below + gap
                    and abs(other.x - x) < other.halfwidth + halfwidth + gap):
                return False
        return True

    def reserve(self, actor_id, surface_id, x, halfwidth, contact_halfwidth=None,
                above=None, below=None):
        above = halfwidth if above is None else above
        below = halfwidth if below is None else below
        if not self.available(surface_id, x, halfwidth, actor_id,
                              contact_halfwidth=contact_halfwidth, above=above, below=below):
            return False
        surface = self.get(surface_id)
        self._reservations[actor_id] = Reservation(
            actor_id, surface_id, surface.owner, x - surface.owner_rect.left,
            halfwidth, x, surface.y, contact_halfwidth, above, below)
        return True

    def release(self, actor_id):
        self._reservations.pop(actor_id, None)

    def route(self, surface_id, start_xy, halfwidth, height, bounds, target_x=None,
              contact_halfwidth=None):
        """Walk to the owner's wall, climb, then cross its UI backplane.

        Window faces are climbable in the desktop's 2.5D world. The final leg
        to an interior control is climbing, not unsupported walking. A window
        filling the monitor offers its face directly above the floor.
        """
        surface = self.get(surface_id)
        contact = halfwidth if contact_halfwidth is None else contact_halfwidth
        if (surface is None or not all(math.isfinite(v) for v in (halfwidth, height, contact))
                or halfwidth <= 0 or height <= 0 or contact < 0):
            return None
        bounds = _rect(bounds)
        start_x, start_y = start_xy
        if abs(start_y - bounds.bottom) > 1 or not bounds.left + halfwidth <= start_x <= bounds.right - halfwidth:
            return None
        options = []
        for a, b in self._body_spans(surface, height, bounds):
            if b - a < 2 * contact:
                continue
            seat = max(a + contact, min(b - contact,
                       (a + b) / 2 if target_x is None else target_x))
            if target_x is not None and abs(seat - target_x) > 0.01:
                continue
            if not self.clearance(surface_id, seat, halfwidth, height, bounds,
                                  contact_halfwidth=contact):
                continue
            entries = [('left', surface.owner_rect.left),
                       ('right', surface.owner_rect.right)]
            if ((surface.kind not in ('window', 'dialog') or abs(surface.y - bounds.bottom) < 1)
                    and surface.owner_rect.left <= bounds.left
                    and surface.owner_rect.right >= bounds.right
                    and surface.owner_rect.bottom >= bounds.bottom):
                entries.append(('face', seat))
            for side, wall in entries:
                outside = wall - halfwidth if side == 'left' else wall + halfwidth
                if side == 'face':
                    outside = wall
                if not bounds.left + halfwidth <= outside <= bounds.right - halfwidth:
                    continue
                connected = (a <= surface.owner_rect.left if side == 'left'
                             else b >= surface.owner_rect.right)
                # Sweep complete body envelopes, including overhead obstacles.
                envelopes = (
                    Rect(min(start_x, outside) - halfwidth, bounds.bottom - height,
                         max(start_x, outside) + halfwidth, bounds.bottom),
                    Rect(outside - halfwidth, surface.y - height,
                         outside + halfwidth, bounds.bottom),
                    Rect(min(outside, seat) - halfwidth, surface.y - height,
                         max(outside, seat) + halfwidth, surface.y),
                )
                if any(_overlap(path, obstacle) for path in envelopes
                       for obstacle in self._obstacles(surface)):
                    continue
                points = (('walk', outside, bounds.bottom),
                          ('climb', outside, surface.y),
                          ('walk' if connected and side != 'face'
                           and surface.supports(seat, halfwidth) else 'climb',
                           seat, surface.y))
                length = abs(start_x - outside) + bounds.bottom - surface.y + abs(seat - outside)
                options.append((length, Route(points, side, seat)))
        return min(options, key=lambda item: item[0])[1] if options else None
