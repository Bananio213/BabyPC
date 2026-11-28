"""Assemble Liza's authored event poses and the user's expression cutouts.

Artwork is never repainted: cells are cropped, uniformly registered and moved
with Qt's premultiplied affine compositor. Each motion reuses the same drawing.
"""

import argparse
import json
import math
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/liza/events"
SIZE = 256
STEPS = 16
EXPRESSION_MAP = {
    "wave": 47, "happy": 34, "shy": 35, "cry": 18, "angry": 23,
    "sleepy": 27, "surprise": 46, "question": 10,
    "exclamation_reaction": 40, "love": 32, "sing": 34,
    "eat": 25, "drink": 30, "tired": 24, "yawn": 29,
    "dizzy_recover": 45, "greet": 42, "portrait_talk": 0,
    "talk_start": 0, "talk_loop": 1, "talk_end": 0, "sticker_hold": 0,
}


def _vector(value, count, label):
    if (not isinstance(value, (list, tuple)) or len(value) != count
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in value)):
        raise ValueError(f"Invalid {label}")
    return value


def _path(directory, relative):
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("Source must remain inside events directory")
    return path


def _rgba(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return bytes(image.constBits())


def clean_alpha(image):
    """Match Liza's runtime dust threshold before any affine resampling."""
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = bytearray(rgba.constBits())
    for offset in range(0, len(data), 4):
        if data[offset + 3] <= 7:
            data[offset:offset + 4] = b"\0\0\0\0"
    return QImage(data, rgba.width(), rgba.height(), rgba.bytesPerLine(),
                  QImage.Format.Format_RGBA8888).copy()


def _occupied(image):
    data = _rgba(image)
    points = [i for i, alpha in enumerate(data[3::4]) if alpha > 20]
    if not points:
        raise ValueError("Empty source pose")
    return [min(i % image.width() for i in points), min(i // image.width() for i in points),
            max(i % image.width() for i in points) + 1, max(i // image.width() for i in points) + 1]


def register(image, definition):
    """Uniform semantic registration, preserving measured face proportions."""
    face = _vector(definition["face"], 4, "face")
    if face[2] <= face[0] or face[3] <= face[1]:
        raise ValueError("Face box must have positive dimensions")
    scale = definition.get("face_height", 44) / (face[3] - face[1])
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Positive face scale required")
    if "contact" in definition:
        anchor = _vector(definition["contact"], 2, "contact")
        target = _vector(definition.get("target", [128, 232]), 2, "target")
        # Keep the face above its anatomical neck rather than the image centre.
        if definition.get("lock_face_x", True):
            anchor = [(face[0] + face[2]) / 2 -
                      (definition.get("face_x", 146) - target[0]) / scale, anchor[1]]
    else:
        anchor = [(face[0] + face[2]) / 2, (face[1] + face[3]) / 2]
        target = _vector(definition.get("face_target", [129, 118]), 2, "face_target")
    bounds = _occupied(image)
    mapped = [target[i % 2] + (bounds[i] - anchor[i % 2]) * scale for i in range(4)]
    if min(mapped[:2]) < 1 or max(mapped[2:]) > 255:
        raise ValueError(f"Registration clips native canvas: {mapped}")
    result = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.translate(*target)
    painter.scale(scale, scale)
    painter.drawImage(QPointF(-anchor[0], -anchor[1]), image)
    painter.end()
    return result


def move(image, *, angle=0, dx=0, dy=0, pivot=(128, 180)):
    """Transform a whole authored pose once, without independent redraw jitter."""
    result = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.translate(pivot[0] + dx, pivot[1] + dy)
    painter.rotate(angle)
    painter.drawImage(QPointF(-pivot[0], -pivot[1]), image)
    painter.end()
    bounds = _occupied(result)
    if min(bounds[:2]) <= 0 or max(bounds[2:]) >= 256:
        raise ValueError("Motion touches native canvas border")
    return result


def move_contact(point, *, angle=0, dx=0, dy=0, pivot=(128, 180)):
    """Use the exact affine transform applied to the authored hand pixels."""
    x, y = _vector(point, 2, "interaction contact")
    transform = QTransform()
    transform.translate(pivot[0] + dx, pivot[1] + dy)
    transform.rotate(angle)
    transform.translate(-pivot[0], -pivot[1])
    mapped = transform.map(QPointF(x, y))
    return [mapped.x(), mapped.y()]


def swing_legs(image, rectangles, phase):
    """Move authored lower legs while head, torso and pelvis remain identical."""
    result = image.copy()
    for index, rect in enumerate(rectangles):
        x, y, width, height = _vector(rect, 4, "leg rectangle")
        if any(type(v) is not int for v in rect) or width <= 0 or height <= 0:
            raise ValueError("Integer positive leg rectangles required")
        leg = image.copy(x, y, width, height)
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(x, y, width, height, Qt.GlobalColor.transparent)
        painter.end()
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(x + width / 2, y)
        painter.rotate(7 * math.sin(phase + index * math.pi))
        painter.drawImage(QPointF(-width / 2, 0), leg)
        painter.end()
    return result


def load_poses(registration, directory):
    sources, result = {}, {}
    for name, relative in registration["sources"].items():
        path = _path(directory, relative)
        source = QImage(str(path))
        if source.isNull() or not source.hasAlphaChannel():
            raise ValueError(f"Unreadable RGBA source: {relative}")
        sources[name] = source
    for name, definition in registration["poses"].items():
        source = sources[definition["source"]]
        rect = _vector(definition["rect"], 4, "source rectangle")
        x, y, w, h = rect
        if (any(type(v) is not int for v in rect) or min(x, y) < 0 or min(w, h) <= 0
                or x + w > source.width() or y + h > source.height()):
            raise ValueError(f"Pose rectangle outside source: {name}")
        cell = clean_alpha(source.copy(x, y, w, h))
        exclusions = definition.get("exclude", [])
        for exclusion in exclusions:
            ex, ey, ew, eh = _vector(exclusion, 4, "exclusion rectangle")
            if (any(type(v) is not int for v in exclusion) or min(ex, ey) < 0
                    or min(ew, eh) <= 0 or ex + ew > w or ey + eh > h):
                raise ValueError(f"Exclusion rectangle outside source cell: {name}")
            painter = QPainter(cell)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.fillRect(ex, ey, ew, eh, Qt.GlobalColor.transparent)
            painter.end()
        result[name] = register(cell, definition)
    return result


def _compose(body, head):
    result = body.copy()
    painter = QPainter(result)
    painter.drawImage(0, 0, head)
    painter.end()
    return result


def assemble(registration, directory):
    """Return rendered image cells, self-contained metadata and seat manifest."""
    bases = load_poses(registration, directory)
    images, clips, aliases = {}, {}, {}
    for name, recipe in registration.get("motions", {}).items():
        base = bases[recipe["pose"]]
        if recipe.get("sequence"):
            keys = []
            for index, source_name in enumerate(recipe["sequence"]):
                key = f"ev_{name}_{index:02d}"
                images[key] = bases[source_name]
                keys.append(key)
            durations = recipe.get("durations", [100] * len(keys))
            if len(durations) != len(keys) or any(type(v) is not int or v <= 0 for v in durations):
                raise ValueError("Sequence requires positive duration for each authored pose")
            clips[name] = {"frames": keys, "durations": durations, "loop": False}
            for alias in recipe.get("aliases", []):
                if alias in aliases:
                    raise ValueError(f"Duplicate event alias: {alias}")
                aliases[alias] = name
            continue
        count = recipe.get("steps", STEPS)
        if type(count) is not int or not 2 <= count <= 64:
            raise ValueError("Motion requires 2..64 frames")
        keys, interaction_contacts = [], []
        for index in range(count):
            phase = index * math.tau / count
            key = f"ev_{name}_{index:02d}"
            transform = {"angle": recipe.get("angle", 0) * math.sin(phase),
                         "dx": recipe.get("dx", 0) * math.sin(phase),
                         "dy": recipe.get("dy", 0) * math.sin(phase),
                         "pivot": recipe.get("pivot", [128, 180])}
            images[key] = move(base, **transform)
            if "interaction_contact" in recipe:
                interaction_contacts.append(move_contact(recipe["interaction_contact"], **transform))
            keys.append(key)
        interval = recipe.get("interval", 50)
        if type(interval) is not int or interval <= 0:
            raise ValueError("Positive integer duration required")
        clips[name] = {"frames": keys, "durations": [interval] * count,
                       "loop": recipe.get("loop", True)}
        if interaction_contacts:
            clips[name]["interaction_contacts"] = interaction_contacts
        for alias in recipe.get("aliases", []):
            if alias in aliases:
                raise ValueError(f"Duplicate event alias: {alias}")
            aliases[alias] = name
    if registration.get("expressions"):
        expressions = registration["expressions"]
        body = bases[expressions["body"]]
        for index in range(expressions.get("count", 49)):
            head = bases[f"expression_{index:02d}"]
            key, portrait = f"ev_emotion_{index:02d}", f"ev_portrait_{index:02d}"
            images[key], images[portrait] = _compose(body, head), head
            for name, frame in ((f"emotion_{index:02d}", key), (f"portrait_{index:02d}", portrait)):
                clips[name] = {"frames": [frame], "durations": [1200], "loop": True}
        for name, index in EXPRESSION_MAP.items():
            aliases.setdefault(f"girl.{name}", f"emotion_{index:02d}")
            if not name.startswith("portrait_"):
                aliases[f"girl.portrait_{name}"] = f"portrait_{index:02d}"
        aliases["girl.portrait_talk"] = "portrait_00"
        aliases["girl.portrait_portrait_talk"] = "portrait_00"
        aliases["girl.idle_blink"] = "emotion_28"
    screen = None
    if registration.get("screen"):
        definition = registration["screen"]
        seat = bases[definition["pose"]]
        keys = []
        for index in range(24):
            key = f"ev_edge_{index:02d}"
            images[key] = swing_legs(seat, definition["legs"], index * math.tau / 24)
            keys.append(key)
        clips["surface_seated"] = {"frames": keys, "durations": [50] * 24, "loop": True}
        aliases["girl.edge_sit"] = "surface_seated"
        contact = definition["contact"]
        entry_keys = []
        contacts = []
        for index, name in enumerate(definition["entry"]):
            key = f"ev_enter_{index:02d}"
            images[key] = bases[name]
            entry_keys.append(key)
            contacts.append(registration["poses"][name].get("seat_contact", contact))
        if len(entry_keys) < 2 or len(set(entry_keys)) < 2:
            raise ValueError("Seat entry needs authored transition poses")
        clips["surface_enter"] = {"frames": entry_keys, "durations": [90] * len(entry_keys), "loop": False}
        clips["surface_exit"] = {"frames": entry_keys[::-1], "durations": [90] * len(entry_keys), "loop": False}
        screen = {"version": 1, "variants": {"default": {
            "canvas": [256, 256], "contact": contact, "fps": 20,
            "frames": [f"frames/{key}.png" for key in keys],
            "transitions": {name: {"canvas": [256, 256], "fps": 1000 / 90,
                "frames": [f"frames/{key}.png" for key in frames], "contacts": points}
                for name, frames, points in (("enter", entry_keys, contacts),
                                             ("exit", entry_keys[::-1], contacts[::-1]))}}}}
    frames = {}
    for index, key in enumerate(images):
        frames[key] = {"atlas": "events", "rect": [(index % 8) * 256, (index // 8) * 256, 256, 256],
                       "anchor": [128, 232], "target": [128, 232], "scale": 1}
    data = {"schema": "liza-animation-authoring-v1", "canvas": [256, 256],
            "atlases": {"events": "../events/poses.png"},
            "frames": frames, "clips": clips,
            "aliases": {name: target for name, target in aliases.items()
                        if name.removeprefix("girl.") != target}}
    images = {key: clean_alpha(image) for key, image in images.items()}
    return images, data, screen


def prepare(directory=OUTPUT, check=False):
    registration = json.loads((directory / "registration.json").read_text(encoding="utf-8"))
    images, data, screen = assemble(registration, directory)
    rows = math.ceil(len(images) / 8)
    atlas = QImage(8 * SIZE, rows * SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    atlas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(atlas)
    for key, image in images.items():
        painter.drawImage(QPointF(*data["frames"][key]["rect"][:2]), image)
    painter.end()
    files = {"animation.json": data}
    if screen:
        files["screen_poses.json"] = screen
    for relative, payload in files.items():
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        path = directory / relative
        if check:
            if path.read_text(encoding="utf-8") != text:
                raise ValueError(f"Stale generated event metadata: {relative}")
        else:
            path.write_text(text, encoding="utf-8")
    path = directory / "poses.png"
    if check:
        if _rgba(QImage(str(path))) != _rgba(atlas):
            raise ValueError("Stale generated event atlas")
    elif not atlas.save(str(path)):
        raise OSError(f"Could not save {path}")
    return f"Validated {len(images)} Liza event poses, {len(data['clips'])} clips, {len(data['aliases'])} aliases"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    print(prepare(check=args.validate))


if __name__ == "__main__":
    main()
