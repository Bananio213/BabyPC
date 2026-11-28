"""Continuous broom articulation, with a single body and a simulation clock.

The original animation player still owns clip events and scene completion. This
renderer only replaces the displayed sweeping pose when registered body/arm
layers are available. It never blends two faces or advances time from a redraw.
"""

from collections import OrderedDict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainter, QPixmap

from app.companion import Companion
from app.characters import CharacterLoader


def is_sweeping(name):
    return name.startswith("girl.broom_swing_")


def uses_sweep_rig(name):
    return is_sweeping(name) or name in (
        "girl.receive_broom", "girl.broom_idle", "girl.broom_ready", "girl.broom_victory",
    )


def remaining_sweep(scene):
    """Time left in this contiguous stroke block, owned by the scene director."""
    if not scene:
        return None
    age = scene.get("age", 0)
    if "phases" in scene:
        boundary, sweeping = 0.0, False
        for name, duration in scene["phases"]:
            if boundary > age and sweeping and not is_sweeping(name):
                return max(0, boundary - age)
            boundary += duration
            if age < boundary:
                sweeping = is_sweeping(name)
        if sweeping:
            return max(0, boundary - age)
    if scene.get("name") == "guards" and "duration" in scene:
        return max(0, scene["duration"] - age)
    return None


@dataclass
class SweepClock:
    started_at: float | None = None
    age: float = 0.0
    facing: int = 1
    remaining: float | None = None
    in_family: bool = False

    def sample(self, elapsed, animation, facing, remaining=None):
        """Sample a monotonic simulation timestamp, preserving phase across clips."""
        if self.started_at is not None and elapsed < self.started_at:
            self.started_at, self.in_family = None, False
        if not uses_sweep_rig(animation):
            self.in_family = False
        elif not self.in_family:
            self.in_family, self.facing = True, -1 if facing < 0 else 1
        self.remaining = remaining
        if not is_sweeping(animation):
            self.started_at, self.age = None, 0.0
            return
        if self.started_at is None:
            self.started_at = elapsed
        self.age = max(0.0, elapsed - self.started_at)


def sweep_angle(age, period=1.4, amplitude=16, remaining=None):
    """One fluid stroke and return; zero entry velocity and no phase-end jump."""
    if not math.isfinite(period) or period <= 0:
        raise ValueError("The sweep period must be positive and finite")
    age = max(0, age)
    entry = min(1, age / .22)
    entry = entry * entry * (3 - 2 * entry)
    settling = 1
    if remaining is not None:
        settling = max(0, min(1, remaining / .3))
        settling = settling * settling * (3 - 2 * settling)
    return amplitude * math.sin(math.tau * age / period) * entry * settling


class SweepRenderer:
    """Draw the planted body once, moving only the hand, forearm and broom."""

    def __init__(self, body, arm, pivot, *, anchor=None, period=1.4, amplitude=16,
                 order=None, front=None):
        if body.isNull() or arm.isNull() or body.size() != arm.size():
            raise ValueError("Sweep layers must be nonempty and share a canvas")
        if front is not None and (front.isNull() or front.size() != body.size()):
            raise ValueError("The front layer must share the sweep canvas")
        self.body, self.arm, self.front = body, arm, front
        self.pivot = QPointF(*pivot)
        self.anchor = anchor or (body.width() / 2, body.height())
        self.period, self.amplitude = period, amplitude
        if order is None:
            order = ("body", "arms", "front") if front is not None else ("body", "arms")
        expected = {"body", "arms", "front"} if front is not None else {"body", "arms"}
        if set(order) != expected or len(order) != len(expected):
            raise ValueError("Sweep order must include the supplied layers exactly once")
        if front is not None and order[-1] != "front":
            raise ValueError("The face/hair occlusion layer must be drawn last")
        self.order = tuple(order)
        self.cache = OrderedDict()

    def pixmap(self, age, *, scale=1, facing=1, remaining=None):
        # Angle quantization bounds memory independently of scene length. At the
        # shipped size its maximum positional quantization is below half a pixel.
        angle = round(sweep_angle(age, self.period, self.amplitude, remaining) * 4) / 4
        key = (angle, scale, -1 if facing < 0 else 1)
        if key not in self.cache:
            result = QPixmap(round(self.body.width() * scale),
                             round(self.body.height() * scale))
            result.fill(Qt.GlobalColor.transparent)
            painter = QPainter(result)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.scale(scale, scale)
            if facing < 0:
                painter.translate(self.body.width(), 0)
                painter.scale(-1, 1)
            for layer in self.order:
                painter.save()
                if layer == "arms":
                    painter.translate(self.pivot)
                    painter.rotate(angle)
                    painter.translate(-self.pivot)
                    painter.drawPixmap(0, 0, self.arm)
                elif layer == "body":
                    painter.drawPixmap(0, 0, self.body)
                else:
                    painter.drawPixmap(0, 0, self.front)
                painter.restore()
            painter.end()
            self.cache[key] = result
            while len(self.cache) > 96:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        return self.cache[key]


def _load_renderer(loader):
    if hasattr(loader, "_sweep_renderer"):
        return loader._sweep_renderer
    internal = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1] / "_internal"))
    manifest = internal / "data" / "sweep_rig.json"
    loader._sweep_renderer = None
    if not manifest.exists():
        return None
    profiles = json.loads(manifest.read_text(encoding="utf-8"))
    profile = profiles.get(loader.character)
    if not profile:
        return None
    loader._sweep_renderer = SweepRenderer(
        QPixmap(str(internal / profile["body"])),
        QPixmap(str(internal / profile["arms"])),
        profile["pivot"], anchor=profile["anchor"],
        period=profile.get("period", 1.4), amplitude=profile.get("amplitude", 16),
        order=profile.get("order"),
        front=QPixmap(str(internal / profile["front"])) if "front" in profile else None,
    )
    return loader._sweep_renderer


def install():
    """Install once; the clock is sampled after an actual simulation tick."""
    if getattr(Companion, "_animation_continuity_installed", False):
        return
    original_tick, original_render, original_close = Companion.tick, Companion.render, Companion.close
    original_frame = CharacterLoader.frame
    original_atlas = CharacterLoader._atlas

    def atlas(self, name):
        cached = name in self._atlases
        pixmap = original_atlas(self, name)
        if not cached and name == "assets/version2/normalized/girl_get_up_000.png":
            # The source pose includes a detached dark dizziness mark above
            # the head. Exclude only that mark before native mirroring/scaling.
            pixmap = QPixmap(pixmap)
            painter = QPainter(pixmap)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(70, 88, 21, 17, Qt.GlobalColor.transparent)
            painter.fillRect(77, 105, 7, 2, Qt.GlobalColor.transparent)
            painter.end()
            self._atlases[name] = pixmap
        return pixmap

    def tick(self, dt, cursor):
        original_tick(self, dt, cursor)
        if self.controller.paused or not self.controller.visible:
            return
        if not hasattr(self, "_sweep_clock"):
            self._sweep_clock = SweepClock()
        sim = self.simulation
        self._sweep_clock.sample(sim.elapsed, sim.girl.animation, sim.girl.facing,
                                 remaining_sweep(sim.scene))

    def render(self, dt):
        # Publish a frozen sample for all calls made by original/reaction render.
        # Wardrobe wrappers can restyle the final composited frame afterwards.
        self.loader._sweep_clock = getattr(self, "_sweep_clock", None)
        original_render(self, dt)

    def frame(self, name, index=0, scale=1, facing=1):
        clock = getattr(self, "_sweep_clock", None)
        if uses_sweep_rig(name) and clock is not None:
            renderer = _load_renderer(self)
            if renderer is not None:
                return renderer.pixmap(clock.age, scale=scale, facing=facing,
                                       remaining=clock.remaining if is_sweeping(name) else 0)
        return original_frame(self, name, index, scale, facing)

    def close(self):
        renderer = getattr(self.loader, "_sweep_renderer", None)
        if renderer is not None:
            renderer.cache.clear()
        original_close(self)

    Companion.tick, Companion.render, Companion.close = tick, render, close
    CharacterLoader.frame = frame
    CharacterLoader._atlas = atlas
    Companion._animation_continuity_installed = True
