"""Character-owned contacts that survive fresh layout and short UIA refreshes.

This module never scans the desktop or drives animation. ``resolve`` uses only
the public ScreenWorld API; the runtime checks current occlusion before using
a ``wait`` contact, because that contact is deliberately not published as a
surface for other characters.
"""

from dataclasses import dataclass
import math

from app.monitor_topology import Rect


GRACE_SECONDS = 0.5


@dataclass(frozen=True)
class AttachmentResult:
    state: str
    x: float
    y: float
    surface_id: str


@dataclass
class Attachment:
    owner: str
    surface_id: str
    monitor: str
    owner_local_x: float
    fraction: float
    owner_rect: Rect
    last_x: float
    last_y: float
    wait_since: float | None = None

    @classmethod
    def capture(cls, surface, x):
        """Capture an already validated contact before the next world refresh."""
        if not math.isfinite(x) or not surface.supports(x):
            raise ValueError('Attachment contact must lie on its surface')
        return cls(surface.owner, surface.id, surface.monitor,
                   x - surface.owner_rect.left,
                   (x - surface.left) / (surface.right - surface.left),
                   surface.owner_rect, float(x), surface.y)

    def resolve(self, world, actor_id, status, now, *, visual_halfwidth,
                above, below, contact_halfwidth, bounds):
        """Return attached/moving/wait/lost and keep only a valid reservation.

        Fresh geometry must retain the exact surface, owner and monitor IDs.
        Windows/dialogs retain owner-local X; controls retain element-relative
        X so a relayout does not attach to a different button. An invalid seat
        is reseated on the same surface, including its current reservations.

        Absent geometry can wait only on explicit provider ``pending`` status
        for a live matching owner. The first wait and the provider deadline
        independently cap grace at half a real monotonic second. ``lost``
        status (close, hide, complete absence) invalidates even cached geometry.
        """
        def lost():
            world.release(actor_id)
            return AttachmentResult('lost', self.last_x, self.last_y, self.surface_id)

        try:
            bounds = bounds if isinstance(bounds, Rect) else Rect(*bounds)
            numbers = (now, visual_halfwidth, above, below, contact_halfwidth,
                       bounds.left, bounds.top, bounds.right, bounds.bottom)
            if (not all(math.isfinite(value) for value in numbers)
                    or min(visual_halfwidth, above, below, contact_halfwidth) < 0
                    or bounds.width <= 0 or bounds.height <= 0):
                return lost()
            if status is not None and (
                    status.get('lost', False)
                    or status.get('id') != self.surface_id
                    or status.get('owner') != self.owner
                    or status.get('monitor') != self.monitor):
                return lost()
            surface = world.get(self.surface_id)
            if surface is None:
                return self._wait(world, actor_id, status, now, visual_halfwidth,
                                  above, below, contact_halfwidth, bounds, lost)
            if surface.owner != self.owner or surface.monitor != self.monitor:
                return lost()
            desired = (surface.owner_rect.left + self.owner_local_x
                       if surface.kind in ('window', 'dialog')
                       else surface.left + self.fraction * (surface.right - surface.left))
            for x in _candidate_xs(surface, desired, visual_halfwidth,
                                  contact_halfwidth, bounds):
                if (world.clearance(surface.id, x, visual_halfwidth, above, bounds,
                                    contact_halfwidth=contact_halfwidth, below=below)
                        and world.reserve(actor_id, surface.id, x, visual_halfwidth,
                                          contact_halfwidth=contact_halfwidth, above=above, below=below)):
                    moved = abs(x - self.last_x) > 1e-6 or abs(surface.y - self.last_y) > 1e-6
                    self.owner_local_x = x - surface.owner_rect.left
                    self.fraction = (x - surface.left) / (surface.right - surface.left)
                    self.owner_rect = surface.owner_rect
                    self.last_x, self.last_y = x, surface.y
                    self.wait_since = None
                    return AttachmentResult('moving' if moved else 'attached', x,
                                            surface.y, surface.id)
            return lost()
        except (TypeError, ValueError, OverflowError):
            return lost()

    def _wait(self, world, actor_id, status, now, halfwidth, above, below, contact, bounds, lost):
        # No stale seat is exposed to another actor while its surface is absent.
        world.release(actor_id)
        if status is None or not status.get('pending', False):
            return lost()
        if self.wait_since is None:
            self.wait_since = float(now)
        deadline = status.get('deadline', self.wait_since + GRACE_SECONDS)
        if (not math.isfinite(deadline)
                or now >= min(deadline, self.wait_since + GRACE_SECONDS)):
            return lost()
        rect = status.get('owner_rect')
        rect = rect if isinstance(rect, Rect) else Rect(*rect)
        if (not all(math.isfinite(value) for value in
                    (rect.left, rect.top, rect.right, rect.bottom))
                or rect.width <= 0 or rect.height <= 0):
            return lost()
        x = self.last_x + rect.left - self.owner_rect.left
        y = self.last_y + rect.top - self.owner_rect.top
        if (x - halfwidth < bounds.left or x + halfwidth > bounds.right
                or y - above < bounds.top or y + below > bounds.bottom
                or x - contact < rect.left or x + contact > rect.right
                or not rect.top <= y < rect.bottom):
            return lost()
        self.owner_rect, self.last_x, self.last_y = rect, x, y
        return AttachmentResult('wait', x, y, self.surface_id)


def _candidate_xs(surface, desired, halfwidth, contact, bounds):
    """Nearest valid interval edges, then an outward logical-pixel fallback.

    The ordinary stable contact yields first. A resize/occlusion can require
    searching the remaining same-surface spans: exact edges are retained and
    public clearance/reservation queries resolve obstacles without inspecting
    ScreenWorld internals. Subpixel free slots at visible span ends survive.
    """
    intervals = tuple((max(left + contact, bounds.left + halfwidth),
                       min(right - contact, bounds.right - halfwidth))
                      for left, right in surface.spans)
    intervals = tuple((left, right) for left, right in intervals if left <= right)
    if any(left <= desired <= right for left, right in intervals):
        yield desired
    candidates = set()
    for left, right in intervals:
        candidates.update((left, right, max(left, min(right, desired))))
        # At most the current monitor width is searched, and only if the
        # stable contact failed. No unbounded desktop coordinate traversal.
        low, high = math.ceil(left - desired), math.floor(right - desired)
        candidates.update(desired + offset for offset in range(low, high + 1))
    for x in sorted(candidates, key=lambda value: (abs(value - desired), value)):
        if x != desired:
            yield x
