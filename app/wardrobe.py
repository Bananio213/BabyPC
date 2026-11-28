"""Full-sprite outfits with the original animation clocks and physics.

Costumes are complete PNG artwork. Broom costumes use generated body/arm/front
layers with the existing continuous sweep renderer; no pixels are recolored.
"""

from collections import OrderedDict
from dataclasses import replace
import json
import logging
import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QActionGroup, QPainter, QPixmap, QTransform

from app.animation_continuity import SweepRenderer, is_sweeping, uses_sweep_rig
from app.asset_loader import resource_path
from app.characters import CHARACTERS, CharacterLoader
from app.companion import Companion
from app.pet_controller import PetController

LOOKS = {
    "default": "Чёрное худи, серые брюки",
    "outfit_02": "Серое худи, тёмные брюки",
    "outfit_03": "Полосатый верх, синие брюки",
    "outfit_04": "Чёрное кружево, банты и сумка",
    "outfit_05": "Бежевое худи",
    "outfit_06": "Красная куртка, розовый шарф",
    "outfit_07": "Розовый верх с сердцем, джинсы",
    "outfit_08": "Тёмное худи, чёрные брюки",
    "outfit_09": "Лавандовый верх, серые джоггеры",
    "outfit_10": "Серый верх, чёрные шорты",
    "outfit_11": "Розовый костюм с зайчиком",
    "outfit_12": "Синее худи, серые брюки",
}
log = logging.getLogger(__name__)


def normalize_look(value):
    return value if value in LOOKS else "default"


def _read_artwork():
    try:
        raw = json.loads(Path(resource_path("data/wardrobe_v2.json"))
                         .read_text(encoding="utf-8"))
        variants = raw.get("variants", {}) if isinstance(raw, dict) else {}
        return variants if isinstance(variants, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _warn_once(loader, key, reason):
    if key not in loader._wardrobe_warnings:
        loader._wardrobe_warnings.add(key)
        log.warning("Wardrobe %s: %s; using original full animation", key, reason)


def _png(filename, canvas):
    if not isinstance(filename, str) or not filename.lower().endswith(".png"):
        return None
    pixmap = QPixmap(str(resource_path(filename)))
    if pixmap.isNull() or (pixmap.width(), pixmap.height()) != canvas:
        return None
    return pixmap


def _variant(loader, look):
    variant = loader._wardrobe_artwork.get(look, {})
    return variant if isinstance(variant, dict) else {}


def _presentation_geometry(entry, canvas, anchor):
    """Keep trimmed artwork and its declared contact in one coordinate space."""
    if not isinstance(entry, dict):
        return tuple(canvas), tuple(anchor)
    padding = entry.get('padding', [0, 0, 0, 0])
    if (not isinstance(padding, (list, tuple)) or len(padding) != 4
            or any(type(value) is not int or not 0 <= value <= 256 for value in padding)):
        raise ValueError('Invalid presentation padding')
    width, height = canvas[0] + padding[0] + padding[2], canvas[1] + padding[1] + padding[3]
    contact = entry.get('contact', (anchor[0] + padding[0], anchor[1] + padding[1]))
    if (not isinstance(contact, (list, tuple)) or len(contact) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in contact)
            or not 0 <= contact[0] <= width or not 0 <= contact[1] <= height):
        raise ValueError('Invalid presentation contact')
    return (width, height), tuple(contact)


def _frame_image(loader, entry, canvas):
    if isinstance(entry, str):
        return _png(entry, canvas)
    if not isinstance(entry, dict):
        return None
    filename, rect, offset = entry.get("image"), entry.get("rect"), entry.get("offset")
    if (not isinstance(filename, str) or not filename.lower().endswith(".png") or
            not isinstance(rect, (list, tuple)) or len(rect) != 4 or
            not isinstance(offset, (list, tuple)) or len(offset) != 2 or
            any(type(number) is not int for number in (*rect, *offset))):
        return None
    if filename not in loader._wardrobe_atlases:
        atlas = QPixmap(str(resource_path(filename)))
        loader._wardrobe_atlases[filename] = None if atlas.isNull() else atlas
        while len(loader._wardrobe_atlases) > 2:
            loader._wardrobe_atlases.popitem(last=False)
    loader._wardrobe_atlases.move_to_end(filename)
    atlas = loader._wardrobe_atlases[filename]
    x, y, width, height = rect
    if (atlas is None or min(x, y) < 0 or min(width, height) <= 0 or
            x + width > atlas.width() or y + height > atlas.height()):
        return None
    try:
        expanded, _ = _presentation_geometry(entry, canvas, (canvas[0] / 2, canvas[1]))
    except (TypeError, ValueError):
        return None
    padding = entry.get('padding', [0, 0, 0, 0])
    result = QPixmap(*expanded)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.drawPixmap(offset[0] + padding[0], offset[1] + padding[1], atlas.copy(*rect))
    painter.end()
    return result


def _full_frame(loader, look, clip, index):
    key = (look, clip.name, index)
    cache = loader._wardrobe_cache
    if key not in cache:
        frames = _variant(loader, look).get("frames", {})
        frames = frames.get(clip.name, []) if isinstance(frames, dict) else []
        pixmap = None
        if isinstance(frames, list) and len(frames) == len(clip.frames):
            pixmap = _frame_image(loader, frames[index], clip.canvas)
        if pixmap is None:
            _warn_once(loader, key, "missing or invalid full PNG")
        cache[key] = pixmap
        while len(cache) > 512:
            cache.popitem(last=False)
    cache.move_to_end(key)
    return cache[key]


def _sweep_renderer(loader, look, canvas):
    """Load each outfit's authored layers once, preserving the shared clock."""
    if look not in loader._wardrobe_rigs:
        profile = _variant(loader, look).get("sweep_rig")
        renderer = None
        try:
            if not isinstance(profile, dict):
                raise ValueError("missing sweep rig")
            body = _png(profile.get("body"), canvas)
            arms = _png(profile.get("arms"), canvas)
            front = _png(profile.get("front"), canvas) if "front" in profile else None
            if body is None or arms is None or ("front" in profile and front is None):
                raise ValueError("invalid sweep layer PNG")
            period, amplitude = profile.get("period", 1.4), profile.get("amplitude", 10)
            pivot, anchor = profile["pivot"], profile["anchor"]
            if (not math.isfinite(period) or period <= 0 or not math.isfinite(amplitude) or
                    len(pivot) != 2 or len(anchor) != 2 or
                    not all(math.isfinite(number) for number in (*pivot, *anchor))):
                raise ValueError("invalid sweep geometry")
            renderer = SweepRenderer(
                body, arms, pivot, anchor=anchor, period=period, amplitude=amplitude,
                order=profile.get("order"), front=front,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            _warn_once(loader, (look, "sweep_rig"), "missing or invalid sweep rig")
        loader._wardrobe_rigs[look] = renderer
    return loader._wardrobe_rigs[look]


def _transform(loader, pixmap, scale, facing):
    if facing >= 0 and scale == 1:
        return pixmap
    key = (pixmap.cacheKey(), scale, facing < 0)
    cache = loader._wardrobe_display
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    if facing < 0:
        pixmap = pixmap.transformed(QTransform().scale(-1, 1),
                                    Qt.TransformationMode.FastTransformation)
    if scale != 1:
        pixmap = pixmap.scaled(max(1, round(pixmap.width() * scale)),
                               max(1, round(pixmap.height() * scale)),
                               Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.FastTransformation)
    cache[key] = pixmap
    while len(cache) > 512:
        cache.popitem(last=False)
    return pixmap


def set_look(pet, look):
    if pet.config.character != "version2":
        return
    field = "character_preset" if pet.slot == 0 else "second_character_preset"
    pet.controller.update_config(replace(pet.controller.config, **{field: normalize_look(look)}))


def _sync_menu(pet):
    menu = getattr(pet, "_wardrobe_menu", None)
    if menu is None:
        return
    menu.menuAction().setVisible(pet.config.character == "version2")
    selected = normalize_look(pet.config.character_preset)
    if selected not in pet.loader._wardrobe_artwork:
        selected = "default"
    for look, action in pet._wardrobe_actions.items():
        # Publish only complete installed packs. Draft sheets are retained for
        # later work without offering costumes that change back mid-animation.
        action.setVisible(look == "default" or look in pet.loader._wardrobe_artwork)
        action.setChecked(look == selected)


def install():
    if getattr(CharacterLoader, "_wardrobe_installed", False):
        return
    CHARACTERS["version2"]["presets"].clear()
    CHARACTERS["version2"]["presets"].update(LOOKS)
    CHARACTERS["version2"]["presets"]["outfit_01"] = LOOKS["default"]
    original_reload, original_frame = CharacterLoader.reload, CharacterLoader.frame
    original_apply, original_menu, original_close = Companion.apply_config, PetController.create_menu, Companion.close

    def reload(loader):
        requested = loader.preset
        if loader.character == "version2":
            # The archived nondefault preset branch replaces every animation
            # with one idle preview. Keep the entire original clip library.
            loader.preset = "default"
        try:
            original_reload(loader)
        finally:
            loader.preset = requested
        loader._wardrobe_cache = OrderedDict()
        loader._wardrobe_display = OrderedDict()
        loader._wardrobe_atlases = OrderedDict()
        loader._wardrobe_rigs = {}
        loader._wardrobe_warnings = set()
        loader._wardrobe_artwork = _read_artwork()

    def frame(loader, name, index=0, scale=1.0, facing=1):
        look = normalize_look(loader.preset)
        if loader.character != "version2" or not name.startswith("girl.") or look == "default":
            return original_frame(loader, name, index, scale, facing)
        clip = loader.clip(name)
        index = int(index) % len(clip.frames)
        scale = max(.05, min(8.0, float(scale)))
        if uses_sweep_rig(name):
            renderer = _sweep_renderer(loader, look, clip.canvas)
            if renderer is None:
                return original_frame(loader, name, index, scale, facing)
            clock = getattr(loader, "_sweep_clock", None)
            age = getattr(clock, "age", 0)
            remaining = getattr(clock, "remaining", None) if is_sweeping(name) else 0
            # Compose once in canonical orientation, then mirror exactly once.
            return _transform(loader, renderer.pixmap(age, remaining=remaining), scale, facing)
        selected = _full_frame(loader, look, clip, index)
        if selected is None:
            return original_frame(loader, name, index, scale, facing)
        return _transform(loader, selected, scale, facing)

    def presentation_geometry(loader, name, index=0):
        clip = loader.clip(name)
        fallback = tuple(clip.canvas), tuple(clip.anchor)
        look = normalize_look(loader.preset)
        if (loader.character != 'version2' or not name.startswith('girl.')
                or look == 'default' or uses_sweep_rig(name)):
            return fallback
        index = int(index) % len(clip.frames)
        if _full_frame(loader, look, clip, index) is None:
            return fallback
        entries = _variant(loader, look).get('frames', {}).get(clip.name, [])
        try:
            return _presentation_geometry(entries[index], clip.canvas, clip.anchor)
        except (IndexError, TypeError, ValueError):
            return fallback

    def apply_config(pet, config, loader=None):
        clothes_only = (pet.config.character == config.character == "version2" and
                        pet.config.character_preset != config.character_preset)
        if clothes_only:
            pet.config = replace(pet.config, character_preset=config.character_preset)
        original_apply(pet, config, loader)
        if clothes_only:
            pet.loader.preset = normalize_look(config.character_preset)
            getattr(pet, "_reaction_cache", {}).clear()
        _sync_menu(pet)

    def create_menu(controller, slot):
        menu = original_menu(controller, slot)
        pet = controller.companions[slot]
        clothes = pet._wardrobe_menu = menu.addMenu("Одежда")
        group = pet._wardrobe_group = QActionGroup(clothes)
        group.setExclusive(True)
        pet._wardrobe_actions = {}
        for look, label in LOOKS.items():
            action = clothes.addAction(label)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, selected=look: set_look(pet, selected))
            pet._wardrobe_actions[look] = action
        clothes.aboutToShow.connect(lambda: _sync_menu(pet))
        _sync_menu(pet)
        return menu

    def close(pet):
        for renderer in getattr(pet.loader, "_wardrobe_rigs", {}).values():
            if renderer is not None:
                renderer.cache.clear()
        for attribute in ("_wardrobe_cache", "_wardrobe_display", "_wardrobe_atlases"):
            getattr(pet.loader, attribute, {}).clear()
        original_close(pet)

    CharacterLoader.reload, CharacterLoader.frame = reload, frame
    CharacterLoader.presentation_geometry = presentation_geometry
    Companion.apply_config, Companion.close = apply_config, close
    PetController.create_menu = create_menu
    CharacterLoader._wardrobe_installed = True
