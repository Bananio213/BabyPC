"""Character-owned edge sitting artwork; never borrows another profile's art.

External packages may add ``screen_poses`` to profile.json, either an inline
manifest or its package-relative JSON filename. Schema matches the builtin
registry: {version: 1, variants: {preset: {canvas, contact, fps, frames}}}.
Frame PNG paths are relative to the package, including for a nested manifest.
Optional ``transitions.enter/exit`` entries have their own canvas, fps, frames
and a ``contacts`` point for every frame. Invalid transitions do not discard a
valid sitting cycle. These clips play once, driven only by the caller's age.
"""

from dataclasses import dataclass, field
import json
import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap, QTransform

from app.asset_loader import resource_path


_ALPHA_OCCUPANCY = bytes([0] * 21 + [1] * 235)


def _alpha_bounds(pixmap):
    """Exact alpha >20 bounds, scanning whole rows in C rather than pixels."""
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    alpha = image.constBits().tobytes()[3::4].translate(_ALPHA_OCCUPANCY)
    width, height, stride = image.width(), image.height(), image.bytesPerLine() // 4
    left, top, right, bottom = width, height, 0, 0
    for y in range(height):
        row = alpha[y * stride:y * stride + width]
        first = row.find(b'\1')
        if first >= 0:
            left, top = min(left, first), min(top, y)
            right, bottom = max(right, row.rfind(b'\1') + 1), y + 1
    return (left, top, right, bottom) if right else None


def _visible_geometry(frames, contacts):
    """Symmetric alpha occupancy relative to each frame's contact point."""
    extent, above, below = 0.0, 0.0, 0.0
    for pixmap, (cx, cy) in zip(frames, contacts):
        bounds = _alpha_bounds(pixmap)
        if bounds is not None:
            left, top, right, bottom = bounds
            extent = max(extent, cx - left, right - cx)
            above, below = max(above, cy - top), max(below, bottom - cy)
    return 2 * extent, above, below


@dataclass
class Transition:
    frames: tuple
    contacts: tuple
    fps: float
    _cache: dict = field(default_factory=dict, repr=False)
    _geometry: tuple | None = field(default=None, repr=False)
    _frame_geometry: dict = field(default_factory=dict, repr=False)

    def _geometry_between(self, start, end):
        extent = above = below = 0.0
        for index in range(start, end + 1):
            if index not in self._frame_geometry:
                self._frame_geometry[index] = _visible_geometry((self.frames[index],), (self.contacts[index],))
            width, frame_above, frame_below = self._frame_geometry[index]
            extent, above, below = max(extent, width), max(above, frame_above), max(below, frame_below)
        return extent, above, below

    @property
    def duration(self):
        return len(self.frames) / self.fps

    @property
    def geometry(self):
        if self._geometry is None:
            self._geometry = self._geometry_between(0, len(self.frames) - 1)
        return self._geometry

    def geometry_for(self, start_age=0.0, end_age=None):
        """Union over a clamped, half-open age range (at least one frame)."""
        start = self._index(start_age)
        if end_age is None:
            end = len(self.frames) - 1
        else:
            end_age = float(end_age)
            if not math.isfinite(end_age) or end_age < float(start_age):
                raise ValueError("Transition range end must be finite and not precede start")
            end = (len(self.frames) - 1 if end_age >= self.duration
                   else max(0, math.ceil(max(0, end_age) * self.fps) - 1))
        end = max(start, end)
        if start == 0 and end == len(self.frames) - 1:
            return self.geometry
        return self._geometry_between(start, end)

    def _index(self, age):
        age = float(age)
        if not math.isfinite(age):
            raise ValueError("Transition age must be finite")
        if age >= self.duration:
            return len(self.frames) - 1
        return min(len(self.frames) - 1, int(max(0, age) * self.fps))

    def frame(self, age, scale=1.0, facing=1):
        scale = float(scale)
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("Positive transition scale must be finite")
        index = self._index(age)
        key = index, round(scale, 6), facing < 0
        if key not in self._cache:
            pixmap = self.frames[index]
            if scale != 1:
                pixmap = pixmap.scaled(max(1, round(pixmap.width() * scale)),
                                       max(1, round(pixmap.height() * scale)),
                                       Qt.AspectRatioMode.IgnoreAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            if facing < 0:
                pixmap = pixmap.transformed(QTransform().scale(-1, 1))
            self._cache[key] = pixmap
            if len(self._cache) > 64:
                self._cache.pop(next(iter(self._cache)))
        return self._cache[key]

    def contact(self, age, scale=1.0, facing=1):
        index = self._index(age)
        pixmap = self.frame(age, scale, facing)
        source = self.frames[index]
        x, y = self.contacts[index]
        x, y = x * pixmap.width() / source.width(), y * pixmap.height() / source.height()
        return (pixmap.width() - x if facing < 0 else x), y


@dataclass
class PoseSet:
    frames: tuple
    pelvis: tuple
    fps: float = 6.0
    _cache: dict = field(default_factory=dict, repr=False)
    _geometry: tuple | None = field(default=None, repr=False)
    transitions: dict = field(default_factory=dict)
    _frame_geometry: dict = field(default_factory=dict, repr=False)

    def frame_geometry(self, age):
        """Current cycle frame's visible bounds relative to its contact."""
        age = float(age)
        if not math.isfinite(age):
            raise ValueError("Pose age must be finite")
        index = int(max(0, age) * self.fps) % len(self.frames)
        if index not in self._frame_geometry:
            self._frame_geometry[index] = _visible_geometry((self.frames[index],), (self.pelvis,))
        return self._frame_geometry[index]

    def has_transition(self, kind):
        return kind in self.transitions

    def transition_duration(self, kind):
        clip = self.transitions.get(kind)
        return clip.duration if clip else 0.0

    def transition_frame(self, kind, age, scale=1.0, facing=1):
        clip = self.transitions.get(kind)
        return clip.frame(age, scale, facing) if clip else None

    def transition_contact(self, kind, age, scale=1.0, facing=1):
        clip = self.transitions.get(kind)
        return clip.contact(age, scale, facing) if clip else None

    def transition_geometry(self, kind, start_age=0.0, end_age=None):
        clip = self.transitions.get(kind)
        return clip.geometry_for(start_age, end_age) if clip else None

    @property
    def geometry(self):
        """Visible union (width, height above pelvis, height below pelvis)."""
        if self._geometry is None:
            left, top, right, bottom = self.frames[0].width(), self.frames[0].height(), 0, 0
            for pixmap in self.frames:
                bounds = _alpha_bounds(pixmap)
                if bounds is not None:
                    left, top = min(left, bounds[0]), min(top, bounds[1])
                    right, bottom = max(right, bounds[2]), max(bottom, bounds[3])
            # Symmetric occupancy around the pelvis also covers mirrored frames.
            width = 2 * max(self.pelvis[0] - left, right - self.pelvis[0])
            self._geometry = width, self.pelvis[1] - top, bottom - self.pelvis[1]
        return self._geometry

    def frame(self, age, scale=1.0, facing=1):
        age = float(age)
        scale = float(scale)
        if not math.isfinite(age) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("Pose age and positive scale must be finite")
        index = int(max(0, age) * self.fps) % len(self.frames)
        key = index, round(scale, 6), facing < 0
        if key not in self._cache:
            pixmap = self.frames[index]
            if scale != 1:
                pixmap = pixmap.scaled(max(1, round(pixmap.width() * scale)),
                                       max(1, round(pixmap.height() * scale)),
                                       Qt.AspectRatioMode.IgnoreAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            if facing < 0:
                pixmap = pixmap.transformed(QTransform().scale(-1, 1))
            self._cache[key] = pixmap
            if len(self._cache) > 64:
                self._cache.pop(next(iter(self._cache)))
        return self._cache[key]

    def contact(self, age=0.0, scale=1.0, facing=1):
        """Pelvis point in the returned frame, including rounding and mirroring."""
        pixmap = self.frame(age, scale, facing)
        sx, sy = pixmap.width() / self.frames[0].width(), pixmap.height() / self.frames[0].height()
        x, y = self.pelvis[0] * sx, self.pelvis[1] * sy
        return (pixmap.width() - x if facing < 0 else x), y


def _safe_path(root, value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("Expected a relative resource path")
    relative = Path(value)
    result = (root / relative).resolve()
    if relative.is_absolute() or not result.is_relative_to(root.resolve()):
        raise ValueError("Pose resource escapes its package")
    return result


def _definition(loader):
    identity = getattr(loader, "character", None)
    preset = getattr(loader, "preset", "default")
    if identity in ("classic", "version2"):
        root = Path(resource_path(".")).resolve()
        registry = json.loads((root / "data/screen_poses.json").read_text(encoding="utf-8"))
        entry = registry.get("profiles", {}).get(identity, {}).get("variants", {}).get(preset)
        return root, entry
    # Resolve from the model's own animation manifest. No builtin registry read.
    manifest = Path(loader.manifest_path).resolve()
    package = manifest.parent
    for candidate in (manifest.parent, *manifest.parents):
        if (candidate / "profile.json").is_file():
            package = candidate
            break
    profile = json.loads((package / "profile.json").read_text(encoding="utf-8"))
    if profile.get("id") != identity:
        raise ValueError("Pose package identity mismatch")
    data = profile.get("screen_poses", {})
    if isinstance(data, str):
        data = json.loads(_safe_path(package, data).read_text(encoding="utf-8"))
    return package, data.get("variants", {}).get(preset) if isinstance(data, dict) else None


def _load_transition(root, definition):
    """Validate one independent, optional authored transition."""
    if not isinstance(definition, dict):
        raise ValueError("Transition must be a manifest entry")
    canvas, contacts = definition["canvas"], definition["contacts"]
    fps, paths = float(definition["fps"]), definition["frames"]
    if (not isinstance(canvas, list) or len(canvas) != 2 or
            any(type(v) is not int or not 1 <= v <= 1024 for v in canvas) or
            not math.isfinite(fps) or not 0 < fps <= 60 or
            not isinstance(paths, list) or not 2 <= len(paths) <= 60 or
            not isinstance(contacts, list) or len(contacts) != len(paths)):
        raise ValueError("Invalid transition geometry or timing")
    for contact in contacts:
        if (not isinstance(contact, list) or len(contact) != 2 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in contact) or
                not all(0 <= contact[i] <= canvas[i] for i in (0, 1))):
            raise ValueError("Invalid transition contact")
    frames = []
    for path in paths:
        source = _safe_path(root, path)
        if source.suffix.lower() != ".png":
            raise ValueError("Transition artwork must be PNG")
        pixmap = QPixmap(str(source))
        if pixmap.isNull() or [pixmap.width(), pixmap.height()] != canvas or not pixmap.hasAlphaChannel():
            raise ValueError("Invalid transition frame image")
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = image.constBits().tobytes()
        if not any(value > 20 for value in pixels[3::4]):
            raise ValueError("Empty transition frame image")
        frames.append(pixmap)
    return Transition(tuple(frames), tuple(tuple(point) for point in contacts), fps)


def poses_for(loader):
    """Return this exact character/costume's edge pose, or None if unavailable."""
    identity = getattr(loader, "character", None), getattr(loader, "preset", "default")
    cached = getattr(loader, "_screen_poses_cache", None)
    if cached is not None and cached[0] == identity:
        return cached[1]
    result = None
    try:
        root, entry = _definition(loader)
        if not isinstance(entry, dict):
            raise ValueError("No edge pose for this costume")
        canvas, contact = entry["canvas"], entry["contact"]
        fps, paths = float(entry["fps"]), entry["frames"]
        if (not isinstance(canvas, list) or len(canvas) != 2 or
                any(type(v) is not int or not 1 <= v <= 1024 for v in canvas) or
                not isinstance(contact, list) or len(contact) != 2 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in contact) or
                not all(0 <= contact[i] <= canvas[i] for i in (0, 1)) or
                not math.isfinite(fps) or not 0 < fps <= 60 or
                not isinstance(paths, list) or not 2 <= len(paths) <= 60):
            raise ValueError("Invalid edge animation geometry or timing")
        frames = []
        for path in paths:
            source = _safe_path(root, path)
            if source.suffix.lower() != ".png":
                raise ValueError("Edge artwork must be PNG")
            pixmap = QPixmap(str(source))
            if pixmap.isNull() or [pixmap.width(), pixmap.height()] != canvas or not pixmap.hasAlphaChannel():
                raise ValueError("Invalid edge frame image")
            image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            pixels = image.constBits().tobytes()
            if not any(value > 20 for value in pixels[3::4]):
                raise ValueError("Empty edge frame image")
            frames.append(pixmap)
        result = PoseSet(tuple(frames), tuple(contact), fps)
        transitions = entry.get("transitions", {})
        if isinstance(transitions, dict):
            for kind in ("enter", "exit"):
                if kind not in transitions:
                    continue
                try:
                    result.transitions[kind] = _load_transition(root, transitions[kind])
                except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    pass
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass
    loader._screen_poses_cache = identity, result
    return result
