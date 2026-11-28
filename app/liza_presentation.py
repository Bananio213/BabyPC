"""Interpolate Liza's registered raster poses without advancing their clock."""

from collections import OrderedDict
import math
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap

from app.animation import AnimationPlayer


CACHE_LIMIT = 96
BLEND_SECONDS = .05


def prepare_sprite(loader, pixmap):
    """Remove near-invisible authored alpha dust from a display pixmap.

    Work on a detached premultiplied image. Surviving pixels retain their exact
    premultiplied channels; the original cached source pixmap is never changed.
    """
    if loader.character != "liza" or pixmap.isNull():
        return pixmap
    cache = getattr(loader, "_liza_sprite_cache", None)
    if cache is None:
        cache = loader._liza_sprite_cache = OrderedDict()
    key = pixmap.cacheKey()
    if key not in cache:
        image = pixmap.toImage().convertToFormat(
            QImage.Format.Format_ARGB32_Premultiplied).copy()
        pixels = image.bits()
        alpha_offset = 3 if sys.byteorder == "little" else 0
        changed = False
        for offset in range(alpha_offset, len(pixels), 4):
            if 0 < pixels[offset] < 8:
                start = offset - alpha_offset
                pixels[start:start + 4] = b"\0\0\0\0"
                changed = True
        cache[key] = QPixmap.fromImage(image) if changed else pixmap
        while len(cache) > CACHE_LIMIT:
            cache.popitem(last=False)
    cache.move_to_end(key)
    return cache[key]


def _mix(current, following, weight):
    # Add weighted premultiplied images. SourceOver would make coincident
    # opaque pixels translucent and show the desktop through the character.
    image = QImage(current.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    addition = QImage(current.size(), QImage.Format.Format_ARGB32_Premultiplied)
    addition.fill(Qt.GlobalColor.transparent)
    painter = QPainter(addition)
    try:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.setOpacity(weight)
        painter.drawPixmap(0, 0, following)
    finally:
        painter.end()
    painter = QPainter(image)
    try:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.setOpacity(1 - weight)
        painter.drawPixmap(0, 0, current)
        # Apply the weight before addition. Qt's constant-opacity Plus path
        # otherwise interpolates the destination alpha back into the result.
        painter.setOpacity(1)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        painter.drawImage(0, 0, addition)
    finally:
        painter.end()
    return QPixmap.fromImage(image)


def install():
    """Blend only Liza's coherent idle poses; retain authored action frames."""
    if getattr(AnimationPlayer, "_liza_presentation_installed", False):
        return
    original_pixmap = AnimationPlayer.pixmap

    def pixmap(self, scale=1, facing=1):
        if (self.loader.character != "liza"
                or self.name not in ("girl.idle_left", "girl.idle_right")):
            return original_pixmap(self, scale, facing)
        current = original_pixmap(self, scale, facing)
        durations = self.clip.frame_durations
        index = self.index
        next_index = index + 1
        if next_index == len(durations):
            if not self.clip.loop:
                return current
            next_index = 0
        if len(durations) < 2 or self.finished or not math.isfinite(self.elapsed):
            return current
        duration = durations[index]
        phase = self.elapsed % self._duration if self.clip.loop else self.elapsed
        local = phase - self._starts[index]
        blend_time = min(BLEND_SECONDS, duration)
        if self.name in ("girl.idle_left", "girl.idle_right") and index > 0:
            # Sparse coherent idle keys describe a continuous sway. Interpolate
            # their complete intervals; only the first authored rest is a hold.
            blend_time = duration
        # Long authored holds stay unchanged until the final transition window.
        weight = max(0., min(1., (local - (duration - blend_time)) / blend_time))
        weight_step = round(weight * 1024)
        if weight_step == 0:
            return current
        following = self.loader.frame(self.name, next_index, scale, facing)
        if weight_step == 1024:
            return following
        if current.size() != following.size() or current.isNull() or following.isNull():
            return current
        cache = getattr(self.loader, "_liza_presentation_cache", None)
        if cache is None:
            cache = self.loader._liza_presentation_cache = OrderedDict()
        key = current.cacheKey(), following.cacheKey(), weight_step
        if key not in cache:
            cache[key] = _mix(current, following, weight_step / 1024)
            while len(cache) > CACHE_LIMIT:
                cache.popitem(last=False)
        cache.move_to_end(key)
        return cache[key]

    AnimationPlayer.pixmap = pixmap
    AnimationPlayer._liza_presentation_installed = True
